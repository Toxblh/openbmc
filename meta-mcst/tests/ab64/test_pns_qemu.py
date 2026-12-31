#!/usr/bin/env python3
"""The PNS (host boot firmware) flash and the BMC update of the A/B image, in
QEMU: ast2500-evb with the A/B build (see test_ab_qemu.py) and a second SPI
NOR, an n25q512ax3 like the board's, on spi1 ("sys"), loaded with a copy of
the board's PNS dump.

    test_pns_qemu.py WORKDIR [TEST...]

WORKDIR holds what test_ab_qemu.py needs (ab.mtd, reimu-ab.tar) and
  pns-orig.bin   the 64 MiB dump of the board's PNS flash (unified-boot
                 release-2.30.13.1-E8C2, device tree 1.0_2025-02-06)
  pns-new.bin    another image: release 2.30.5.0 + the same device tree at 0x700000
  pns-fault.so   LD_PRELOAD that breaks writes (pns-fault.c; built with the
                 A/B build's cross compiler when missing and docker is there)
Environment: RQ, AB_SSH, AB_HTTPS as for test_ab_qemu.py (RQ short: unix
socket paths); E2E=DIR with node_modules/playwright for the browser test
(../e2e/pns.qemu.mjs is copied there; CHROME: the chromium to use);
PNS_TOOL=FILE puts a newer reimu-pns-flash over the image's (development).

The GPIO switch of the PNS flash (GPIO_SPI_CONNECT = O0) and the power
button (GPIO_PWR_BTN = N5) are watched from QMP (the GPIO registers, every
~20 ms); the platform's power good (GPIO_POWER_IN = O2) is driven from QMP.
QEMU can't disconnect the flash with O0, so "connected only while ..." is
checked on the GPIO, and the chip's contents in the drive file.

Tests (all by default; the first three share one BMC, the last two another):
  tool        versions read at boot, check (good, truncated, oversized,
              garbage, other board), read (backup = the chip), write the other
              image and the original back: exactly the image's region changes,
              then nothing to do the second time; update-host-flash
  faults      writes that read back wrong (rewritten), a chip that can't be
              written and I/O errors (failed, reported, backup kept, the flash
              back with the host), kill -9 in the middle (guard), kill -9 of
              everything (power-on switches the flash back), every time
              restored from the backup
  power       refused while the platform is on (O0 never set); power-on
              blocked during a write (server_pwr_on, Redfish), allowed after;
              the platform powering up anyway during a write
  web         the REST endpoints of the web UI's PNS card: upload in chunks
              (sha256), check, write, download a backup, write it back,
              refusal while on; with E2E: the page itself in a browser
  bmcupdate   the web BMC update of the A/B image: Redfish UpdateService with
              reimu-ab.tar -> reimu-abd -> reimu-ab install into slot B, the
              task, garbage refused at once, reboot into slot B, confirmed
"""
import base64, hashlib, json, os, random, re, shutil, socket, ssl, subprocess, sys, threading, time
import urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ARGS = sys.argv[1:]
import test_ab_qemu as T  # noqa: E402  (reads WORKDIR from sys.argv)

W = T.W
ONLY = ARGS[1:]
check = T.check
MiB = 1 << 20
ORIG = os.path.join(W, "pns-orig.bin")
NEW = os.path.join(W, "pns-new.bin")
FAULT = os.path.join(W, "pns-fault.so")
E2E = os.environ.get("E2E", "")
DTB_OFF, BOOT_END = 0x700000, 0x490000


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ------------------------------------------------------------------ QMP
class Qmp:
    def __init__(self, path):
        for i in range(50):
            try:
                self.s = socket.socket(socket.AF_UNIX)
                self.s.connect(path)
                break
            except OSError:
                time.sleep(0.2)
        self.f = self.s.makefile("rw")
        self.f.readline()
        self.lock = threading.Lock()
        self.cmd("qmp_capabilities")

    def cmd(self, c, **a):
        with self.lock:
            self.f.write(json.dumps({"execute": c, "arguments": a}) + "\n")
            self.f.flush()
            while True:
                r = json.loads(self.f.readline())
                if "return" in r or "error" in r:
                    return r

    def hmp(self, line):
        return self.cmd("human-monitor-command", **{"command-line": line}).get("return", "")


class Gpio(threading.Thread):
    """GPIO M/N/O/P data (0x1e780078) and direction (0x1e78007c) every ~20 ms:
    O0 driven high = the flash is the BMC's, N5 driven low = the power button
    pressed"""

    def __init__(self, qmp):
        super().__init__(daemon=True)
        self.q, self.samples, self.stop_ = qmp, [], False
        # auto_on = S: the platform comes up (POWER_IN = 1) S seconds after
        # a press of its power button (N5) while off; None: it never does
        self.auto_on, self.on_at, self.is_on = None, None, False

    def read(self):
        m = re.search(r":\s*0x([0-9a-f]+)\s+0x([0-9a-f]+)", self.q.hmp("xp /2wx 0x1e780078"))
        if not m:
            return None
        data, dirn = int(m.group(1), 16), int(m.group(2), 16)
        o0 = bool(dirn & 1 << 16) and bool(data & 1 << 16)
        n5 = bool(dirn & 1 << 13) and not data & 1 << 13
        return time.time(), o0, n5

    def run(self):
        while not self.stop_:
            try:
                s = self.read()
            except (ValueError, OSError):
                return
            if s:
                self.samples.append(s)
                if self.auto_on is not None and not self.is_on:
                    if s[2] and self.on_at is None:
                        self.on_at = s[0] + self.auto_on
                    if self.on_at is not None and time.time() >= self.on_at:
                        self.power_in(True)
            time.sleep(0.02)

    def mark(self):
        return time.time()

    def since(self, t):
        return [s for s in self.samples if s[0] >= t]

    def o0_now(self):
        time.sleep(0.1)
        return self.samples[-1][1]

    def power_in(self, on):
        self.is_on, self.on_at = bool(on), None
        self.q.cmd("qom-set", path="/machine/soc/gpio", property="gpioO2", value=bool(on))


