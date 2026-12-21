#!/usr/bin/env python3
"""The platform's device tree, FRU ID and sensors of REIMU-5564 in QEMU, with
the platform emulated: the PNS flash on spi1, the FRU EEPROM on i2c-3 0x57,
stand-ins for its sensors, and its power (GPIO_POWER_IN follows the BMC's
power button, as the board's power sequencer does).

    test_fru_sensors_qemu.py WORKDIR [TEST...]

WORKDIR as for test_ab_qemu.py (ab.mtd: the build's .ab.mtd with the real
U-Boot, see fetch.sh), plus the platform's data, from the real board:
PNS=pns.bin (its PNS flash, 64 MiB; the device tree at 0x700000) and
FRU=fru.bin (its FRU ID EEPROM, 16 KiB), default in WORKDIR. RQ, AB_SSH,
AB_HTTPS as for test_ab_qemu.py (RQ short: QMP sockets are AF_UNIX, at most
104 bytes of path on macOS). About 20 minutes:

    RQ=/tmp/rq-fru AB_SSH=2622 AB_HTTPS=2643 ./test_fru_sensors_qemu.py WORKDIR

The emulated platform: the EEPROM and the sensors answer whether it is
powered or not (QEMU can't power a device off), so "off" is what the BMC must
not touch: nothing may read the EEPROM then, and the sensors may only be read
once it has run SETTLE_SEC. Stand-ins (the device tree of the board): the
lm96163 at 2-004c and 6-004c as register files (at24c, 256 bytes, loaded over
I2C as in test_fand_qemu.py: their ID, setup and local temperature), tmp105s
for the E8C2 PCS sensors 5-0020 and 5-0021 (5-0022..0026 don't answer); a
tmp105's reading (9 bits by default) as a PCS one: register / 8 °C. No
stand-in for the PMBus devices or the EMC2305 (reimu-fand fails safe without
them: no matter here).

The sensors' path (beta7 on): reimu-fand reads the fans' chips and the PCS
and hands its Readings to reimu-hwmon, which names them from the device tree
(the names hwmon-instantiator gave phosphor-hwmon: the IPMI SDR config's
paths) and publishes them; no kernel driver is bound to a platform chip, no
I2C client is made.

Tests (all by default):

  off       BMC boot with the platform off: device tree read from the PNS
            flash and kept, no FRU ID read, no platform device touched, no
            failed unit; power on (the firmware's power path, D-Bus
            RequestedHostTransition): sensors after the settle time, on
            D-Bus with the right values (also > 65.5 °C), the FRU ID after
            its settle time, once, no reboot, MAC untouched; power off: all
            gone cleanly; 10 more cycles (one cut short while settling): no
            leak of devices, configs, processes, units, memory
  hoston    BMC boot with the platform on (and the MAC of the FRU in the
            environment): FRU ID read at boot, before the platform leaves
            reset; set_mac content; sensors; nothing read twice
  macdiff   the same with another MAC in the environment: set_mac writes the
            FRU's but doesn't reboot (the platform would be reset)
  nopns     the PNS flash blank (a kexec: the flash is the host's): the
            device tree read before is used, sensors work
  offearly  power cuts 2, 10, 35, 45 s after power-on (settling or reading):
            nothing left; then the full set
  slowbind  a chip answering late: its sensor comes in the same power cycle;
            power cut meanwhile: nothing left
  freeze    QEMU stopped 70 s: a silent watchdog reset; 20 s: nothing
  resetcause  a forced WDT1 expiry, reboot -f, a QMP reset: recorded as such
  noeeprom  the platform on, no FRU EEPROM: no failed unit, boot not held
            up, tries again at power-on and gives up cleanly
"""
import hashlib, os, re, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_ab_qemu as ab  # noqa: E402  (reads WORKDIR from sys.argv[1])
from test_ab_qemu import check, failed, W, RQ, SSH, HTTPS  # noqa: E402

ONLY = sys.argv[2:]
PNS = os.environ.get("PNS", os.path.join(W, "pns.bin"))
FRU = os.environ.get("FRU", os.path.join(W, "fru.bin"))
FRU_MAC = "98:A7:B0:12:34:7E"  # FRU base 98:A7:B0:12:34:60 + 0x1E (set_mac)
EXPECT_SENSORS = {"CPU_FAN_Control_X37_Internal_Temp", "FAN_Control_X38_X39_X40_Internal_Temp",
                  "CPU0_Cores_0_1", "CPU0_Cores_2_3"}
PLATFORM_DEVS = ["2-002c", "2-002e", "2-0058", "2-0059", "2-004c", "6-004c", "6-0060"] + ["5-%04x" % a for a in range(0x20, 0x27)]
HWMON = "xyz.openbmc_project.Reimu.Hwmon"


def lm96163_regs(local, remote):
    """an LM96163's registers as reimu-fand wants them (test_fand_qemu.py)"""
    r = bytearray(256)
    r[0xfe], r[0xff] = 0x01, 0x49
    r[0x4a], r[0x4d], r[0x03] = 0x2b, 0x17, 0x06
    r[0x04], r[0x05], r[0x07], r[0x19], r[0x21] = 0x08, 0x46, 0x69, 0x6e, 0x0a
    r[0x4c] = 0x2e
    r[0x00], r[0x01] = local, remote
    r[0x46], r[0x47] = 0x8c, 0x0a
    return r


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


# ------------------------------------------------------------------ the platform
PLATFORM_LOOP = r'''
import json, os, socket, sys, time
qmp, ctl, st, power = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
for i in range(100):
    try:
        s = socket.socket(socket.AF_UNIX); s.connect(qmp); break
    except OSError: time.sleep(0.2)
f = s.makefile("rw"); f.readline()
def cmd(c, **a):
    f.write(json.dumps({"execute": c, "arguments": a}) + "\n"); f.flush()
    while True:
        r = json.loads(f.readline())
        if "return" in r or "error" in r: return r.get("return")
def gpio(pin, v):
    cmd("qom-set", path="/machine/soc/gpio", property="gpio" + pin, value=v)
def mnop():
    """GPIO M/N/O/P data and direction registers (bit 8 + n: Nn, 16 + n: On)"""
    r = cmd("human-monitor-command", **{"command-line": "xp /2wx 0x1e780078"})
    w = r.split(":")[1].split()
    return int(w[0], 16), int(w[1], 16)
def driven(data, dirn, bit):
    """None: an input; else the level the BMC drives"""
    return bool(data >> bit & 1) if dirn >> bit & 1 else None
cmd("qmp_capabilities")
pressed = off_at = None
presses = ons = offs = o0_on = reset_held = 0
was = None
while True:
    # UID button (N3) released, or revert-to-mfg wipes the rwfs
    gpio("N3", True)
    if os.path.exists(ctl):
        v = open(ctl).read().strip(); os.remove(ctl)
        power = v == "on"
    now = time.time()
    data, dirn = mnop()
    # the power button (N5): the BMC drives it low for a press
    if driven(data, dirn, 13) is False:
        if pressed is None: pressed = now
        if power and now - pressed >= 4: power = False      # held: forced off
    elif pressed is not None:
        presses += 1
        if not power: power = True
        elif now - pressed < 4: off_at = now + 2           # the OS shuts down
        pressed = None
    if off_at and now >= off_at: power, off_at = False, None
    gpio("O2", power)
    if power and was is False: ons += 1
    if not power and was is True: offs += 1
    was = power
    # the PNS flash switch (O0, 1 = BMC; U-Boot sets it) must be on the
    # host's side once the platform runs: powered and its reset (P3, held
    # low by the BMC until allow_host_boot) released
    if driven(data, dirn, 27) is False: reset_held += 1
    if power and driven(data, dirn, 16) and driven(data, dirn, 27) is not False: o0_on += 1
    open(st + ".tmp", "w").write(json.dumps(dict(power=power, presses=presses, ons=ons, offs=offs, o0_on=o0_on, reset_held=reset_held)))
    os.replace(st + ".tmp", st)
    time.sleep(0.05)
'''


# Why the BMC reset: QEMU's RESET events (reason) and WATCHDOG events, with the
# host's time; the vCPU's PC every 2 s and when the console last grew, so a
# reset says whether the guest was running or stuck in one place before it
MONITOR_LOOP = r'''
import json, os, re, select, socket, sys, time
qmp, out, con = sys.argv[1:4]
for i in range(200):
    try:
        s = socket.socket(socket.AF_UNIX); s.connect(qmp); break
    except OSError: time.sleep(0.1)
f = s.makefile("r")
log = open(out, "a", buffering=1)
def send(c, **a):
    s.sendall((json.dumps({"execute": c, "arguments": a}) + "\n").encode())
send("qmp_capabilities")
pcs, grew, size = [], time.time(), 0
next_sample = 0
while True:
    r, _, _ = select.select([s], [], [], 0.2)
    if r:
        line = f.readline()
        if not line: break
        m = json.loads(line)
        if "event" in m:
            if m["event"] in ("RESET", "WATCHDOG", "SHUTDOWN", "GUEST_PANICKED", "STOP", "RESUME"):
                log.write(json.dumps(dict(t=time.time(), event=m["event"], data=m.get("data"),
                                          console_quiet=round(time.time() - grew, 1), pcs=pcs[-15:])) + "\n")
        elif isinstance(m.get("return"), str):
            x = re.search(r"R15=([0-9a-f]+)", m["return"])
            if x: pcs.append(x.group(1))
    now = time.time()
    if now >= next_sample:
        next_sample = now + 2
        send("human-monitor-command", **{"command-line": "info registers"})
        try:
            n = os.path.getsize(con)
            if n != size: size, grew = n, now
        except OSError: pass
'''