class PnsBmc(T.Bmc):
    """test_ab_qemu's BMC with the PNS flash on spi1 and a third QMP socket"""

    def __init__(self, name, img, pns):
        super().__init__(name, img)
        self.pns = pns

    def start(self):
        if os.path.exists(self.log):
            os.remove(self.log)
        os.makedirs(T.RQ, exist_ok=True)
        # drives in order: index 0 = FMC CS0 (the BMC flash), 1 = SPI1 CS0
        self.p = subprocess.Popen(
            ["qemu-system-arm", "-M", "ast2500-evb,fmc-model=mx66l51235f,spi-model=n25q512ax3", "-m", "512",
             "-nographic", "-drive", "file=%s,if=mtd,format=raw,index=0" % self.img,
             "-drive", "file=%s,if=mtd,format=raw,index=1" % self.pns,
             "-netdev", "user,id=n0,hostfwd=tcp:127.0.0.1:%d-:22,hostfwd=tcp:127.0.0.1:%d-:443" % (T.SSH, T.webfwd.inner(T.HTTPS)),
             "-net", "nic,netdev=n0,macaddr=98:a7:b0:00:00:01",
             "-qmp", "unix:%s/%s.qmp,server,nowait" % (T.RQ, self.name),
             "-qmp", "unix:%s/%s.qmp2,server,nowait" % (T.RQ, self.name),
             "-qmp", "unix:%s/%s.qmp3,server,nowait" % (T.RQ, self.name),
             "-chardev", "socket,id=con,path=%s/%s.con,server=on,wait=off,logfile=%s" % (T.RQ, self.name, self.log),
             "-serial", "chardev:con", "-serial", "null", "-monitor", "none"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        self.uid = subprocess.Popen([sys.executable, "-c", T.UID_LOOP, "%s/%s.qmp" % (T.RQ, self.name)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.qmp = Qmp("%s/%s.qmp3" % (T.RQ, self.name))
        self.gpio = Gpio(self.qmp)
        self.gpio.start()
        return self

    def stop(self):
        if self.p:
            self.gpio.stop_ = True
        super().stop()

    def chip(self):
        return open(self.pns, "rb").read()

    def sh(self, cmd, timeout=900):
        r = self.ssh(cmd, timeout)
        return r.returncode, (r.stdout + r.stderr).strip()

    def state(self):
        for i in range(3):
            try:
                return json.loads(self.out("cat /run/reimu-pns/state.json"))
            except (ValueError, subprocess.TimeoutExpired):
                time.sleep(1)
        return {}

    def host_state(self):
        return self.out("busctl get-property xyz.openbmc_project.State.Host /xyz/openbmc_project/state/host0 "
                        "xyz.openbmc_project.State.Host CurrentHostState").strip()

    def power(self, on):
        self.gpio.power_in(on)
        want = "Running" if on else "Off"
        for i in range(30):
            if self.host_state().endswith(want + '"'):
                return True
            time.sleep(1)
        return False


def fresh_pns(name):
    p = os.path.join(W, name + "-pns.bin")
    shutil.copyfile(ORIG, p)
    os.chmod(p, 0o644)
    return p


def put(b, data, dst):
    """bytes -> a file on the BMC"""
    tmp = os.path.join(W, ".put")
    open(tmp, "wb").write(data)
    ok = b.scp(tmp, dst)
    os.remove(tmp)
    return ok


def ensure_fault_so():
    if os.path.exists(FAULT):
        return True
    # the A/B build's cross compiler (meta-mcst/tests/ab64/pns-fault.c)
    c = r'''set -e
C=/work/build-ab/tmp/sysroots-components; B=/tmp/pns-fault-cc; mkdir -p $B/bin
for t in as ld; do ln -sf $C/x86_64/binutils-cross-arm/usr/bin/arm-openbmc-linux-gnueabi/arm-openbmc-linux-gnueabi-$t $B/bin/$t; done
G=$C/arm1176jzs/libgcc/usr/lib/arm-openbmc-linux-gnueabi/10.2.0
cat > $B/pns-fault.c
$C/x86_64/gcc-cross-arm/usr/bin/arm-openbmc-linux-gnueabi/arm-openbmc-linux-gnueabi-gcc -marm -mcpu=arm1176jz-s \
  -mfloat-abi=soft --sysroot=$C/arm1176jzs/glibc -isystem $C/arm1176jzs/linux-libc-headers/usr/include \
  -B$B/bin/ -B$G -L$G -L$C/arm1176jzs/libgcc/lib -shared -fPIC -O2 -o $B/pns-fault.so $B/pns-fault.c -ldl
cat $B/pns-fault.so'''
    try:
        r = subprocess.run(["docker", "exec", "-i", "reimu", "sh", "-c", c],
                           input=open(os.path.join(HERE, "pns-fault.c"), "rb").read(), capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode or not r.stdout.startswith(b"\x7fELF"):
        print("    can't build pns-fault.so: " + r.stderr.decode(errors="replace")[-300:])
        return False
    open(FAULT, "wb").write(r.stdout)
    return True


# ------------------------------------------------------------------ images
def images():
    orig, new = open(ORIG, "rb").read(), open(NEW, "rb").read()
    rnd = random.Random(7)
    bad = {}
    bad["truncated"] = new[:3 * MiB]
    bad["truncated-dtb"] = new[:DTB_OFF + 0x1000]
    bad["oversized"] = orig + b"\xff" * 4096
    bad["garbage"] = bytes(rnd.getrandbits(8) for _ in range(256 * 1024)) * 28
    bad["zeros"] = b"\0" * (8 * MiB)
    # the same image for another board: device tree and build tag (same lengths)
    ob = bytearray(new)
    ob[DTB_OFF:DTB_OFF + 0x4000] = bytes(ob[DTB_OFF:DTB_OFF + 0x4000]).replace(b"uatx_445", b"uatx_446")
    bad["other-board"] = bytes(ob)
    ot = bytearray(new)
    ot[:BOOT_END] = bytes(ot[:BOOT_END]).replace(b")(uatx_445)", b")(uatx_999)")
    bad["other-tag"] = bytes(ot)
    return orig, new, bad


# ------------------------------------------------------------------ tests
def wait_booted(b):
    check(b.wait_ssh(600), "up")
    # PNS_TOOL: a newer reimu-pns-flash over the image's (development only)
    if os.environ.get("PNS_TOOL"):
        b.scp(os.environ["PNS_TOOL"], "/usr/sbin/reimu-pns-flash")
    # the boot read of the versions ran (or skipped) before allow_host_boot
    for i in range(30):
        if b.ssh("systemctl is-active -q reimu-pns-version allow_host_boot").returncode == 0:
            break
        time.sleep(2)


def t_tool(b):
    orig, new, bad = images()
    rc, o = b.sh("systemctl is-active reimu-pns-version; cat /var/lib/reimu-pns/chip.json")
    chip = json.loads(o.split("\n", 1)[1]) if "\n" in o else {}
    info = chip.get("info", {})
    check(chip.get("source") == "boot" and info.get("boot", "").startswith("release-2.30.13.1-E8C2 ::::::: ( unified-boot/"),
          "versions read at BMC boot: %s" % info.get("boot"))
    check(info.get("dtb", {}).get("version") == "1.0_2025-02-06" and info.get("vbios") == "1.10.01"
          and info.get("dtb", {}).get("compatible") == "mcst,e8c2_1e8sv-uatx_445",
          "device tree 1.0_2025-02-06, VBIOS 1.10.01, mcst,e8c2_1e8sv-uatx_445")
    check(not b.gpio.o0_now(), "the flash is the host's after boot (O0 = 0)")

    for name, data in (("new", new), ("orig", orig)):
        put(b, data, "/tmp/%s.bin" % name)
    rc, o = b.sh("reimu-pns-flash version /tmp/new.bin")
    check(rc == 0 and "boot=release-2.30.5.0-E8C2 ::::::: ( unified-boot/release-2.30.5.0-E8C2 commit c0c7328e4, 202411291539 )(uatx_445)" in o
          and "devtree=1.0_2025-02-06" in o and "board=uatx_445" in o, "version of the other image (2.30.5.0)")
    for name in ("new", "orig"):
        rc, o = b.sh("reimu-pns-flash check /tmp/%s.bin --json" % name)
        j = json.loads(o.splitlines()[-1])
        check(rc == 0 and j["ok"] and j["image"]["dtb"]["valid"], "check accepts %s (covers %s)" % (name, j.get("covers")))
    for name, data in bad.items():
        put(b, data, "/tmp/bad-%s.bin" % name)
        rc, o = b.sh("reimu-pns-flash check /tmp/bad-%s.bin; rc=$?; [ %s = other-board ] || rm -f /tmp/bad-%s.bin; exit $rc"
                     % (name, name, name))
        check(rc != 0 and "ошибка:" in o, "check rejects %s: %s" % (name, o.splitlines()[0] if o else ""))
    rc, o = b.sh("reimu-pns-flash check /tmp/bad-other-board.bin --any-board")
    check(rc == 0 and "внимание: Образ для другой платы" in o, "--any-board: another board's image is a warning")

    # read: the backup is the chip
    t0 = b.gpio.mark()
    rc, o = b.sh("reimu-pns-flash read /tmp/reimu-pns/backup-test.bin && sha256sum /tmp/reimu-pns/backup-test.bin")
    s = b.gpio.since(t0)
    check(rc == 0 and sha(orig) in o, "read: the backup equals the chip (sha256)")
    b.ssh("rm -f /tmp/reimu-pns/backup-test.bin*")
    check(any(x[1] for x in s) and not b.gpio.o0_now(), "read: the flash was the BMC's only meanwhile (O0 1 -> 0)")
    st = b.state()
    check(st.get("state") == "ok" and st.get("job") == "read", "state: read ok (%s)" % st.get("message"))

    # write the other image: only its region changes
    t0 = b.gpio.mark()
    rc, o = b.sh("reimu-pns-flash write /tmp/new.bin")
    print("    " + o.replace("\n", "\n    "))
    c = b.chip()
    region = (len(new) + 4095) // 4096 * 4096
    check(rc == 0 and c[:len(new)] == new, "write: the chip holds the new image")
    check(c[len(new):] == orig[len(new):], "write: nothing else changed (0x%x-0x4000000 as before)" % len(new))
    check(not b.gpio.o0_now() and any(x[1] for x in b.gpio.since(t0)), "write: O0 back to 0")
    st = b.state()
    rc, o = b.sh("gzip -dc %s | sha256sum" % st.get("backup", "/nonexistent"))
    check(st.get("state") == "ok" and sha(orig) in o, "state: write ok, its backup (the chip before) at %s" % st.get("backup"))
    rc, o = b.sh("cat /var/lib/reimu-pns/chip.json")
    check('"source":"write"' in o and "c0c7328e4" in o and sha(c) in o, "chip.json: the new version and the chip's sha256")
    rc, o = b.sh("gzip -dc /var/lib/reimu-pns/backup-last.bin.gz | sha256sum")
    check(sha(orig) in o, "the chip before the write kept on the BMC flash (backup-last.bin.gz)")
    # the original back, as an image (not a restore)
    rc, o = b.sh("reimu-pns-flash write /tmp/orig.bin")
    check(rc == 0 and b.chip() == orig, "write the original back: the chip is the dump again")
    rc, o = b.sh("reimu-pns-flash write /tmp/orig.bin")
    check(rc == 0 and "уже содержит" in o and b.state().get("changedBlocks") == 0, "the same image again: nothing written")
    # the stock interface
    rc, o = b.sh("update-host-flash file:///tmp/new.bin")
    check(rc == 0 and b.chip()[:len(new)] == new, "update-host-flash file:///... writes through reimu-pns-flash")
    rc, o = b.sh("update-host-flash file:///tmp/bad-other-board.bin")
    check(rc != 0 and b.chip()[:len(new)] == new, "update-host-flash refuses another board's image")
    rc, o = b.sh("reimu-pns-flash write /tmp/orig.bin")
    check(rc == 0 and b.chip() == orig, "original restored")
    b.ssh("rm -f /tmp/orig.bin /tmp/bad-*.bin")


KILLALL = rb"""for p in /proc/[0-9]*; do
    c=$(tr '\000' ' ' < $p/cmdline 2>/dev/null)
    case "$c" in *bin/reimu-pns-flash\ write*|reimu-flash\ write*) kill -9 ${p#/proc/} ;; esac
done
"""


def restore(b, orig, what, path=None):
    # the backup of the last job (or PATH), where the tool says it is (RAM,
    # or the BMC flash's copy: one copy per content)
    o = path or b.state().get("backup", "?")
    rc, o2 = b.sh("reimu-pns-flash write %s" % o.strip())
    check(rc == 0 and b.chip() == orig, "%s: restored from the backup %s" % (what, o.strip()))
    if rc:
        print("    " + o2.replace("\n", "\n    "))


def t_faults(b):
    orig, new, bad = images()
    if not ensure_fault_so():
        check(False, "pns-fault.so (LD_PRELOAD) for the fault tests")
        return
    b.scp(FAULT, "/tmp/pns-fault.so")
    put(b, new, "/tmp/new.bin")
    pre = "LD_PRELOAD=/tmp/pns-fault.so "

    # writes that come back wrong: found by the read-back, rewritten
    rc, o = b.sh(pre + "PNS_FAULT=flip:3 reimu-pns-flash write /tmp/new.bin")
    check(rc == 0 and "3 blocks differ after writing, writing them again" in o and b.chip()[:len(new)] == new,
          "3 writes lost: detected, rewritten, verified")
    check(not b.gpio.o0_now(), "O0 = 0 after")
    rc, o = b.sh("reimu-pns-flash write %s" % b.state().get("backup", "?"))
    check(rc == 0 and b.chip() == orig, "restored (a backup of this chip: restore)")

    # a chip that can't be written
    rc, o = b.sh(pre + "PNS_FAULT=flipall REIMU_PNS_TRIES=2 reimu-pns-flash write /tmp/new.bin")
    st = b.state()
    check(rc != 0 and st.get("state") == "failed" and "Запись не удалась" in st.get("message", "")
          and "Резервная копия флеша: /" in st.get("message", ""),
          "every write lost: failed, reported with the backup (%s)" % st.get("message", "")[:120])
    check(not b.gpio.o0_now(), "O0 = 0 after the failure")
    rc, o = b.sh("gzip -dc %s | sha256sum" % st.get("backup"))
    check(sha(orig) in o, "the backup is the chip before the write")
    restore(b, orig, "after the failed write")

    # I/O errors (every reimu-flash run fails at its first write)
    rc, o = b.sh(pre + "PNS_FAULT=eio:1 reimu-pns-flash write /tmp/new.bin")
    st = b.state()
    check(rc != 0 and st.get("state") == "failed" and "Input/output error" in o, "I/O errors: failed, reported")
    check(not b.gpio.o0_now(), "O0 = 0 after the I/O errors")
    restore(b, orig, "after the I/O errors")

    # killed in the middle of the write: the guard switches the flash back
    b.ssh(pre + "PNS_FAULT=slow:40 setsid nohup reimu-pns-flash write /tmp/new.bin >/tmp/w.log 2>&1 &", timeout=30)
    ok = False
    for i in range(120):
        st = b.state()
        if st.get("phase") == "write" and st.get("state") == "running" and st.get("progress", 0) >= 42:
            ok = True
            break
        time.sleep(1)
    check(ok, "write running (%s %s%%)" % (st.get("phase"), st.get("progress")))
    check(b.gpio.o0_now(), "O0 = 1 while writing")
    b.ssh("kill -9 %d" % st.get("pid", 0))
    t0 = time.time()
    while time.time() - t0 < 15 and b.gpio.o0_now():
        time.sleep(0.5)
    check(not b.gpio.o0_now(), "kill -9: the guard switched the flash back to the host in %.1f s" % (time.time() - t0))
    time.sleep(2)
    st = b.state()
    check(st.get("state") == "interrupted", "state: interrupted (%s)" % st.get("message"))
    rc, o = b.sh("ps | grep -c '[r]eimu-flash write'")
    check(o.strip() == "0", "no reimu-flash left writing")
    check(b.ssh("ls %s" % st.get("backup")).returncode == 0, "backup there: %s" % st.get("backup"))
    killed = st.get("backup")
    rc, o = b.sh("reimu-pns-flash read /tmp/reimu-pns/after-kill.bin >/dev/null; reimu-pns-flash version /tmp/reimu-pns/after-kill.bin; rm -f /tmp/reimu-pns/after-kill.bin*")
    check(rc == 0, "the next job runs (lock free): chip is a mix now")
    restore(b, orig, "after kill -9", killed)

    # everything killed (the guard too): the next power-on switches it back
    b.ssh(pre + "PNS_FAULT=slow:40 setsid nohup reimu-pns-flash write /tmp/new.bin >/tmp/w.log 2>&1 &", timeout=30)
    for i in range(120):
        st = b.state()
        if st.get("phase") == "write" and st.get("progress", 0) >= 42:
            break
        time.sleep(1)
    # (a script: its own command line must not match)
    put(b, KILLALL, "/tmp/killall-pns.sh")
    for i in range(5):
        b.ssh("sh /tmp/killall-pns.sh 2>/dev/null")
        if b.out("ps -o args | grep -c '^[r]eimu-flash write\\|bin/[r]eimu-pns-flash write'").strip() == "0":
            break
        time.sleep(1)
    time.sleep(3)
    check(b.gpio.o0_now(), "everything killed: O0 left at 1")
    t0 = b.gpio.mark()
    rc, o = b.sh("server_pwr_on; echo rc=$?")
    s = b.gpio.since(t0)
    press = [x for x in s if x[2]]
    check(press and not any(x[1] for x in s if x[0] >= press[0][0]),
          "power-on: O0 = 0 before the power button is pressed (%s)" % o.replace("\n", " "))
    restore(b, orig, "after killing everything")
    st = b.state()
    check(st.get("state") == "ok", "the next job ran (the stale one marked interrupted)")


def redfish(method, path, body=None, ctype="application/json", timeout=180):
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    rq = urllib.request.Request("https://127.0.0.1:%d%s" % (T.HTTPS, path), data=data, method=method,
                                headers={"Authorization": "Basic " + base64.b64encode(b"root:0penBmc").decode(),
                                         "Content-Type": ctype})
    try:
        with urllib.request.urlopen(rq, context=ctx, timeout=timeout) as r:
            t = r.read()
            return r.status, json.loads(t) if t else None
    except urllib.error.HTTPError as e:
        t = e.read()
        try:
            return e.code, json.loads(t)
        except ValueError:
            return e.code, t.decode(errors="replace")


PF = "/xyz/openbmc_project/reimu/pns_flash"


def pf_call(method, *args):
    st, r = redfish("POST", "%s/action/%s" % (PF, method), {"data": list(args)})
    try:
        return json.loads(r["data"])
    except (TypeError, KeyError, ValueError):
        return {"ok": False, "message": "HTTP %s %s" % (st, str(r)[:200])}


def pf_json():
    st, r = redfish("GET", PF)
    return json.loads(r["data"]["Json"]) if st == 200 else {}


def pf_upload(data, chunk=512 * 1024, wrong_sha=False):
    for off in range(0, len(data), chunk):
        part = data[off:off + chunk]
        r = pf_call("Upload", off, "ff:%d" % len(part) if part == b"\xff" * len(part) else base64.b64encode(part).decode())
        if not r.get("ok"):
            return r
    return pf_call("Run", "upload-done", "0" * 64 if wrong_sha else sha(data))


def pf_job():
    """the job state now (to tell the next one from it: BMC and host clocks differ)"""
    s = pf_json().get("state") or {}
    return (s.get("pid"), s.get("started"))


def pf_wait(before, timeout=900):
    end = time.time() + timeout
    while time.time() < end:
        s = pf_json().get("state") or {}
        if (s.get("pid"), s.get("started")) != before and s.get("state") in ("ok", "failed", "interrupted"):
            return s
        time.sleep(2)
    return {}


def t_power(b):
    orig, new, bad = images()
    put(b, new, "/tmp/new.bin")
    # the platform on: refused, the switch never touched
    check(b.power(True), "platform on (POWER_IN = 1): CurrentHostState Running")
    t0 = b.gpio.mark()
    for cmd in ("read", "write /tmp/new.bin", "version --read"):
        rc, o = b.sh("reimu-pns-flash " + cmd)
        check(rc != 0 and "Платформа включена" in o, "refused while on: %s (%s)" % (cmd, o.splitlines()[-1] if o else ""))
    r = pf_call("Run", "read", "")
    check(not r.get("ok") and "Платформа включена" in r.get("message", ""), "web: read refused while on (%s)" % r.get("message"))
    check(not any(x[1] for x in b.gpio.since(t0)) and b.chip() == orig, "O0 never 1, chip unchanged")
    check(b.power(False), "platform off again")

    # a write in progress: nothing powers the platform on
    if ensure_fault_so():
        b.scp(FAULT, "/tmp/pns-fault.so")
        slow = "LD_PRELOAD=/tmp/pns-fault.so PNS_FAULT=slow:30 "
    else:
        slow = ""
    t0 = b.gpio.mark()
    b.ssh(slow + "setsid nohup reimu-pns-flash write /tmp/new.bin >/tmp/w.log 2>&1 &", timeout=30)
    running = False
    for i in range(60):
        if b.ssh("flock -n /run/reimu-pns/lock true").returncode != 0:
            running = True
            break
        time.sleep(1)
    time.sleep(3)
    check(running and b.state().get("state") == "running", "write running (the lock held)")
    rc, o = b.sh("t=$(date +%s); server_pwr_on; echo rc=$? $(( $(date +%s) - t ))s")
    m = re.search(r"rc=(\d+) (\d+)s", o)
    check(m and m.group(1) == "53" and 10 <= int(m.group(2)) <= 30 and "can't be powered on" in o,
          "server_pwr_on during the write: waits for the lock (bounded), then refused (%s)" % o.replace("\n", " ")[-200:])
    n0 = b.out("journalctl -u host-poweron --no-pager | grep -c \"can't be powered on\"").strip()
    s, r = redfish("POST", "/redfish/v1/Systems/system/Actions/ComputerSystem.Reset", {"ResetType": "On"})
    time.sleep(25)
    n1 = b.out("journalctl -u host-poweron --no-pager | grep -c \"can't be powered on\"").strip()
    check(n1.isdigit() and n0.isdigit() and int(n1) > int(n0), "Redfish power on (HTTP %s): host-poweron refused by server_ctl" % s)
    rc, o = b.sh("busctl set-property xyz.openbmc_project.State.Host /xyz/openbmc_project/state/host0 "
                 "xyz.openbmc_project.State.Host RequestedHostTransition s xyz.openbmc_project.State.Host.Transition.On")
    time.sleep(3)
    # the platform powers up anyway (its own button): the write goes on
    b.gpio.power_in(True)
    for i in range(600):
        st = b.state()
        if st.get("state") != "running":
            break
        time.sleep(1)
    b.gpio.power_in(False)
    s = b.gpio.since(t0)
    during = [x for x in s if x[0] <= time.time()]
    check(not any(x[2] for x in during), "the power button was never pressed during the write")
    check(st.get("state") == "ok" and "Платформа включилась во время записи" in st.get("warning", ""),
          "the platform came up during the write: write finished, reported (%s)" % st.get("warning"))
    check(b.chip()[:len(new)] == new and not b.gpio.o0_now(), "chip written, O0 = 0")
    b.power(False)
    t0 = b.gpio.mark()
    rc, o = b.sh("server_pwr_on; echo rc=$?")
    s = b.gpio.since(t0)
    check("rc=0" in o and any(x[2] for x in s) and not any(x[1] for x in s),
          "after the write: power-on works, O0 = 0 (%s)" % o.replace("\n", " "))
    rc, o = b.sh("reimu-pns-flash write %s" % b.state().get("backup", "?"))
    check(rc == 0 and b.chip() == orig, "restored")


def t_web(b):
    orig, new, bad = images()
    j = pf_json()
    check(j.get("tool") is True and (j.get("chip") or {}).get("info", {}).get("dtb", {}).get("version") == "1.0_2025-02-06",
          "GET %s: the chip's versions" % PF)
    r = pf_upload(new, wrong_sha=True)
    check(not r.get("ok") and "sha256" in r.get("message", ""), "upload with a wrong sha256: refused (%s)" % r.get("message"))
    r = pf_upload(bad["other-board"])
    check(not r.get("ok") and any("другой платы" in e for e in r.get("check", {}).get("errors", [])),
          "another board's image: the check fails (%s)" % (r.get("check", {}).get("errors")))
    t0 = pf_job()
    r = pf_call("Run", "write", "upload")
    s = pf_wait(t0, 300)
    check(s.get("state") == "failed" and b.chip() == orig, "its write fails in the tool too, chip unchanged")
    # a job's result is in its state file before its process ends (its EXIT
    # trap: the flash back to the host, the chip's reset): an upload then is
    # not refused as "busy" but waits for the end (CI pns.web: the refused
    # upload left the other board's image, written next; REGRESSIONS 177)
    b.sh("cat > /tmp/fakejob <<'EOF'\n"
         "printf '{\"job\":\"write\",\"state\":\"failed\",\"pid\":%d,\"message\":\"fake\"}\\n' $$ > /run/reimu-pns/state.json\n"
         "sleep 4\nEOF\n"
         "systemd-run --unit=reimu-pns-job --collect sh /tmp/fakejob; sleep 1")
    t1 = time.time()
    r = pf_call("Upload", 0, base64.b64encode(new[:4096]).decode())
    check(r.get("ok") and time.time() - t1 > 1, "an upload while the finished job still exits: waits for it, not refused (%s, %.1f s)" % (r.get("message"), time.time() - t1))
    r = pf_upload(new)
    c = r.get("check", {})
    check(r.get("ok") and c.get("image", {}).get("board") == "uatx_445" and c.get("covers") == [0, len(new)],
          "upload in chunks + sha256: checked ok, covers 0x0-0x%x" % len(new))
    j = pf_json()
    check((j.get("upload") or {}).get("size") == len(new), "the upload is listed")
    t0 = pf_job()
    r = pf_call("Run", "write", "upload")
    check(r.get("ok"), "write started (%s)" % r.get("message"))
    r2 = pf_call("Run", "read", "")
    check(not r2.get("ok"), "a second job meanwhile refused (%s)" % r2.get("message"))
    s = pf_wait(t0)
    check(s.get("state") == "ok" and b.chip()[:len(new)] == new and b.chip()[len(new):] == orig[len(new):],
          "written and verified: %s" % s.get("message", "")[:100])
    j = pf_json()
    # the chip before the write: once, the BMC flash's copy ("last"), not again in RAM
    kept, bk = j.get("kept") or {}, j.get("backups") or []
    check(kept.get("sha256") == sha(orig) and not any(x.get("sha256") == sha(orig) for x in bk),
          "the backup before the write is listed with its sha256, once (on the BMC flash)")
    # download it like the page: chunks, the erased ones without data
    name, size = "last", None
    check(kept.get("size", 1 << 30) < 4 << 20, "kept gzipped: %d KiB" % (kept.get("size", 0) >> 10))
    out = bytearray()
    n_ff = 0
    off = 0
    while size is None or off < size:
        r = pf_call("Download", name, off, 1 << 20)
        size = r.get("size", 0)
        off += r.get("length", 0) or (1 << 20)
        if r.get("ff"):
            n_ff += 1
            out += b"\xff" * r["length"]
        else:
            out += base64.b64decode(r["data"])
    check(bytes(out) == orig, "download of the backup = the original dump (%d of %d MiB sent as 0xff)" % (n_ff, size >> 20))
    check(b.out("ls /tmp/reimu-pns/.download.bin 2>/dev/null").strip() == "", "the unpacked copy dropped after the last chunk")
    rc, o = b.sh("df -k /tmp | tail -1; ls -la /tmp/reimu-pns")
    print("    " + o.replace("\n", "\n    "))
    r = pf_call("Download", "../../etc/shadow", 0, 100)
    check(not r.get("ok"), "download of another file refused")
    t0 = pf_job()
    r = pf_call("Run", "write", name)
    s = pf_wait(t0)
    check(s.get("state") == "ok" and b.chip() == orig, "write the backup back from the web: the original again")
    # "last": the chip before the last write (that one wrote the original
    # over the new image), kept gzipped on the BMC flash
    t0 = pf_job()
    r = pf_call("Run", "write", "last")
    s = pf_wait(t0)
    check(s.get("state") == "ok" and b.chip() == new + orig[len(new):],
          "write \"last\" (the gzip copy on the BMC flash): the chip before the last write (%s; %s)"
          % (r.get("message"), s.get("message", "")[:120]))
    # (that write's own "before": the original, the BMC flash's copy now; the
    # new image's copy moved to RAM before it was replaced)
    j = pf_json()
    check((j.get("kept") or {}).get("sha256") == sha(orig) and any(x.get("sha256") == sha(new + orig[len(new):]) for x in j.get("backups") or []),
          "each content once: the original on the BMC flash, the new image's copy moved to RAM")
    t0 = pf_job()
    r = pf_call("Run", "write", "last")
    s = pf_wait(t0)
    check(s.get("state") == "ok" and b.chip() == orig, "and \"last\" again: the original")
    check(b.power(True), "platform on")
    # (the upload is gone: written; a backup instead)
    r = pf_call("Run", "write", (pf_json().get("backups") or [{}])[0].get("name", "?"))
    check(not r.get("ok") and "Платформа включена" in r.get("message", ""), "web: write refused while on (%s)" % r.get("message"))
    check(not (pf_json().get("upload")), "the written upload was removed from RAM")
    if E2E:
        e2e(b, new)
    check(b.power(False), "platform off")


def e2e(b, new):
    spec = os.path.join(HERE, "..", "e2e", "pns.qemu.mjs")
    if not os.path.exists(spec):
        spec = os.path.join(HERE, "pns.qemu.mjs")
    d = os.path.join(E2E, ".pns-e2e.mjs")
    shutil.copyfile(spec, d)
    if not os.path.exists(os.path.join(E2E, "common.mjs")):
        shutil.copyfile(os.path.join(os.path.dirname(spec), "common.mjs"), os.path.join(E2E, "common.mjs"))
    put_local = os.path.join(W, "pns-new-e2e.bin")
    shutil.copyfile(NEW, put_local)
    env = dict(os.environ, BASE="https://127.0.0.1:%d" % T.HTTPS, PNS_IMAGE=put_local, OUT=os.path.join(W, "shots"))
    # the page while the platform is on, then off: the write
    try:
        r = subprocess.run(["node", d, "on"], env=env, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired as e:
        # what it had said before it hung: without this the log has only the timeout
        out = e.stdout or b""
        print("    HUNG, said so far: " + (out.decode(errors="replace") if isinstance(out, bytes) else out).strip().replace("\n", "\n    "))
        raise
    print("    " + (r.stdout + r.stderr).strip().replace("\n", "\n    "))
    check(r.returncode == 0, "browser: the PNS card while the platform is on")
    b.power(False)
    r = subprocess.run(["node", d, "write"], env=env, capture_output=True, text=True, timeout=1500)
    print("    " + (r.stdout + r.stderr).strip().replace("\n", "\n    "))
    check(r.returncode == 0 and b.chip()[:len(new)] == new, "browser: upload, check, write of the new image")
    r = subprocess.run(["node", d, "restore"], env=env, capture_output=True, text=True, timeout=1500)
    print("    " + (r.stdout + r.stderr).strip().replace("\n", "\n    "))
    check(r.returncode == 0 and b.chip() == open(ORIG, "rb").read(), "browser: the backup written back")


def t_bmcupdate(b):
    tar = os.path.join(W, "reimu-ab.tar")
    st, r = redfish("GET", "/redfish/v1/Managers/bmc")
    ver = b.out(". /etc/os-release; echo $VERSION_ID").strip()
    check(st == 200 and r.get("FirmwareVersion") == ver, "Managers/bmc FirmwareVersion from reimu-abd: %s" % r.get("FirmwareVersion"))
    st, r = redfish("GET", "/redfish/v1/UpdateService/FirmwareInventory")
    check(st == 200 and r.get("Members@odata.count", 0) >= 1, "FirmwareInventory: %s" % r.get("Members"))
    # garbage: refused at once
    t0 = time.time()
    st, r = redfish("POST", "/redfish/v1/UpdateService", os.urandom(300000), "application/octet-stream")
    check(400 <= st < 500 and time.time() - t0 < 30, "a non-update upload: HTTP %d in %.0f s (%s)" % (st, time.time() - t0, str(r)[:160]))
    j = json.loads(redfish("GET", "/xyz/openbmc_project/reimu/ab")[1]["data"]["Json"])
    check(j.get("upload", {}).get("ok") is False and "отклонён" in j["upload"].get("message", ""),
          "the reason for the web UI: %s" % j.get("upload", {}).get("message"))
    check(b.out("ls /tmp/images | wc -l").strip() == "0", "nothing left in /tmp/images")
    # the update
    b.ssh("flash_eraseall /dev/mtd/rofs-b >/dev/null 2>&1; true", timeout=300)
    t0 = time.time()
    st, r = redfish("POST", "/redfish/v1/UpdateService", open(tar, "rb").read(), "application/octet-stream", timeout=600)
    check(st in (200, 202) and isinstance(r, dict) and "TaskState" in json.dumps(r), "upload of reimu-ab.tar: HTTP %d, a task" % st)
    task = r.get("@odata.id") if isinstance(r, dict) else None
    end = time.time() + 1200
    j = {}
    while time.time() < end:
        j = json.loads(redfish("GET", "/xyz/openbmc_project/reimu/ab")[1]["data"]["Json"])
        if (j.get("job") or {}).get("state") in ("ok", "failed"):
            break
        time.sleep(5)
    job = j.get("job") or {}
    check(job.get("state") == "ok" and job.get("progress") == 100, "reimu-ab install through reimu-abd: %s" % job.get("message"))
    if task:
        st, t = redfish("GET", task)
        check(st == 200 and t.get("TaskState") == "Completed", "Redfish task %s: %s" % (task, t.get("TaskState")))
    e = T.benv(b, "reimu_slot", "reimu_pending", "reimu_tries")
    check(e == {"reimu_slot": "b", "reimu_pending": "1", "reimu_tries": "0"}, "slot B next, pending (%s)" % e)
    check(b.ssh("reimu-ab verify b").returncode == 0, "slot B intact")
    check(b.out("ls /tmp/images | wc -l").strip() == "0", "the image removed from RAM")
    # the reboot (the web UI's button: Manager.Reset)
    st, r = redfish("POST", "/redfish/v1/Managers/bmc/Actions/Manager.Reset", {"ResetType": "GracefulRestart"})
    check(st in (200, 204), "Manager.Reset: %d" % st)
    check(b.wait_console(r"reimu\.slot=b", 400, len(b.console()) - 10) is not None, "U-Boot boots slot B")
    check(b.wait_ssh(600), "up again")
    check(T.ab_state(b) == "kernel=b rofs=b state=ok", "running slot B (%s)" % T.ab_state(b))
    ok = False
    for i in range(80):
        e = T.benv(b, "reimu_pending", "reimu_slot")
        if e.get("reimu_pending") == "0":
            ok = True
            break
        time.sleep(5)
    check(ok and e.get("reimu_slot") == "b", "update confirmed (%s)" % e)

# ------------------------------------------------------------------ restores
SC = "/tmp/sc"


def chip_to(b, kind, orig, bad):
    """the chip: orig (the dump), blank (erased from 0x0 past the device
    tree), half (the boot area erased, the device tree there: a write cut
    short), other (another board's image: its device tree)"""
    if kind == "orig" and b.chip() == orig:
        return True
    if kind == "half" and b.chip()[DTB_OFF:] != orig[DTB_OFF:] and not chip_to(b, "orig", orig, bad):
        return False
    if kind in ("blank", "half"):
        n = 8 if kind == "blank" else 1
        rc, o = b.sh("[ -f %s/ff%d ] || dd if=/dev/zero bs=1M count=%d 2>/dev/null | tr '\\000' '\\377' > %s/ff%d; "
                     "reimu-pns-flash with-chip sh -c 'reimu-flash write $PNS_DEV 0 %s/ff%d 3 >/dev/null'"
                     % (SC, n, n, SC, n, SC, n))
        c = b.chip()
        ok = rc == 0 and c[:n * MiB] == b"\xff" * (n * MiB) and (kind == "blank" or c[DTB_OFF:] == orig[DTB_OFF:])
    else:
        rc, o = b.sh("reimu-pns-flash write %s/%s.bin%s --any-board --blank-ok" % (SC, kind, ".gz" if kind == "orig" else ""))
        c = b.chip()
        ok = rc == 0 and (c == orig if kind == "orig" else c[:len(bad["other-board"])] == bad["other-board"])
    if not ok:
        print("    chip -> %s: rc %d %s" % (kind, rc, o[-300:]))
        if "не найден" in o:
            # a file the test put there is gone (seen once in a while): what
            # /tmp/sc holds, since when the BMC is up, what touched files
            _, d = b.sh("cat /proc/uptime; { ls -la --full-time %s /tmp/reimu-pns 2>/dev/null || ls -lae %s /tmp/reimu-pns; }; df -k /tmp; "
                        "journalctl -b --no-pager -o short-monotonic | grep -iE 'tmpfiles|oom|/tmp/sc|reimu-pns-flash' | tail -40" % (SC, SC))
            print("    " + d.replace("\n", "\n    "))
    return ok


def wr(b, path, *opts):
    rc, o = b.sh("reimu-pns-flash write %s %s" % (path, " ".join(opts)))
    return rc, o.replace("\n", " ")[-220:]


def t_sidecar(b):
    """a restore (the image's sha256 in its .sha256) proves the file intact,
    not whose it is: the board is checked all the same; a chip without a
    device tree takes only a backup this BMC made of this chip"""
    orig, new, bad = images()
    b.ssh("rm -rf %s; mkdir -p %s" % (SC, SC))
    for name, data in (("orig", orig), ("new", new), ("other", bad["other-board"])):
        put(b, data, "%s/%s.bin" % (SC, name))
    # a release of another board as shipped: pns.bin + pns.bin.sha256
    b.sh("cd %s && cp other.bin foreign.bin && sha256sum foreign.bin > foreign.bin.sha256 && gzip orig.bin" % SC)
    # a file made, then the clock 30 days ahead (as QEMU's 1970 set to now
    # later), /tmp cleaned, the clock back: the file still there (REGRESSIONS 177)
    rc, o = b.sh(": > %s/.aged; d=$(date +%%s); date -s @$((d + 2592000)) >/dev/null || { echo clock not set; exit 1; }; "
                 "systemd-tmpfiles --clean; "
                 # back, not below the uptime (the kernel refuses it; QEMU's clock starts at 0)
                 "t=$(($(date +%%s) - 2592000)); u=$(cut -d. -f1 /proc/uptime); [ $t -gt $u ] || t=$((u + 1)); "
                 "date -s @$t >/dev/null || { echo clock not back; exit 1; }; "
                 "[ -e %s/.aged ] && echo kept || echo gone" % (SC, SC))
    check(rc == 0 and o.strip().splitlines()[-1:] == ["kept"], "the test's files outlive systemd-tmpfiles-clean (%s)" % o.strip())
    # (/tmp is RAM: the chip-sized ones gzipped)

    # --- not a restore
    check(chip_to(b, "blank", orig, bad), "chip erased")
    rc, o = wr(b, SC + "/new.bin")
    check(rc != 0 and "читается пустым" in o and b.chip()[:MiB] == b"\xff" * MiB,
          "an image onto an erased chip: refused without --blank-ok (%s)" % o)
    check(chip_to(b, "half", orig, bad), "chip half-written (boot area erased, device tree there)")
    rc, o = wr(b, SC + "/new.bin")
    check(rc != 0 and ("нет образа Lintel" in o or "читается пустым" in o) and b.chip()[:MiB] == b"\xff" * MiB,
          "an image onto a half-written chip: refused without --blank-ok (%s)" % o)
    rc, o = wr(b, SC + "/new.bin", "--blank-ok")
    check(rc == 0 and b.chip()[:len(new)] == new, "--blank-ok: this board's image onto it (%s)" % o)

    # --- a foreign image with a matching .sha256
    check(chip_to(b, "orig", orig, bad), "chip: the dump (this board's device tree)")
    rc, o = wr(b, SC + "/foreign.bin")
    check(rc != 0 and "другой платы" in o and b.chip() == orig,
          "another board's image + its .sha256 onto this board's chip: refused (%s)" % o)
    check(chip_to(b, "blank", orig, bad), "chip erased")
    rc, o = wr(b, SC + "/foreign.bin")
    check(rc != 0 and "Плата неизвестна" in o and b.chip()[:MiB] == b"\xff" * MiB,
          "another board's image + its .sha256 onto an erased chip: refused without --any-board (%s)" % o)
    rc, o = wr(b, SC + "/foreign.bin", "--any-board")
    check(rc == 0 and b.chip()[:len(bad["other-board"])] == bad["other-board"],
          "... with --any-board: written (%s)" % o)

    # --- this board's own backup (made here: the .sha256 says so)
    check(chip_to(b, "orig", orig, bad), "chip: the dump")
    rc, o = b.sh("reimu-pns-flash read")
    bk = o.strip().splitlines()[-1] if o.strip() else "?"
    side = bk[:-3] + ".sha256" if bk.endswith(".gz") else bk + ".sha256"
    rc2, sc = b.sh("cat %s" % side)
    lines = sc.splitlines()
    # (a copy: the backups in RAM are pruned to the newest 4)
    b.sh("cp %s %s/own.bin.gz && cp %s %s/own.bin.sha256" % (bk, SC, side, SC))
    bk, side = SC + "/own.bin.gz", SC + "/own.bin.sha256"
    check(rc == 0 and len(lines) == 3 and lines[0].startswith(sha(orig))
          and re.match(r"# reimu-pns-flash: bmc=98:a7:b0:00:00:01 jedec=20ba20 size=67108864 date=\S+ "
                       r"board=mcst,e8c2_1e8sv-uatx_445$", lines[1])
          and lines[2].startswith("# image: kind=lintel boot=release-2.30.13.1-E8C2"),
          "a backup's .sha256 records who made it, of what: %s" % " | ".join(lines))
    for kind in ("blank", "half"):
        check(chip_to(b, kind, orig, bad), "chip -> %s" % kind)
        rc, o = wr(b, bk)
        check(rc == 0 and b.chip() == orig, "own backup onto a %s chip: restored (%s)" % (kind, o))
    rc, o = b.sh("reimu-pns-flash write %s/new.bin" % SC)
    check(rc == 0 and b.chip()[:len(new)] == new, "chip: this board's other image")
    rc, o = wr(b, bk)
    check(rc == 0 and b.chip() == orig, "own backup onto a chip with this board's device tree: restored (%s)" % o)
    check(chip_to(b, "other", orig, bad), "chip: another board's image")
    rc, o = wr(b, bk)
    check(rc != 0 and "другой платы" in o, "own backup onto a chip with another board's device tree: refused (%s)" % o)
    rc, o = wr(b, bk, "--any-board")
    check(rc == 0 and b.chip() == orig, "... with --any-board: restored (%s)" % o)

    # --- a backup made by another BMC (copied here with its .sha256)
    b.sh("cd %s && cp %s from-other-bmc.bin.gz && sed '1s#  .*#  from-other-bmc.bin#; 2s#bmc=[^ ]*#bmc=02:00:00:00:00:99#' "
         "%s > from-other-bmc.bin.sha256" % (SC, bk, side))
    check(chip_to(b, "blank", orig, bad), "chip erased")
    rc, o = wr(b, SC + "/from-other-bmc.bin.gz")
    check(rc != 0 and "Плата неизвестна" in o, "another BMC's backup onto an erased chip: refused (%s)" % o)
    rc, o = wr(b, SC + "/from-other-bmc.bin.gz --any-board")
    check(rc == 0 and b.chip() == orig, "... with --any-board: written")
    # an old .sha256 (the sum only): restorable where the board can be checked
    b.sh("cd %s && rm -f from-other-bmc.* && cp %s plain.bin.gz && head -1 %s > plain.bin.sha256" % (SC, bk, side))
    check(chip_to(b, "half", orig, bad), "chip half-written")
    rc, o = wr(b, SC + "/plain.bin.gz")
    check(rc == 0 and b.chip() == orig, "a .sha256 without the provenance line, chip with this board's device tree: restored (%s)" % o)

    # --- reimu-pns-flash read FILE: restorable
    b.ssh("rm -f %s/plain.* %s/own.*" % (SC, SC))
    rc, o = b.sh("reimu-pns-flash read %s/mine.bin" % SC)
    check(rc == 0 and chip_to(b, "blank", orig, bad), "read FILE, chip erased")
    rc, o = wr(b, SC + "/mine.bin")
    check(rc == 0 and b.chip() == orig, "read FILE backup onto an erased chip: restored (%s)" % o)
    b.ssh("rm -f %s/mine.*" % SC)
    # "last" (the copy on the BMC flash)
    rc, o = b.sh("grep -c '^# reimu-pns-flash: bmc=' /var/lib/reimu-pns/backup-last.bin.sha256")
    check(o.strip() == "1", "backup-last.bin.sha256 keeps the provenance line")
    check(chip_to(b, "orig", orig, bad), "the dump again")
    b.ssh("rm -rf %s" % SC)


# ------------------------------------------------------------------ power-on vs jobs
def journal_refusals(b, since):
    return b.out("journalctl --no-pager -o cat --since '%s' | grep -ciE \"can't be powered on|rc 53|refused\"" % since).strip()


def t_afterjob(b):
    """power-on right after a PNS job ended (CLI and web): not refused"""
    b.power(False)
    b.gpio.auto_on = 1
    try:
        for i in range(2):
            t0 = b.gpio.mark()
            rc, o = b.sh("reimu-pns-flash version --read >/dev/null; t=$(date +%s); server_pwr_on; echo rc=$? $(( $(date +%s) - t ))s")
            s = b.gpio.since(t0)
            check("rc=0" in o and any(x[2] for x in s), "server_pwr_on right after version --read: %s" % o.replace("\n", " "))
            check(b.power(False), "off again")
        # the web job: power-on as soon as its state says ok
        before = pf_job()
        r = pf_call("Run", "read", "")
        check(r.get("ok"), "web read started (%s)" % r.get("message"))
        t0 = b.gpio.mark()
        rc, o = b.sh("i=0; until grep -q '\"state\":\"ok\"' /run/reimu-pns/state.json && [ \"$(sed -n 's/.*\"started\":\\([0-9]*\\).*/\\1/p' /run/reimu-pns/state.json)\" != '%s' ]; "
                     "do i=$((i+1)); [ $i -gt 3000 ] && break; sleep 0.1; done; t=$(date +%%s); server_pwr_on; echo rc=$? $(( $(date +%%s) - t ))s"
                     % (before[1] or ""), timeout=600)
        s = b.gpio.since(t0)
        check("rc=0" in o and any(x[2] for x in s), "server_pwr_on right after the web job: %s" % o.replace("\n", " "))
        check(b.power(False), "off again")
    finally:
        b.gpio.auto_on = None
        b.gpio.power_in(False)


def t_press(b):
    """a PNS job started right after the power button was pressed (power
    good not there yet) is refused: the host would boot without its flash"""
    orig, new, bad = images()
    b.power(False)
    b.gpio.auto_on = 3
    try:
        t0 = b.gpio.mark()
        rc, o = b.sh("(server_pwr_on >/tmp/pwr.log 2>&1 &); sleep 0.5; reimu-pns-flash read /tmp/x.bin; echo rc=$?; rm -f /tmp/x.bin*")
        s = b.gpio.since(t0)
        check("rc=0" not in o and not any(x[1] for x in s),
              "server_pwr_on, a read 0.5 s later: refused, O0 never 1 (%s)" % o.replace("\n", " ")[-160:])
        check(b.power(True), "the platform came up (3 s after the button)")
    finally:
        b.gpio.auto_on = None
    check(b.power(False), "off")
    # host-poweron (Redfish On) and a platform that doesn't come up: the
    # whole power-on attempt (server_pwr_on 10 s + server_watchdog_reset 10 s)
    for delay in (1, 12):
        b.ssh("systemctl reset-failed host-poweron 2>/dev/null")
        t0 = b.gpio.mark()
        st, r = redfish("POST", "/redfish/v1/Systems/system/Actions/ComputerSystem.Reset", {"ResetType": "On"})
        pressed = None
        for i in range(100):
            p = [x for x in b.gpio.since(t0) if x[2]]
            if p:
                pressed = p[0][0]
                break
            time.sleep(0.1)
        time.sleep(max(0, pressed + delay - time.time()) if pressed else 0)
        t1 = b.gpio.mark()
        rc, o = b.sh("reimu-pns-flash read /tmp/x.bin; echo rc=$?; rm -f /tmp/x.bin*")
        check(pressed and "rc=0" not in o and not any(x[1] for x in b.gpio.since(t1)),
              "Redfish On (HTTP %s), a read %d s after the button: refused (%s)" % (st, delay, o.replace("\n", " ")[-160:]))
        for i in range(60):
            if b.out("systemctl show -p ActiveState --value host-poweron").strip() != "activating":
                break
            time.sleep(1)
    rc, o = b.sh("reimu-pns-flash read /tmp/x.bin >/dev/null; echo rc=$?; rm -f /tmp/x.bin*")
    check("rc=0" in o, "the power-on over (the platform never came up): a read works again (%s)" % o.replace("\n", " ")[-120:])
    check(b.chip() == orig, "chip unchanged")


def t_autopower(b):
    """AUTO_POWER_ON=on, the BMC boots with the platform off: the versions
    are read (reimu-pns-version), then allow_host_boot powers the platform on,
    no refusal"""
    b.power(False)
    chip0 = json.loads(b.out("cat /var/lib/reimu-pns/chip.json") or "{}")
    b.ssh("cp /etc/auto_power_on /tmp/apo.save 2>/dev/null; sed -i 's/^AUTO_POWER_ON=.*/AUTO_POWER_ON=on/' /etc/auto_power_on; sync")
    b.gpio.auto_on = 2
    try:
        # allow_host_boot while a PNS job holds the lock (25 s): refused,
        # said so, powered on once the job is over
        t0 = b.gpio.mark()
        since = b.out("date '+%Y-%m-%d %H:%M:%S'").strip()
        b.ssh("(reimu-pns-flash with-chip sleep 25 >/dev/null 2>&1 &); sleep 2; systemctl restart --no-block allow_host_boot",
              timeout=30)
        for i in range(90):
            if b.gpio.is_on:
                break
            time.sleep(1)
        t_on = time.time() - t0
        time.sleep(2)
        o = b.out("journalctl --no-pager -o cat -u allow_host_boot --since '%s'" % since)
        print("    " + o.strip().replace("\n", "\n    "))
        check(b.gpio.is_on and t_on > 20 and "REFUSED" in o, "allow_host_boot during a PNS job: refused (logged), "
              "powered on after it (%.0f s)" % t_on)
        check(b.power(True) and b.power(False), "off again")
        b.gpio.auto_on = 2
        n = len(b.console())
        b.ssh("(sleep 1; reboot) >/dev/null 2>&1 &", timeout=30)
        check(b.wait_console(r"reimu\.slot=", 400, n) is not None, "BMC reboots")
        t0 = b.gpio.mark()
        check(b.wait_ssh(600), "up again")
        for i in range(60):
            if b.ssh("systemctl is-active -q allow_host_boot").returncode == 0:
                break
            time.sleep(2)
        j = b.out("journalctl -b --no-pager -o cat -u reimu-pns-version -u allow_host_boot -u host-poweron")
        print("    " + "\n    ".join(j.strip().splitlines()[-12:]))
        chip1 = json.loads(b.out("cat /var/lib/reimu-pns/chip.json") or "{}")
        check(chip1.get("source") == "boot" and chip1.get("time") != chip0.get("time"),
              "reimu-pns-version read the versions at boot (%s, %s)" % (chip1.get("source"), chip1.get("time")))
        check("Powering on the platform" in j and "can't be powered on" not in j and "REFUSED" not in j,
              "allow_host_boot powered on, no refusal")
        b.power(True)
        check(any(x[2] for x in b.gpio.samples if x[0] >= t0 - 120) and b.host_state().endswith('Running"'),
              "the power button was pressed, the platform runs (%s)" % b.host_state().strip())
        n53 = b.out("journalctl -b --no-pager -o cat | grep -ciE \"can't be powered on|rc 53\"").strip()
        check(n53 == "0", "no refusal (53) in the journal (%s)" % n53)
    finally:
        b.gpio.auto_on = None
        b.ssh("cp /tmp/apo.save /etc/auto_power_on 2>/dev/null || sed -i 's/^AUTO_POWER_ON=.*/AUTO_POWER_ON=off/' /etc/auto_power_on; sync")
        b.power(False)


# ------------------------------------------------------------------ restart policy
# (unit, RestartUSec as its own file declares it) for the units that set
# their own; the rest: reimu-restart-policy's 5 s
OWN_RESTART = {"reimupwr": "2s", "reimu-kvm": "10s", "reimu-pnsd": "5s", "reimu-hwmon": "5s", "reimu-serial": "2s",
               "xyz.openbmc_project.Chassis.Buttons": "3s", "xyz.openbmc_project.ObjectMapper": "5s"}


def t_restart(b):
    """reimu-restart-policy's drop-ins don't override a unit's own policy"""
    for u, want in OWN_RESTART.items():
        o = b.out("systemctl show -p Restart -p RestartUSec -p StartLimitIntervalUSec %s.service" % u)
        p = dict(l.split("=", 1) for l in o.split())
        check(p.get("RestartUSec") == want and p.get("Restart") == "always" and p.get("StartLimitIntervalUSec") == "0",
              "%s: RestartSec %s as declared, Restart=always, no start limit (%s)" % (u, want, " ".join(o.split())))
    # every drop-in: sets nothing the unit's own file declares
    # (systemd-networkd: its RestartSec=0 without a start limit would spin)
    o = b.out(r"""for d in /lib/systemd/system/*.d/reimu-restart.conf; do u=${d%.d/reimu-restart.conf}; u=${u##*/}
f=/lib/systemd/system/$u; echo $u $(grep -c '^RestartSec=' $f) $(grep -c '^StartLimit' $f) \
$(grep -c '^RestartSec=' $d) $(grep -c '^StartLimit' $d) $(sed -n 's/^Restart=//p' $f) $(sed -n 's/^Restart=//p' $d); done""")
    rows = [l.split() for l in o.strip().splitlines()]
    bad = [r for r in rows if len(r) >= 5 and r[0] != "systemd-networkd.service" and
           ((r[1] != "0" and r[3] != "0") or (r[2] != "0" and r[4] != "0") or (len(r) == 7 and r[5] != r[6]))]
    check(rows and not bad, "%d drop-ins, none overrides what its unit declares (%s)" % (len(rows), bad))
    check(not [r for r in rows if r[0].replace(".service", "") in OWN_RESTART and r[3] != "0"],
          "no drop-in RestartSec on %s" % ", ".join(OWN_RESTART))


GROUPS = [("pnsflash", [("tool", t_tool), ("sidecar", t_sidecar), ("faults", t_faults), ("power", t_power),
                        ("press", t_press), ("restart", t_restart)]),
          ("pnsweb", [("web", t_web), ("afterjob", t_afterjob), ("autopower", t_autopower),
                      ("bmcupdate", t_bmcupdate)])]

if __name__ == "__main__":
    for f in (ORIG, NEW):
        if not os.path.exists(f):
            print("missing %s" % f)
            sys.exit(2)
    for gname, tests in GROUPS:
        tests = [(n, f) for n, f in tests if not ONLY or n in ONLY]
        if not tests:
            continue
        b = PnsBmc(gname, T.fresh(gname), fresh_pns(gname)).start()
        try:
            print("== boot (%s)" % gname, flush=True)
            wait_booted(b)
            # QEMU's clock reads 1970 until it is set: a file the test puts in
            # /tmp before that looks 56 years old afterwards, and
            # systemd-tmpfiles-clean (15 min after boot, /tmp 10 days) removed
            # one not read since (CI pns.sidecar: /tmp/sc/other.bin "не
            # найден"; REGRESSIONS 177): the test's files out of its reach
            b.sh("mkdir -p /run/tmpfiles.d && printf 'x %s\\nx /tmp/*.bin\\nx /tmp/*.log\\n' > /run/tmpfiles.d/reimu-test.conf" % SC)
            for name, fn in tests:
                print("== " + name, flush=True)
                t = time.time()
                try:
                    fn(b)
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    check(False, "%s: %r" % (name, e))
                print("   (%d s)" % (time.time() - t), flush=True)
        finally:
            b.stop()
    failed = T.failed
    print("\n%d failed" % len(failed) + "".join("\n  " + f for f in failed))
    sys.exit(1 if failed else 0)