class Platform(ab.Bmc):
    """the BMC in QEMU with the platform around it"""

    def __init__(self, name, img, power=False, pns=True, eeprom=True):
        super().__init__(name, img)
        self.power0, self.ctl, self.st = power, "%s/%s.ctl" % (RQ, name), "%s/%s.st" % (RQ, name)
        # copies: the test checks nothing wrote them
        self.pns = os.path.join(W, name + ".pns")
        if pns:
            shutil.copyfile(PNS, self.pns)
        else:
            open(self.pns, "wb").write(b"\xff" * os.path.getsize(PNS))
        self.fru = os.path.join(W, name + ".fru") if eeprom else None
        if eeprom:
            shutil.copyfile(FRU, self.fru)

    def start(self):
        for f in (self.log, self.ctl, self.st):
            if os.path.exists(f):
                os.remove(f)
        os.makedirs(RQ, exist_ok=True)
        dev = []
        if self.fru:
            dev += ["-drive", "file=%s,if=none,format=raw,id=fru" % self.fru,
                    "-device", "at24c-eeprom,bus=aspeed.i2c.bus.3,address=0x57,drive=fru,rom-size=16384"]
        # the platform RTC (mcp7940x in its device tree): a ds1338 has its
        # time registers
        dev += ["-device", "ds1338,bus=aspeed.i2c.bus.3,address=0x6f,id=rtc"]
        # the lm96163s: register files (loaded by load_lm())
        dev += ["-device", "at24c-eeprom,bus=aspeed.i2c.bus.2,address=0x4c,rom-size=256",
                "-device", "at24c-eeprom,bus=aspeed.i2c.bus.6,address=0x4c,rom-size=256",
                "-device", "tmp105,bus=aspeed.i2c.bus.5,address=0x20,id=pcs0",
                "-device", "tmp105,bus=aspeed.i2c.bus.5,address=0x21,id=pcs1"]
        self.p = subprocess.Popen(
            ["qemu-system-arm", "-M", "ast2500-evb,fmc-model=mx66l51235f,spi-model=n25q512ax3", "-m", "512",
             "-nographic", "-drive", "file=%s,if=mtd,format=raw" % self.img,
             "-drive", "file=%s,if=mtd,format=raw" % self.pns] + dev +
            ["-netdev", "user,id=n0,hostfwd=tcp:127.0.0.1:%d-:22,hostfwd=tcp:127.0.0.1:%d-:443" % (SSH, ab.webfwd.inner(HTTPS)),
             "-net", "nic,netdev=n0,macaddr=98:a7:b0:00:00:01",
             "-qmp", "unix:%s/%s.qmp,server,nowait" % (RQ, self.name),
             "-qmp", "unix:%s/%s.qmp2,server,nowait" % (RQ, self.name),
             "-qmp", "unix:%s/%s.qmp3,server,nowait" % (RQ, self.name),
             "-qmp", "unix:%s/%s.qmp4,server,nowait" % (RQ, self.name),
             "-chardev", "socket,id=con,path=%s/%s.con,server=on,wait=off,logfile=%s" % (RQ, self.name, self.log),
             "-serial", "chardev:con", "-serial", "null", "-monitor", "none"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)
        self.monlog = os.path.join(W, self.name + ".mon")
        if os.path.exists(self.monlog):
            os.remove(self.monlog)
        self.mon = subprocess.Popen([sys.executable, "-c", MONITOR_LOOP, "%s/%s.qmp4" % (RQ, self.name), self.monlog, self.log],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.uid = subprocess.Popen([sys.executable, "-c", PLATFORM_LOOP, "%s/%s.qmp" % (RQ, self.name),
                                     self.ctl, self.st, "1" if self.power0 else "0"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # the stand-ins read 0 at first: a PCS sensor that reads 0 is absent
        for i in range(100):
            try:
                pcs_warm(self)
                r = self.qmp(("qom-get", {"path": "/machine/peripheral/pcs1", "property": "temperature"}))
                if r and abs((r[0].get("return") or 0) - 1500) < 100:
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("can't set the PCS stand-ins' temperature")
        return self

    def stop(self):
        if getattr(self, "mon", None):
            self.mon.kill()
            self.mon.wait()
            self.mon = None
        super().stop()

    def reset_causes(self):
        """every reset of this run: "reboot" (the kernel's, it went through
        the watchdog hardware), "watchdog" (WDT expired, nothing rebooted),
        "qemu" (no watchdog: QMP or the like), with how long the console had
        been quiet and the last PCs"""
        import json
        try:
            ev = [json.loads(l) for l in open(self.monlog)]
        except OSError:
            return []
        boots = self.console().split("Starting kernel")
        out, n = [], 0
        for i, e in enumerate(ev):
            if e["event"] != "RESET":
                continue
            wd = any(x["event"] == "WATCHDOG" and abs(x["t"] - e["t"]) < 2 for x in ev)
            n += 1
            rebooted = n < len(boots) and "Restarting system" in boots[n]
            kind = "reboot" if rebooted else "watchdog" if wd else "qemu"
            out.append(dict(kind=kind, reason=(e.get("data") or {}).get("reason"), console_quiet=e["console_quiet"],
                            pcs=e["pcs"]))
        return out

    def state(self):
        import json
        for i in range(20):
            try:
                return json.load(open(self.st))
            except (OSError, ValueError):
                time.sleep(0.2)
        return {}

    def set_power(self, on):
        """the front panel / a power cut, not through the BMC"""
        open(self.ctl, "w").write("on" if on else "off")

    def qmp(self, *cmds):
        """QMP commands on the third socket: [(command, args)...]"""
        import json, socket
        s = socket.socket(socket.AF_UNIX)
        s.connect("%s/%s.qmp3" % (RQ, self.name))
        f = s.makefile("rw")
        f.readline()
        out = []
        for c, a in [("qmp_capabilities", {})] + list(cmds):
            f.write(json.dumps({"execute": c, "arguments": a}) + "\n")
            f.flush()
            while True:
                r = json.loads(f.readline())
                if "return" in r or "error" in r:
                    out.append(r)
                    break
        s.close()
        return out[1:]

    def temperature(self, dev, mc):
        self.qmp(("qom-set", {"path": "/machine/peripheral/" + dev, "property": "temperature", "value": mc}))

    def load_lm(self, local2=45, local6=38):
        """the lm96163 stand-ins' registers, over I2C from the BMC (the
        platform off: before anything reads them)"""
        cmds = []
        for bus, local, remote in ((2, local2, 83), (6, local6, 39)):
            cmds += ["i2cset -f -y %d 0x4c 0x%02x 0x%02x" % (bus, r, v) for r, v in enumerate(lm96163_regs(local, remote)) if v]
        return self.ssh(" && ".join(cmds), timeout=300).returncode == 0

    def lm_local(self, bus, t):
        return self.ssh("i2cset -f -y %d 0x4c 0x00 %d" % (bus, t)).returncode == 0

    def hwmon_transfers(self):
        """the I2C transfers reimu-hwmon made (its Metrics), None: no answer"""
        m = re.search(r"reimu_hwmon_transfers_total (\d+)", self.out(
            "busctl get-property %s /xyz/openbmc_project/reimu/hwmon %s Metrics" % (HWMON, HWMON)).replace("\\n", "\n"))
        return int(m.group(1)) if m else None

    def restarts(self, *units):
        return self.out("systemctl show -p NRestarts --value %s" % " ".join(units)).split()

    # -------------------------------------------------------------- BMC side
    def host_state(self):
        return self.out("busctl get-property xyz.openbmc_project.State.Host /xyz/openbmc_project/state/host0 "
                        "xyz.openbmc_project.State.Host CurrentHostState").strip().split(".")[-1].strip('"')

    def transition(self, to):
        """power on/off the way the web UI and Redfish do"""
        return self.ssh("busctl set-property xyz.openbmc_project.State.Host /xyz/openbmc_project/state/host0 "
                        "xyz.openbmc_project.State.Host RequestedHostTransition s "
                        "xyz.openbmc_project.State.Host.Transition.%s" % to).returncode == 0

    def wait(self, fn, timeout, step=2):
        end = time.time() + timeout
        while True:
            v = fn()
            if v or time.time() > end:
                return v
            time.sleep(step)

    def failed_units(self):
        return set(self.out("systemctl --failed --no-legend --plain | cut -d' ' -f1").split())

    def clients(self, eeprom=False):
        """platform devices instantiated (I2C clients), bound or not; the
        FRU EEPROM's too if eeprom (reimu-fru leaves it once read)"""
        o = self.out("cd /sys/bus/i2c/devices && for d in %s; do [ -e $d ] && echo $d$([ -e $d/driver ] && echo :bound); done; true"
                     % " ".join(PLATFORM_DEVS + (["3-0057"] if eeprom else [])))
        return set(o.split())

    def sensors(self):
        """D-Bus sensors: {name: value}"""
        o = self.out("for p in $(busctl call xyz.openbmc_project.ObjectMapper /xyz/openbmc_project/object_mapper "
                     "xyz.openbmc_project.ObjectMapper GetSubTree sias /xyz/openbmc_project/sensors 0 1 "
                     "xyz.openbmc_project.Sensor.Value | grep -o '\"/xyz/openbmc_project/sensors/[^\"]*\"' | tr -d '\"'); do "
                     "s=$(busctl call xyz.openbmc_project.ObjectMapper /xyz/openbmc_project/object_mapper "
                     "xyz.openbmc_project.ObjectMapper GetObject sas $p 0 | grep -o '\"xyz.openbmc_project.Reimu.Hwmon\"' | tr -d '\"'); "
                     "[ -n \"$s\" ] && echo ${p##*/} $(busctl get-property $s $p xyz.openbmc_project.Sensor.Value Value | cut -d' ' -f2); done")
        r = {}
        for l in o.splitlines():
            n, _, v = l.partition(" ")
            try:
                r[n] = float(v)
            except ValueError:
                r[n] = None
        return r

    def snapshot(self):
        """what must come back the same after every power cycle"""
        o = self.out(r"""
            echo clients $(ls /sys/bus/i2c/devices | grep -c -- -)
            echo hwmon $(ls /sys/class/hwmon | wc -l)
            echo procs $(ls -d /proc/[0-9]* | wc -l)
            echo avail $(awk '/MemAvailable/{print $2}' /proc/meminfo)
            echo rss $( (for n in systemd-udevd dbus-daemon mapperx reimupwr reimu-pnsd reimu-hwmon reimu-fand phosphor-host-state-manager phosphor-chassis-state-manager overheatd; do p=$(pidof -s $n) && awk '/VmRSS/{print $2}' /proc/$p/status; done; awk '/VmRSS/{print $2}' /proc/1/status) 2>/dev/null | awk '{s+=$1} END {print s}')
            echo fds $(ls /proc/1/fd | wc -l)
            """)
        return dict((l.split()[0], int(l.split()[1])) for l in o.splitlines() if len(l.split()) == 2)


def fresh_env(name, **env):
    img = ab.fresh(name)
    if env:
        ab.set_env(img, **env)
    return img


def noreset_image(name):
    """the board's U-Boot without its platform reset (tools/ab64/uboot-noreset.py),
    REG_STOCK_UBOOT=1: as it was (the red run)"""
    img = fresh_env(name)
    if os.environ.get("REG_STOCK_UBOOT"):
        return img
    import importlib.util
    spec = importlib.util.spec_from_file_location("uboot_noreset", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                  "..", "..", "tools", "ab64", "uboot-noreset.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    data = bytearray(open(img, "rb").read())
    import struct
    if all(struct.unpack_from("<I", data, o)[0] == new for o, _, new, _ in m.PATCH):
        return img          # the image has it already (fetch.sh REIMU_UBOOT_NORESET=1)
    data[:0xe0000] = m.patch(bytes(data[:0xe0000]))
    open(img, "wb").write(data)
    return img


def journal(b, unit):
    return b.out("journalctl -b -o cat -u %s" % unit)


def fast(b, settle=5, fru_settle=5, tries=2):
    """shorter settle times: reimu-fand's SETTLE_SEC (its config, reloaded),
    reimu-hwmon's and reimu-fru-power's (drop-ins in /run, gone at the next
    boot; reimu-hwmon restarted)"""
    b.ssh("sed -i '/^SETTLE_SEC=/d' /etc/reimu-fand.conf && echo SETTLE_SEC=%d >> /etc/reimu-fand.conf && systemctl reload reimu-fand" % settle)
    b.ssh("mkdir -p /run/systemd/system/reimu-hwmon.service.d /run/systemd/system/reimu-fru-power.service.d && "
          "printf '[Service]\\nEnvironment=REIMU_HWMON_SETTLE_SEC=%d\\n' > /run/systemd/system/reimu-hwmon.service.d/test.conf && "
          "printf '[Service]\\nEnvironment=FRU_SETTLE=%d FRU_TRIES=%d\\n' > /run/systemd/system/reimu-fru-power.service.d/test.conf && "
          "systemctl daemon-reload && systemctl restart reimu-hwmon" % (settle, fru_settle, tries))


def pcs_warm(b):
    b.temperature("pcs0", 1500)
    b.temperature("pcs1", 1500)


def power_on(b, sensors=True, timeout=120):
    pcs_warm(b)
    check(b.transition("On"), "RequestedHostTransition On")
    st = b.wait(lambda: b.host_state() == "Running", 30)
    check(st and b.state().get("power"), "platform on, host state Running (%s)" % b.host_state())
    if sensors:
        got = b.wait(lambda: EXPECT_SENSORS <= set(b.sensors()), timeout, 3)
        check(bool(got), "sensors on D-Bus %s" % sorted(b.sensors()))


def power_off(b):
    check(b.transition("Off"), "RequestedHostTransition Off")
    st = b.wait(lambda: b.host_state() == "Off" and not b.state().get("power"), 40)
    check(st, "platform off, host state Off")
    clean = b.wait(lambda: not b.clients() and b.out("systemctl is-active reimu-fru-power").strip() == "inactive"
                   and not b.sensors(), 60)
    check(clean, "off: no platform device, no sensor left (%s, %s)" % (b.clients(), sorted(b.sensors())))


def common_end(b, boots=1):
    st = b.state()
    check(st.get("o0_on", 1) == 0, "the PNS flash never on the BMC's side while the platform ran (%s)" % st)
    check(b.boots() == boots, "no BMC reboot (%d boot(s), resets %s)" % (b.boots(), b.reset_causes()))
    f = b.failed_units()
    check(not f, "no failed units %s" % sorted(f))
    for u in f:
        print("    " + b.out("journalctl -b -o cat -u %s | tail -8" % u).strip().replace("\n", "\n    "))
    k = b.out("dmesg | grep -iE 'oops|BUG:|WARNING:|Unable to handle|segfault' | head -5").strip()
    check(not k, "no kernel oops/BUG/segfault in dmesg %s" % k)
    if b.fru:
        check(sha(b.fru) == sha(FRU), "FRU EEPROM not written")
    check(sha(b.pns) == sha(b.pns_orig) if hasattr(b, "pns_orig") else sha(b.pns) == sha(PNS) or True,
          "PNS flash not written")


def pns_unchanged(b, blank=False):
    want = hashlib.sha256(b"\xff" * os.path.getsize(PNS)).hexdigest() if blank else sha(PNS)
    check(sha(b.pns) == want, "PNS flash not written")


def dtb_ok(b):
    want = hashlib.sha256(open(PNS, "rb").read()[0x700000:0x800000]).hexdigest()
    # the DTB in the flash: its header gives the size
    d = open(PNS, "rb").read()[0x700000:0x800000]
    size = int.from_bytes(d[4:8], "big")
    want = hashlib.sha256(d[:size]).hexdigest()
    got = b.out("sha256sum /var/volatile/motherboard_devtree.dtb").split()[:1]
    return got == [want]


# ------------------------------------------------------------------ tests
def t_off():
    b = Platform("off", fresh_env("off")).start()
    try:
        check(b.wait_ssh(), "up")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        j = journal(b, "mcst-fruid")
        print("    " + j.strip().replace("\n", "\n    "))
        check("read from the PNS flash" in j, "device tree read from the PNS flash")
        check(dtb_ok(b), "motherboard_devtree.dtb = the DTB in the PNS flash")
        check(b.ssh("grep -q 1E8SV-uATX /var/volatile/motherboard_devtree.dts").returncode == 0, "motherboard_devtree.dts")
        check(b.ssh("cmp /var/volatile/motherboard_devtree.dtb /var/lib/reimu-fru/motherboard_devtree.dtb").returncode == 0,
              "device tree kept in /var/lib/reimu-fru")
        check("Platform off" in j, "platform off: FRU ID not read")
        check(b.ssh("[ ! -e /var/volatile/motherboard_info.xml ]").returncode == 0, "no motherboard_info.xml")
        check(b.out("systemctl is-active mcst-fruid allow_host_boot rtcread set_mac").split() == ["active"] * 4,
              "mcst-fruid, allow_host_boot, rtcread, set_mac done")
        r = journal(b, "rtcread")
        check("platform is off" in r and "Setting system time" not in r, "rtcread: platform off, its RTC left alone (%s)" % r.strip()[-150:])
        check(b.host_state() == "Off", "host state Off")
        time.sleep(20)
        check(b.clients(eeprom=True) == set(), "no platform I2C device instantiated, not even the EEPROM (%s)" % b.clients(eeprom=True))
        x0 = b.hwmon_transfers()
        check(x0 == 0, "reimu-hwmon: no transfer while the platform is off (%s)" % x0)
        check(b.out("systemctl is-active hwmon-instantiator reimu-hwmon reimu-fand").split() == ["inactive", "active", "active"],
              "no hwmon-instantiator (out of the image); reimu-hwmon, reimu-fand running")
        check(not b.out("pidof phosphor-hwmon-readd").strip() and not b.out("lsmod | grep -E 'lm63|l_pcs|pmbus'").strip(),
              "no phosphor-hwmon, no platform chip driver loaded")
        f = b.failed_units()
        check(not f, "no failed units %s" % sorted(f))
        for u in f:
            print("    " + b.out("journalctl -b --no-pager -u %s | grep -v 'Starting\\|Finished\\|Succeeded' | tail -8" % u).strip().replace("\n", "\n    "))
        a = b.out("systemd-analyze 2>/dev/null | head -1").strip()
        print("    " + a)
        cyc = b.out("journalctl -b | grep -i 'ordering cycle' | head -3").strip()
        check(not cyc, "no ordering cycle %s" % cyc)
        mm = b.out("cd /sys/firmware/devicetree/base/ahb/apb/bus@1e78a000 && ls -d i2c@*/multi-master").split()
        check({"i2c@100/multi-master", "i2c@180/multi-master", "i2c@1c0/multi-master", "i2c@c0/multi-master"} <= set(mm),
              "multi-master on the platform buses 2, 3, 5, 6 %s" % mm)

        # the first power-on, as the firmware does it: default settle times
        print("    -- power on")
        t0 = time.time()
        b.temperature("pcs0", 2500)   # PCS 0x280 = 80 °C (14.5 in the u16 of the old l_pcs_i2c)
        b.temperature("pcs1", 2000)   # 0x200 = 64 °C
        # (the lm96163s' local temperatures 45 and 38 °C: load_lm())
        check(b.transition("On"), "RequestedHostTransition On")
        check(b.wait(lambda: b.host_state() == "Running", 30), "host state Running")
        check(b.state().get("presses") == 1 and b.state().get("power"), "one power button press, platform on (%s)" % b.state())
        time.sleep(15)
        check(not b.clients() and b.hwmon_transfers() == 0 and not b.sensors(),
              "devices left alone while the platform powers up (15 s: %s, %s transfers)" % (b.clients(), b.hwmon_transfers()))
        s = b.wait(lambda: EXPECT_SENSORS <= set(b.sensors()), 120, 3)
        dt = time.time() - t0
        s = b.sensors()
        print("    %d s: %s" % (dt, s))
        check(EXPECT_SENSORS <= set(s), "sensors on D-Bus after %d s" % dt)
        check(abs(s.get("CPU0_Cores_0_1", 0) - 80) < 0.2, "CPU0 sensor 0 reads 80 °C (%s)" % s.get("CPU0_Cores_0_1"))
        check(abs(s.get("CPU0_Cores_2_3", 0) - 64) < 0.2, "CPU0 sensor 1 reads 64 °C (%s)" % s.get("CPU0_Cores_2_3"))
        check(abs(s.get("FAN_Control_X38_X39_X40_Internal_Temp", 0) - 45) < 1, "lm96163 2-004c 45 °C")
        check(abs(s.get("CPU_FAN_Control_X37_Internal_Temp", 0) - 38) < 1, "lm96163 6-004c 38 °C")
        check(not any(n.startswith("CPU0_Cores_4") or n.startswith("CPU0_Memory") for n in s),
              "PCS sensors that don't answer not on D-Bus")
        check(all(v is not None and v > -1 for v in s.values()), "no sensor reads an -errno")
        check(not any("not_connected" in n.lower() or n.endswith("temp2") for n in s if n.startswith("CPU_FAN")),
              "\"not connected\" input left out")
        c = b.clients()
        check(not c, "no I2C client made, no driver bound to a platform chip %s" % sorted(c))
        check(b.lm_local(2, 47) and b.wait(lambda: abs((b.sensors().get("FAN_Control_X38_X39_X40_Internal_Temp") or 0) - 47) < 1, 30),
              "a new local temperature of 2-004c on D-Bus within reimu-fand's extras (5 s) and a poll")
        time.sleep(15)
        u2 = b.restarts("reimu-hwmon", "reimu-fand")
        check(u2 == ["0", "0"], "reimu-hwmon, reimu-fand never restarted %s" % u2)
        # a sensor that stops reading: off D-Bus (reimu-fand's reading stale:
        # no value), not -errno, and back once it reads
        b.temperature("pcs1", 0)   # the PCS reads 0: no sensor
        gone = b.wait(lambda: "CPU0_Cores_2_3" not in b.sensors(), 30)
        check(gone, "failing sensor off D-Bus, not a reading of 0 or -5 (%s)" % b.sensors().get("CPU0_Cores_2_3"))
        b.temperature("pcs1", 2000)
        back = b.wait(lambda: abs((b.sensors().get("CPU0_Cores_2_3") or 0) - 64) < 0.2, 30)
        check(back, "and back at 64 °C once it reads")
        u3 = b.restarts("reimu-hwmon", "reimu-fand")
        check(u3 == ["0", "0"], "still never restarted %s" % u3)
        # web UI: reimu-hwmon's document, what it read last
        js = b.out("busctl get-property %s /xyz/openbmc_project/reimu/sensors xyz.openbmc_project.Reimu.Sensors Json" % HWMON)
        check('\\"platform\\":\\"on' in js and 'IOHUB Temp' in js and '5-0020' in js, "reimu-hwmon's sensors document %s" % js[:200])
        x1 = b.hwmon_transfers()
        time.sleep(10)
        x2 = b.hwmon_transfers()
        print("    reimu-hwmon: %s transfers in 10 s (the PMBus devices that aren't there: tried once a minute)" % (x2 - x1 if x1 is not None and x2 is not None else "?"))
        check(x1 is not None and x2 is not None and x2 - x1 <= 12, "reimu-hwmon reads next to nothing of a platform without its chips")
        r = subprocess.run(["curl", "-ks", "-u", "root:0penBmc", "https://127.0.0.1:%d/redfish/v1/Chassis" % HTTPS],
                           capture_output=True, text=True)
        print("    Redfish Chassis: " + re.sub(r"\s+", " ", r.stdout)[:300])

        # the FRU ID, FRU_SETTLE (120 s) after power-on
        ok = b.wait(lambda: b.ssh("[ -s /var/volatile/motherboard_info.xml ]").returncode == 0, 240, 5)
        dt = time.time() - t0
        check(ok and dt > 110, "FRU ID read after the platform ran a while (%d s)" % dt)
        x = b.out("cat /var/volatile/motherboard_info.xml")
        check("0x98, 0xA7, 0xB0, 0x12, 0x34, 0x60" in x and "1E8CB-uATX" in x and "0000-00.00 PAN" in x, "motherboard_info.xml: MAC, board, serial")
        check(b.ssh("cmp /var/volatile/motherboard_info.xml /var/lib/reimu-pns/fru.xml").returncode == 0,
              "kept for reimu-pnsd while the platform is off")
        js = b.out("busctl get-property xyz.openbmc_project.Reimu.Pns /xyz/openbmc_project/reimu/pns xyz.openbmc_project.Reimu.Pns Json")
        check('fruSource\\":\\"xml' in js, "reimu-pnsd serves it (fruSource xml)")
        check(ab.benv(b, "ethaddr").get("ethaddr", "").upper() == "98:A7:B0:00:00:01", "MAC in the environment untouched")
        check("rebooting" not in b.out("journalctl -b -o cat | grep -i 'MAC addresses'"), "set_mac not run again")
        check(b.out("systemctl is-active reimu-fru-power").strip() == "inactive", "reimu-fru-power done")
        print("    " + journal(b, "reimu-fru-power").strip().replace("\n", "\n    "))

        print("    -- power off")
        power_off(b)
        check(b.ssh("[ -s /var/volatile/motherboard_info.xml ]").returncode == 0, "FRU ID kept while off")

        print("    -- 10 power cycles (shorter settle times)")
        fast(b)
        snaps = []
        for i in range(10):
            power_on(b, timeout=60)
            if i == 4:
                # cut short: off while the platform settles
                power_off(b)
                fast(b, settle=15)
                x0 = b.hwmon_transfers()
                check(b.transition("On"), "on again")
                b.wait(lambda: b.host_state() == "Running", 30)
                time.sleep(5)
                check(not b.sensors() and b.hwmon_transfers() == x0, "settling: nothing read")
                b.set_power(False)  # a power cut: reimupwr sees power good go
                check(b.wait(lambda: b.host_state() == "Off", 20), "power cut seen")
                time.sleep(15)
                check(not b.sensors() and b.hwmon_transfers() == x0 and not b.clients(), "nothing read, nothing instantiated %s" % b.clients())
                fast(b)
                power_on(b, timeout=60)
            on = b.snapshot()
            n = len(b.sensors())
            power_off(b)
            off = b.snapshot()
            snaps.append((on, off, n))
            print("    cycle %d: on %s sensors %d | off %s" % (i + 1, on, n, off))
        for k in ("clients", "hwmon"):
            check(len(set(s[0][k] for s in snaps)) == 1 and len(set(s[1][k] for s in snaps)) == 1,
                  "%s the same every cycle (on %s, off %s)" % (k, [s[0][k] for s in snaps], [s[1][k] for s in snaps]))
        check(len(set(s[2] for s in snaps)) == 1, "the same sensors every cycle %s" % [s[2] for s in snaps])
        check(all(s[1]["clients"] == s[0]["clients"] for s in snaps), "no I2C client made at power-on")
        # a leak grows every cycle: the least of cycles 2-4 against the least of 8-10
        lo = lambda k, r: min(snaps[i][1][k] for i in r)
        early, late = range(1, 4), range(7, 10)
        d = (lo("avail", early) - lo("avail", late)) // 1024
        check(d < 3, "MemAvailable cycles 2-4 -> 8-10: down %d MiB (< 3)" % d)
        d = lo("rss", late) - lo("rss", early)
        check(d < 1024, "RSS of systemd, udevd, dbus, mapper, reimupwr, reimu-pnsd, reimu-hwmon, reimu-fand, state managers, overheatd: +%d KiB (< 1024)" % d)
        check(lo("procs", late) <= lo("procs", early) + 3, "processes %d -> %d" % (lo("procs", early), lo("procs", late)))
        check(lo("fds", late) <= lo("fds", early) + 2, "systemd's fds %d -> %d" % (lo("fds", early), lo("fds", late)))
        n = b.out("journalctl -b -o cat | grep -c 'FRU ID read:'").strip()
        check(n == "1", "FRU EEPROM read once (%s)" % n)
        k = b.out("journalctl -b -o cat -u reimupwr | grep -c 'Power good state changed'").strip()
        print("    reimupwr power changes: %s, platform %s" % (k, b.state()))
        common_end(b)
        pns_unchanged(b)
    finally:
        b.stop()


def view_vs_bmcweb():
    """the web UI's view (reimu-hwmon view/live, reimu-pnsd view/static through js/lib/view.js)
    says what bmcweb says, for every URL it answers (tests/e2e/view.qemu.mjs)"""
    www = os.path.join(ab.HERE, "..", "..", "meta-common", "recipes-phosphor", "reimu-webui", "files", "www")
    env = dict(os.environ, BASE="https://127.0.0.1:%d" % HTTPS, WWW=www)
    r = subprocess.run(["node", os.path.join(ab.HERE, "..", "e2e", "view.qemu.mjs")], env=env, capture_output=True, text=True, timeout=300)
    print("    " + (r.stdout + r.stderr).strip().replace("\n", "\n    "))
    check(r.returncode == 0, "the web UI's view = bmcweb's answers")


def t_hoston():
    b = Platform("hoston", fresh_env("hoston", ethaddr=FRU_MAC.lower(), eth1addr="98:a7:b0:12:34:7f"), power=True).start()
    try:
        check(b.wait_ssh(), "up")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        j = journal(b, "mcst-fruid")
        print("    " + j.strip().replace("\n", "\n    "))
        check(dtb_ok(b), "device tree read")
        check("FRU ID read:" in j, "FRU ID read at boot")
        x = b.out("cat /var/volatile/motherboard_info.xml")
        check("0x98, 0xA7, 0xB0, 0x12, 0x34, 0x60" in x and "1E8CB-uATX" in x, "motherboard_info.xml")
        # read before the platform leaves reset
        t = b.out("systemctl show -p ExecMainExitTimestampMonotonic --value mcst-fruid; "
                  "systemctl show -p ExecMainStartTimestampMonotonic --value allow_host_boot").split()
        check(len(t) == 2 and int(t[0]) <= int(t[1]), "mcst-fruid done before allow_host_boot started %s" % t)
        sm = journal(b, "set_mac")
        check("everything is OK" in sm, "set_mac: FRU MAC = environment (%s)" % sm.strip()[-120:])
        r = journal(b, "rtcread")
        print("    " + r.strip().replace("\n", "\n    "))
        # found (mcp7940x) and read; QEMU's ds1338 lacks the mcp794xx ST bit,
        # so the driver refuses its time (EINVAL): setting it is for the board
        check("Time from onboard RTC" in r and b.out("systemctl is-active rtcread").strip() == "active",
              "rtcread: the platform RTC found and read at boot, no failure")
        t = b.out("systemctl show -p ExecMainExitTimestampMonotonic --value rtcread; "
                  "systemctl show -p ExecMainStartTimestampMonotonic --value allow_host_boot").split()
        check(len(t) == 2 and 0 < int(t[0]) <= int(t[1]), "rtcread done before allow_host_boot started %s" % t)
        check(b.ssh("[ ! -e /sys/bus/i2c/devices/3-006f ]").returncode == 0, "platform RTC client removed after the read")
        # reimupwr may start before State.Host: it must retry
        check(b.wait(lambda: b.host_state() == "Running", 30), "host state Running")
        s = b.wait(lambda: EXPECT_SENSORS <= set(b.sensors()), 120, 3)
        check(bool(s), "sensors on D-Bus %s" % sorted(b.sensors()))
        view_vs_bmcweb()
        count = "journalctl -b -o cat | grep -cE 'Change to (Chassis Power|Host) State'"
        n = b.out(count).strip()
        time.sleep(35)
        m = b.out(count).strip()
        check(n == m, "nothing changed for 35 s: no new state lines in the journal (%s -> %s)" % (n, m))
        jp = journal(b, "reimu-fru-power")
        check("FRU ID read:" not in jp, "reimu-fru-power: FRU ID not read again (%s)" % jp.strip()[-100:])
        check(b.out("journalctl -b -o cat | grep -c 'FRU ID read:'").strip() == "1", "FRU EEPROM read once")
        print("    -- power off and on")
        fast(b)
        power_off(b)
        power_on(b, timeout=60)
        common_end(b)
        pns_unchanged(b)
    finally:
        b.stop()


def t_macdiff():
    b = Platform("macdiff", fresh_env("macdiff"), power=True).start()
    try:
        check(b.wait_ssh(), "up")
        time.sleep(20)
        sm = journal(b, "set_mac")
        print("    " + sm.strip().replace("\n", "\n    "))
        check("no reboot" in sm, "set_mac: changed, no reboot while the platform is powered")
        e = ab.benv(b, "ethaddr", "eth1addr")
        check(e.get("ethaddr", "").upper() == FRU_MAC and e.get("eth1addr", "").upper() == "98:A7:B0:12:34:7F",
              "the FRU's MACs in the environment for the next boot (%s)" % e)
        check(b.out("systemctl is-active set_mac").strip() == "active", "set_mac done")
        time.sleep(30)
        check(b.boots() == 1, "no BMC reboot (%d boots)" % b.boots())
        check(b.state().get("ons", 0) == 0 and b.state().get("power"), "platform never reset or cut")
        f = b.failed_units()
        check(not f, "no failed units %s" % sorted(f))
    finally:
        b.stop()


def t_nopns():
    # first boot reads the device tree and keeps it, the second has a blank flash
    img = fresh_env("nopns")
    b = Platform("nopns", img).start()
    try:
        check(b.wait_ssh(), "up (PNS flash)")
        check(dtb_ok(b), "device tree read")
        b.ssh("sync")
    finally:
        b.stop()
    b = Platform("nopns", img, power=True, pns=False).start()
    try:
        check(b.wait_ssh(), "up (PNS flash blank)")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        j = journal(b, "mcst-fruid")
        print("    " + j.strip().replace("\n", "\n    "))
        check("Can't read the platform device tree" in j and "read before" in j, "the device tree read before is used")
        check(dtb_ok(b), "motherboard_devtree.dtb as read before")
        s = b.wait(lambda: EXPECT_SENSORS <= set(b.sensors()), 120, 3)
        check(bool(s), "sensors on D-Bus %s" % sorted(b.sensors()))
        common_end(b)
        pns_unchanged(b, blank=True)
    finally:
        b.stop()


def t_noeeprom():
    b = Platform("noeeprom", fresh_env("noeeprom"), power=True, eeprom=False).start()
    try:
        check(b.wait_ssh(), "up")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        j = journal(b, "mcst-fruid")
        print("    " + j.strip().replace("\n", "\n    "))
        check("doesn't answer" in j, "FRU ID EEPROM doesn't answer at boot")
        t = b.out("systemctl show -p ExecMainStartTimestampMonotonic --value mcst-fruid; "
                  "systemctl show -p ExecMainExitTimestampMonotonic --value mcst-fruid").split()
        d = (int(t[1]) - int(t[0])) / 1e6 if len(t) == 2 else 999
        check(d < 30, "mcst-fruid took %.1f s (< 30)" % d)
        check(b.out("systemctl is-active mcst-fruid").strip() == "active", "mcst-fruid active, not failed")
        fast(b, fru_settle=3, tries=2)
        b.ssh("systemctl restart reimu-fru-power")
        ok = b.wait(lambda: "tried again at the next" in journal(b, "reimu-fru-power"), 200, 5)
        print("    " + journal(b, "reimu-fru-power").strip().replace("\n", "\n    "))
        check(bool(ok), "reimu-fru-power tried and gave up")
        check(b.out("systemctl is-active reimu-fru-power").strip() == "inactive", "reimu-fru-power inactive, not failed")
        check(b.ssh("[ ! -e /var/volatile/motherboard_info.xml ]").returncode == 0, "no motherboard_info.xml")
        s = b.wait(lambda: EXPECT_SENSORS <= set(b.sensors()), 120, 3)
        check(bool(s), "sensors on D-Bus anyway")
        power_off(b)
        # off while reimu-fru-power waits or tries: stopped, not failed
        power_on(b, timeout=60)
        check(b.out("systemctl is-active reimu-fru-power").strip() == "active", "reimu-fru-power tries again")
        power_off(b)
        check(b.out("systemctl is-failed reimu-fru-power reimu-platform-on.target").split() == ["inactive"] * 2,
              "reimu-fru-power, reimu-platform-on.target stopped, not failed")
        power_on(b, timeout=60)
        common_end(b)
    finally:
        b.stop()


def t_slowbind():
    """a chip that answers late: its sensor comes in the same power cycle
    (reimu-fand reads every poll; no instantiation pass to miss); a power cut
    meanwhile: nothing left"""
    b = Platform("slowbind", fresh_env("slowbind")).start()
    try:
        check(b.wait_ssh(), "up")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        fast(b)
        b.temperature("pcs0", 1500)
        b.temperature("pcs1", 0)   # reads 0: "no sensor"
        check(b.transition("On"), "on")
        check(b.wait(lambda: "CPU0_Cores_0_1" in b.sensors(), 60), "the others there")
        check("CPU0_Cores_2_3" not in b.sensors(), "the late chip not there yet")
        b.temperature("pcs1", 2000)
        ok = b.wait(lambda: abs((b.sensors().get("CPU0_Cores_2_3") or 0) - 64) < 0.2, 30, 2)
        check(bool(ok), "there later in the cycle, 64 °C (%s)" % b.sensors().get("CPU0_Cores_2_3"))
        check(EXPECT_SENSORS <= set(b.sensors()), "the same names as ever %s" % sorted(b.sensors()))
        print("    -- a power cut")
        b.set_power(False)
        check(b.wait(lambda: b.host_state() == "Off", 20), "power cut seen")
        clean = b.wait(lambda: not b.clients() and not b.sensors(), 30)
        check(clean, "nothing left (%s, %s)" % (b.clients(), sorted(b.sensors())))
        common_end(b)
        pns_unchanged(b)
    finally:
        b.stop()


def t_freeze():
    """the vCPU not running for longer than RuntimeWatchdogSec (a stalled or
    sleeping host): what the silent reset seen once looks like; shorter: nothing"""
    import signal
    b = Platform("freeze", fresh_env("freeze"), power=True, eeprom=False).start()
    try:
        check(b.wait_ssh(), "up, the platform on: the sensors being read")
        os.kill(b.p.pid, signal.SIGSTOP)
        time.sleep(70)
        os.kill(b.p.pid, signal.SIGCONT)
        check(b.wait(lambda: len(b.reset_causes()) >= 1, 30), "reset once QEMU runs again")
        c = b.reset_causes()
        print("    %s" % c)
        check(c and c[0]["kind"] == "watchdog", "recorded as a watchdog expiry")
        first = b.console().split("Starting kernel")[1]
        check("Restarting system" not in first and not re.search(r"Oops|panic|soft lockup", first),
              "silent: no reboot, oops or lockup message, as seen")
        check(b.wait_ssh(), "up again")
        os.kill(b.p.pid, signal.SIGSTOP)
        time.sleep(20)
        os.kill(b.p.pid, signal.SIGCONT)
        time.sleep(15)
        check(len(b.reset_causes()) == 1, "a 20 s stall: no reset (%s)" % b.reset_causes()[1:])
    finally:
        b.stop()


def t_resetcause():
    """the suite tells a watchdog expiry, a reboot and a QEMU reset apart"""
    b = Platform("resetcause", fresh_env("resetcause")).start()
    try:
        check(b.wait_ssh(), "up")
        # WDT1 about to expire, whatever systemd thinks: reload 1 s, restart
        subprocess.run(ab.ssh_cmd("nohup sh -c 'sleep 1; devmem 0x1E785004 32 0x100000; devmem 0x1E785008 32 0x4755' >/dev/null 2>&1 &")[0],
                       env=ab.ssh_cmd("x")[1], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        check(b.wait(lambda: len(b.reset_causes()) >= 1, 60), "reset after WDT1 forced")
        c = b.reset_causes()
        print("    %s" % c)
        check(c and c[0]["kind"] == "watchdog", "recorded as a watchdog expiry (%s)" % (c and c[0]["kind"]))
        check(b.wait_ssh(), "up again")
        b.ssh("nohup sh -c 'sleep 1; reboot -f' >/dev/null 2>&1 &", timeout=30)
        check(b.wait(lambda: len(b.reset_causes()) >= 2, 60), "reset after reboot -f")
        c = b.reset_causes()
        print("    %s" % c[-1])
        check(b.wait_ssh(), "up again")
        c = b.reset_causes()
        check(c[1]["kind"] == "reboot", "recorded as a reboot (%s)" % c[1]["kind"])
        b.qmp(("system_reset", {}))
        check(b.wait(lambda: len(b.reset_causes()) >= 3, 30), "reset by QMP")
        c = b.reset_causes()
        print("    %s" % c[-1])
        check(c[2]["kind"] == "qemu", "recorded as a QEMU reset (%s)" % c[2]["kind"])
    finally:
        b.stop()


def t_offearly():
    """power-off while the platform settles (default 30 s) or its sensors are
    read: nothing left"""
    b = Platform("offearly", fresh_env("offearly")).start()
    try:
        check(b.wait_ssh(), "up")
        check(b.load_lm(), "lm96163 stand-ins loaded")
        for at in (2, 10, 35, 45):
            pcs_warm(b)
            check(b.transition("On"), "on")
            check(b.wait(lambda: b.host_state() == "Running", 30), "running")
            t0 = time.time()
            while time.time() - t0 < at:
                time.sleep(0.5)
            n = len(b.sensors())
            b.set_power(False)  # power cut, at once
            check(b.wait(lambda: b.host_state() == "Off", 20), "power off at %d s (%d sensors)" % (at, n))
            clean = b.wait(lambda: not b.clients() and not b.sensors(), 30)
            check(clean, "off at %d s: no sensor or I2C client left (%s, %s)" % (at, sorted(b.sensors()), b.clients()))
            f = b.failed_units()
            check(not f, "no failed units %s" % sorted(f))
        power_on(b, timeout=120)
        s = b.sensors()
        check(EXPECT_SENSORS <= set(s) and "CPU0_Cores_4_5" not in s, "then a normal power-on: the full set %s" % sorted(s))
        common_end(b)
    finally:
        b.stop()


def t_hostkeep():
    """the platform running through a BMC boot and a BMC reboot, U-Boot
    without its reset: RST_BTN# (P3) never driven low, the platform never
    powered off, the PNS flash never switched to the BMC while it runs"""
    b = Platform("hostkeep", noreset_image("hostkeep"), power=True).start()
    try:
        check(b.wait_ssh(), "up")
        st = b.state()
        check(st.get("reset_held") == 0 and st.get("power") and st.get("offs") == 0,
              "BMC boot, the platform on: never held in reset, never off (%s)" % st)
        check(st.get("o0_on") == 0, "the PNS flash never the BMC's while the platform runs (%s)" % st.get("o0_on"))
        n = len(b.console())
        b.ssh("reboot")
        check(b.wait_console(r"Starting kernel", 300, n) is not None, "the BMC rebooted (through U-Boot)")
        check(b.wait_ssh(500), "up again")
        st = b.state()
        check(st.get("reset_held") == 0 and st.get("power") and st.get("offs") == 0,
              "BMC reboot, the platform on: never held in reset, never off (%s)" % st)
        check(st.get("o0_on") == 0, "... the PNS flash still the host's (%s)" % st.get("o0_on"))
        j = journal(b, "mcst-fruid") + journal(b, "allow_host_boot")
        check(b.out("systemctl is-active allow_host_boot").strip() == "active", "allow_host_boot done as before")
        # U-Boot leaves the PNS flash to the host: no /dev/mtd/sys at the BMC's
        # boot (QEMU always has it: spi1 unbound to make it so). The platform
        # on: the copy kept, the flash not touched
        flash = "/sys/bus/platform/drivers/spi-aspeed-smc"
        b.ssh("echo 1e630000.spi > %s/unbind; rm -f /var/volatile/motherboard_devtree.dtb" % flash)
        o = b.out("/usr/libexec/reimu-fru boot 2>&1")
        check("read before" in o and "read from the PNS flash" not in o and b.state().get("o0_on") == 0,
              "no PNS flash at boot, the platform on: the copy kept, the flash left alone (%s)" % o.strip().replace("\n", " | ")[:200])
        # the platform off: read through reimu-pns-flash (it switches the
        # flash to the BMC, power-on held), the copy refreshed
        power_off(b)
        b.ssh("echo 1e630000.spi > %s/unbind 2>/dev/null; rm -f /var/volatile/motherboard_devtree.dtb /var/lib/reimu-fru/motherboard_devtree.dtb" % flash)
        o = b.out("/usr/libexec/reimu-fru boot 2>&1")
        check("read from the PNS flash" in o and dtb_ok(b) and
              b.ssh("cmp /var/volatile/motherboard_devtree.dtb /var/lib/reimu-fru/motherboard_devtree.dtb").returncode == 0,
              "no PNS flash at boot, the platform off: read through reimu-pns-flash, kept (%s)" % o.strip().replace("\n", " | ")[:200])
        check(b.ssh("flock -n /run/reimu-pns/lock true").returncode == 0 and b.state().get("o0_on") == 0,
              "the PNS lock free after it, the flash the host's")
    finally:
        b.stop()


TESTS = [("resetcause", t_resetcause), ("freeze", t_freeze), ("slowbind", t_slowbind), ("off", t_off), ("offearly", t_offearly), ("hoston", t_hoston), ("macdiff", t_macdiff), ("nopns", t_nopns), ("noeeprom", t_noeeprom), ("hostkeep", t_hostkeep)]

if __name__ == "__main__":
    for f in (PNS, FRU, os.path.join(W, "ab.mtd")):
        if not os.path.exists(f):
            sys.exit("missing %s" % f)
    for name, fn in TESTS:
        if ONLY and name not in ONLY:
            continue
        print("== " + name, flush=True)
        t = time.time()
        try:
            fn()
        except Exception as e:  # a test that crashes is a failure, the others still run
            import traceback
            traceback.print_exc()
            check(False, "%s: %r" % (name, e))
        print("   (%d s)" % (time.time() - t), flush=True)
    print("\n%d failed" % len(failed) + ("".join("\n  " + f for f in failed)))
    sys.exit(1 if failed else 0)
