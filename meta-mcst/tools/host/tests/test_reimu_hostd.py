#!/usr/bin/env python3
"""Unit tests of reimu-hostd (the host agent) against a fake /sys, /proc, /etc.

    python3 tools/host/tests/test_reimu_hostd.py [-v]

Nothing of the machine it runs on is read or written: every path goes through
the agent's Fs(root) and every command through a recording fake runner.
"""
import gzip, re, struct, subprocess
import base64
import time, importlib.machinery, importlib.util, json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = os.path.join(HERE, "..", "reimu-hostd.py")


def load_agent():
    loader = importlib.machinery.SourceFileLoader("reimu_hostd", AGENT)
    spec = importlib.util.spec_from_loader("reimu_hostd", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


hd = load_agent()

GPU = "0000:03:00.0"
GPU_DEV = "/sys/devices/pci0000:00/0000:00:01.0/" + GPU


class Tree:
    """a fake root: files, relative symlinks"""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="hostd-")

    def p(self, path):
        return self.root + path

    def put(self, path, text):
        f = self.p(path)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as fh:
            fh.write(text if text.endswith("\n") or text == "" else text + "\n")

    def get(self, path):
        with open(self.p(path)) as fh:
            return fh.read().strip()

    def link(self, path, target):
        """path -> target (both absolute in the fake root), as a relative link"""
        f = self.p(path)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        if os.path.lexists(f):
            os.remove(f)
        os.symlink(os.path.relpath(self.p(target), os.path.dirname(f)), f)

    def rm(self, path):
        f = self.p(path)
        if os.path.isdir(f) and not os.path.islink(f):
            shutil.rmtree(f)
        elif os.path.lexists(f):
            os.remove(f)

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


def pci_dev(t, slot, parent, vendor, device, cls, driver=None, speed=None, width=None, numa="-1"):
    d = "%s/%s" % (parent, slot)
    t.put(d + "/vendor", "0x" + vendor)
    t.put(d + "/device", "0x" + device)
    t.put(d + "/class", "0x" + cls)
    t.put(d + "/subsystem_vendor", "0x" + vendor)
    t.put(d + "/subsystem_device", "0x0b36")
    t.put(d + "/revision", "0xc1")
    t.put(d + "/numa_node", numa)
    if speed:
        t.put(d + "/current_link_speed", speed)
        t.put(d + "/current_link_width", str(width))
        t.put(d + "/max_link_speed", "16.0 GT/s PCIe")
        t.put(d + "/max_link_width", "16")
    if driver:
        t.put("/sys/bus/pci/drivers/%s/new_id" % driver, "")
        t.link(d + "/driver", "/sys/bus/pci/drivers/" + driver)
    t.link("/sys/bus/pci/devices/" + slot, d)
    return d


def gpu_hwmon(t, n=2, enable=2, pwm=0):
    hw = GPU_DEV + "/hwmon/hwmon%d" % n
    vals = {"name": "amdgpu", "temp1_input": "52000", "temp1_label": "edge", "temp1_crit": "100000",
            "temp2_input": "61000", "temp2_label": "junction", "temp2_crit": "110000",
            "temp3_input": "58000", "temp3_label": "mem", "temp3_crit": "105000",
            "fan1_input": "0", "fan1_min": "0", "fan1_max": "3200", "pwm1": str(pwm), "pwm1_enable": str(enable),
            "pwm1_min": "0", "pwm1_max": "255", "power1_average": "35000000", "power1_cap": "180000000",
            "freq1_input": "800000000", "freq1_label": "sclk", "freq2_input": "875000000", "freq2_label": "mclk"}
    for k, v in vals.items():
        t.put(hw + "/" + k, v)
    t.link(hw + "/device", GPU_DEV)
    t.link("/sys/class/hwmon/hwmon%d" % n, hw)
    return hw


def board(t):
    """the 1Э8СВ-uATX host as seen by the agent: E8C2, 2 NUMA... (one node
    here), EDAC with 2 DIMMs, RX 5700 XT, an NVMe and a SATA disk, 2 NICs"""
    t.put("/proc/cpuinfo", "".join(
        "processor\t: %d\nvendor_id\t: Elbrus-MCST\ncpu family\t: 4\nmodel\t\t: 9\nmodel name\t: E8C2\n"
        "revision\t: 0\ncpu MHz\t\t: 1550.000000\n\n" % i for i in range(8)))
    t.put("/proc/meminfo", "MemTotal:       32864256 kB\nMemFree:        20000000 kB\nMemAvailable:   24000000 kB\n"
          "SwapTotal:       4194300 kB\nSwapFree:        4194300 kB\n")
    t.put("/proc/loadavg", "0.52 0.40 0.31 2/345 6789")
    t.put("/proc/uptime", "3600.50 20000.00")
    t.put("/proc/sys/kernel/osrelease", "6.1.0-3.el-e8c2")
    t.put("/proc/sys/kernel/hostname", "elbrus")
    t.put("/proc/sys/kernel/arch", "e2k")
    t.put("/etc/os-release", 'NAME="Альт Рабочая станция"\nID=altlinux\nVERSION_ID=10.2\nPRETTY_NAME="ALT Workstation 10.2 (e2k)"\n')
    t.put("/sys/devices/system/node/node0/cpulist", "0-7")
    t.put("/sys/devices/system/node/node0/meminfo", "Node 0 MemTotal:       32864256 kB\nNode 0 MemFree: 1 kB\n")
    t.put("/sys/devices/system/node/online", "0")
    # EDAC: one controller, 2 DIMMs, 2 csrows
    mc = "/sys/devices/system/edac/mc/mc0"
    t.put(mc + "/mc_name", "e2k_mc")
    t.put(mc + "/size_mb", "32768")
    t.put(mc + "/ce_count", "3")
    t.put(mc + "/ue_count", "0")
    t.put(mc + "/ce_noinfo_count", "1")
    t.put(mc + "/ue_noinfo_count", "0")
    for i, ce in ((0, 2), (1, 0)):
        t.put(mc + "/dimm%d/dimm_label" % i, "DIMM%d" % i)
        t.put(mc + "/dimm%d/size" % i, "16384")
        t.put(mc + "/dimm%d/dimm_mem_type" % i, "Registered-DDR4")
        t.put(mc + "/dimm%d/dimm_edac_mode" % i, "SECDED")
        t.put(mc + "/dimm%d/dimm_ce_count" % i, str(ce))
        t.put(mc + "/dimm%d/dimm_ue_count" % i, "0")
        t.put(mc + "/csrow%d/ce_count" % i, str(ce))
        t.put(mc + "/csrow%d/ue_count" % i, "0")
        t.put(mc + "/csrow%d/size_mb" % i, "16384")
    # PCIe: the root port, the GPU, its audio, the NIC
    root = "/sys/devices/pci0000:00"
    pci_dev(t, "0000:00:01.0", root, "1fff", "8000", "060400", "pcieport", "8.0 GT/s PCIe", 16, "0")
    pci_dev(t, GPU, root + "/0000:00:01.0", "1002", "731f", "030000", "amdgpu", "8.0 GT/s PCIe", 16)
    for k, v in (("gpu_busy_percent", "7"), ("mem_busy_percent", "3"), ("mem_info_vram_total", str(8 << 30)),
                 ("mem_info_vram_used", str(512 << 20)), ("vbios_version", "113-D1820201-101")):
        t.put(GPU_DEV + "/" + k, v)
    pci_dev(t, "0000:03:00.1", root + "/0000:00:01.0", "1002", "ab38", "040300", "snd_hda_intel", "8.0 GT/s PCIe", 16)
    pci_dev(t, "0000:01:01.1", root, "8086", "4d45", "020000", "l_e1000")
    gpu_hwmon(t)
    # disks: NVMe (serial in sysfs, nvme hwmon), SATA (serial in VPD page 0x80, drivetemp)
    nv = "/sys/devices/pci0000:00/0000:00:02.0/0000:02:00.0/nvme/nvme0"
    t.put(nv + "/model", "Samsung SSD 970 EVO Plus 1TB          ")
    t.put(nv + "/serial", "S4EWNX0R123456      ")
    t.put(nv + "/firmware_rev", "2B2QEXM7")
    t.put(nv + "/nvme0n1/size", str(1953525168))
    t.put(nv + "/nvme0n1/queue/rotational", "0")
    t.link(nv + "/nvme0n1/device", nv)
    t.link("/sys/block/nvme0n1", nv + "/nvme0n1")
    t.put(nv + "/hwmon1/name", "nvme")
    t.put(nv + "/hwmon1/temp1_input", "41850")
    t.put(nv + "/hwmon1/temp1_label", "Composite")
    t.link(nv + "/hwmon1/device", nv)
    t.link("/sys/class/hwmon/hwmon1", nv + "/hwmon1")
    sd = "/sys/devices/pci0000:00/0000:00:03.0/ata1/host0/target0:0:0/0:0:0:0"
    t.put(sd + "/model", "WDC WD40EFRX-68N")
    t.put(sd + "/vendor", "ATA     ")
    with open(t.p(sd) + "/vpd_pg80", "wb") as fh:  # header, then the serial
        fh.write(b"\x00\x80\x00\x14     WD-WCC7K1234567")
    t.put(sd + "/block/sda/size", str(7814037168))
    t.put(sd + "/block/sda/queue/rotational", "1")
    t.link(sd + "/block/sda/device", sd)
    t.link("/sys/block/sda", sd + "/block/sda")
    t.put(sd + "/hwmon/hwmon3/name", "drivetemp")
    t.put(sd + "/hwmon/hwmon3/temp1_input", "35000")
    t.link(sd + "/hwmon/hwmon3/device", sd)
    t.link("/sys/class/hwmon/hwmon3", sd + "/hwmon/hwmon3")
    t.put("/sys/devices/virtual/block/loop0/size", "0")
    t.link("/sys/block/loop0", "/sys/devices/virtual/block/loop0")
    # NICs: f0 down, f1 up (the board's internal LAN to the BMC), lo
    for name, mac, state in (("enp1s1f0", "98:a7:b0:12:34:60", "down"), ("enp1s1f1", "98:a7:b0:12:34:61", "up")):
        n = "/sys/devices/pci0000:00/0000:01:01.1/net/" + name
        t.put(n + "/address", mac)
        t.put(n + "/operstate", state)
        t.put(n + "/carrier", "1" if state == "up" else "0")
        t.put(n + "/speed", "1000" if state == "up" else "-1")
        t.put(n + "/mtu", "1500")
        t.put(n + "/type", "1")
        t.link(n + "/device", "/sys/devices/pci0000:00/0000:01:01.1")
        t.link("/sys/class/net/" + name, n)
    t.put("/sys/devices/virtual/net/lo/address", "00:00:00:00:00:00")
    t.put("/sys/devices/virtual/net/lo/operstate", "unknown")
    t.put("/sys/devices/virtual/net/lo/type", "772")
    t.link("/sys/class/net/lo", "/sys/devices/virtual/net/lo")
    usb_dev(t, "4-4", "1d6b", "0107")  # the BMC's virtual hub, autosuspend on (the kernel's default)
    t.put("/proc/net/if_inet6", "fe800000000000009aa7b0fffe123461 03 40 20 80 enp1s1f1\n"
          "00000000000000000000000000000001 01 80 10 80       lo\n")


class Runner:
    """records commands; answers from a table (argv[0] -> (rc, out))"""

    def __init__(self, table=None):
        self.calls, self.table = [], table or {}

    def __call__(self, argv, timeout=10):
        self.calls.append(list(argv))
        r = self.table.get(argv[0])
        if callable(r):
            return r(argv)
        return r if r else (127, "")


LSPCI = ("Slot:\t0000:03:00.0\nClass:\tVGA compatible controller\nVendor:\tAdvanced Micro Devices, Inc. [AMD/ATI]\n"
         "Device:\tNavi 10 [Radeon RX 5600 OEM/5600 XT / 5700/5700 XT]\nRev:\tc1\n\n"
         "Slot:\t0000:01:01.1\nClass:\tEthernet controller\nVendor:\tIntel Corporation\nDevice:\tEthernet 4d45\n\n")


class Base(unittest.TestCase):
    def setUp(self):
        self.t = Tree()
        board(self.t)
        self.fs = hd.Fs(self.t.root)
        self.run = Runner()

    def tearDown(self):
        self.t.cleanup()


# ------------------------------------------------------------------ inventory
class TestInventory(Base):
    def inv(self):
        self.run.table["lspci"] = (0, LSPCI)
        return hd.Collector(self.fs, self.run, hd.parse_config("")).inventory()

    def test_cpu(self):
        c = self.inv()["cpu"]
        self.assertEqual(c["model"], "E8C2")
        self.assertEqual(c["threads"], 8)
        self.assertEqual(c["mhz"], 1550)
        self.assertEqual(c["numa"], [{"node": 0, "cpus": "0-7", "mem_mib": 32094}])

    def test_memory_and_dimms(self):
        m = self.inv()["memory"]
        self.assertEqual(m["total_mib"], 32094)
        self.assertEqual(m["ecc"], "edac")
        self.assertEqual([d["label"] for d in m["dimms"]], ["DIMM0", "DIMM1"])
        self.assertEqual(m["dimms"][0]["size_mib"], 16384)
        self.assertEqual(m["dimms"][0]["type"], "Registered-DDR4")

    def e2k_edac_board(self):
        """the board's ALT 6.1 e2k_edac: one controller, nothing per DIMM"""
        self.t.rm("/sys/devices/system/edac")
        mc = "/sys/devices/system/edac/mc/mc0"
        for f, v in (("mc_name", "E2K_EDAC_MC.0"), ("size_mb", "0"), ("ce_count", "2"), ("ue_count", "0"),
                     ("ce_noinfo_count", "0"), ("ue_noinfo_count", "0"), ("seconds_since_reset", "512")):
            self.t.put(mc + "/" + f, v)

    def test_memory_e2k_edac_one_controller(self):
        self.e2k_edac_board()
        m = self.inv()["memory"]
        self.assertEqual(m["ecc"], "edac", "a controller registered: ECC present, even with size_mb 0 and no DIMMs")
        self.assertEqual(m["dimms"], [])
        self.assertEqual(m["controllers"], [{"mc": 0, "name": "E2K_EDAC_MC.0", "size_mib": 0}])
        e = hd.Collector(self.fs, self.run, hd.parse_config("")).edac()
        self.assertEqual((e["loaded"], e["ce_total"], [x["name"] for x in e["mcs"]], e["mcs"][0]["dimms"]),
                         (True, 2, ["E2K_EDAC_MC.0"], []))

    def test_inventory_again_when_edac_comes(self):
        """e2k_edac loaded after the agent started (the page's button, or by
        hand): the inventory said "unknown" and was sent again only hourly"""
        self.t.rm("/sys/devices/system/edac")
        self.run.table["lspci"] = (0, LSPCI)

        class Link:
            def __init__(self):
                self.sent = []

            def send(self, m):
                self.sent.append(m)
        ag = hd.Agent(hd.parse_config(""), {}, self.fs, self.run)
        link = Link()
        ag.send_inventory(link, force=True)
        self.assertEqual(link.sent[-1]["data"]["memory"]["ecc"], "unknown")
        ag.after_metrics(link, ag.col.metrics(1.0))
        self.assertEqual(len(link.sent), 1, "nothing changed: no inventory again")
        self.e2k_edac_board()
        ag.after_metrics(link, ag.col.metrics(2.0))
        self.assertEqual(len(link.sent), 2, "EDAC came: the inventory at once")
        self.assertEqual(link.sent[-1]["data"]["memory"]["ecc"], "edac")
        ag.after_metrics(link, ag.col.metrics(3.0))
        self.assertEqual(len(link.sent), 2)

    def test_memory_without_edac(self):
        self.t.rm("/sys/devices/system/edac")
        m = self.inv()["memory"]
        self.assertEqual(m["ecc"], "unknown")
        self.assertEqual(m["dimms"], [])

    def test_pci(self):
        pci = {d["slot"]: d for d in self.inv()["pci"]}
        g = pci[GPU]
        self.assertEqual((g["vendor"], g["device"], g["class"], g["driver"]), ("1002", "731f", "030000", "amdgpu"))
        self.assertEqual(g["link"], {"speed": "8.0 GT/s PCIe", "width": 16, "max_speed": "16.0 GT/s PCIe", "max_width": 16})
        self.assertEqual(g["numa"], -1)
        self.assertEqual(g["name"], "Navi 10 [Radeon RX 5600 OEM/5600 XT / 5700/5700 XT]")
        self.assertEqual(g["vendor_name"], "Advanced Micro Devices, Inc. [AMD/ATI]")
        self.assertNotIn("link", pci["0000:01:01.1"])
        self.assertEqual(pci["0000:00:01.0"]["numa"], 0)

    def test_pci_without_lspci(self):
        pci = {d["slot"]: d for d in hd.Collector(self.fs, self.run, hd.parse_config("")).inventory()["pci"]}
        self.assertNotIn("name", pci[GPU])

    def test_disks(self):
        d = {x["name"]: x for x in self.inv()["disks"]}
        self.assertEqual(sorted(d), ["nvme0n1", "sda"])
        self.assertEqual(d["nvme0n1"]["model"], "Samsung SSD 970 EVO Plus 1TB")
        self.assertEqual(d["nvme0n1"]["serial"], "S4EWNX0R123456")
        self.assertEqual(d["nvme0n1"]["size"], 1953525168 * 512)
        self.assertEqual(d["nvme0n1"]["rotational"], False)
        self.assertEqual(d["sda"]["serial"], "WD-WCC7K1234567")
        self.assertEqual(d["sda"]["rotational"], True)

    def test_nics(self):
        n = {x["name"]: x for x in self.inv()["nics"]}
        self.assertEqual(sorted(n), ["enp1s1f0", "enp1s1f1"])
        self.assertEqual(n["enp1s1f1"]["mac"], "98:a7:b0:12:34:61")
        self.assertEqual(n["enp1s1f1"]["driver"], "l_e1000")
        self.assertEqual(n["enp1s1f1"]["state"], "up")
        self.assertEqual(n["enp1s1f1"]["speed"], 1000)
        self.assertIn("fe80::9aa7:b0ff:fe12:3461", n["enp1s1f1"]["addrs"])
        self.assertIsNone(n["enp1s1f0"]["speed"])

    def test_os(self):
        o = self.inv()["os"]
        self.assertEqual(o["name"], "ALT Workstation 10.2 (e2k)")
        self.assertEqual(o["kernel"], "6.1.0-3.el-e8c2")
        self.assertEqual(o["arch"], "e2k")
        self.assertEqual(o["boot"], "native-e2k")
        self.assertEqual(o["hostname"], "elbrus")

    def test_gpu(self):
        g = self.inv()["gpu"]
        self.assertEqual(g["slot"], GPU)
        self.assertEqual(g["vram_total"], 8 << 30)
        self.assertEqual(g["vbios"], "113-D1820201-101")

    def _dmi(self, *records, cut=None):
        d = self.t.root + "/sys/firmware/dmi/tables"
        os.makedirs(d, exist_ok=True)
        blob = b"".join(records)
        with open(os.path.join(d, "DMI"), "wb") as f:
            f.write(blob[:cut] if cut else blob)
        return blob

    @staticmethod
    def _type17(size=0x8000 | 0, ext=0, kind=0x1A, detail=0x2080, speed=3200, conf=2416, part="M393A4K40DB3-CWE", handle=0x11, short=False):
        """an SMBIOS 3.3 type 17 record, its fields at the spec's offsets"""
        b = bytearray(0x5C)
        b[0], b[1] = 17, 0x5C
        struct.pack_into("<H", b, 2, handle)
        struct.pack_into("<H", b, 0x0C, size)
        b[0x12] = kind
        struct.pack_into("<H", b, 0x13, detail)
        struct.pack_into("<H", b, 0x15, speed)
        b[0x10], b[0x11], b[0x17], b[0x18], b[0x19], b[0x1A] = 1, 1, 2, 3, 0, 4
        struct.pack_into("<I", b, 0x1C, ext)
        struct.pack_into("<H", b, 0x20, conf)
        if short:      # SMBIOS 2.3: the record ends before the part number's neighbours
            b[1] = 0x1B
            b = b[:0x1B]
        return bytes(b) + b"_\0Bank 1, Hex 0xCE\0..\0" + part.encode() + b"\0\0"

    def test_memory_modules_from_dmi(self):
        """SMBIOS type 17 from the raw table: no dmidecode on the machine"""
        bios = bytes([0, 0x18]) + bytes(0x16) + b"Vendor\0Ver\0\0"
        array = bytes([16, 0x17]) + bytes(0x15) + b"\0\0"
        end = bytes([127, 4, 0, 0]) + b"\0\0"
        self._dmi(bios, array,
                  self._type17(size=0x7FFF, ext=32768),            # 32 GiB through the extended size
                  self._type17(size=0, part="NO DIMM"),            # an empty slot
                  self._type17(size=0xFFFF, part="UNKNOWN"),       # size unknown: not a module to count
                  self._type17(size=16384, kind=0x18, detail=0x80, speed=1600, conf=0, part="PLAIN"),  # 16 GiB DDR3, not registered
                  self._type17(size=0x8000 | 16384, part="KB"),    # the unit bit: 16 MiB in KiB
                  end, self._type17(size=8192, part="AFTER END"))
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        mods = c.memory()["modules"]
        self.assertEqual(len(mods), 3)
        self.assertEqual(mods[0], {"size_gb": 32, "type": "DDR4", "registered": True, "rated_mts": 3200, "configured_mts": 2416, "part": "M393A4K40DB3-CWE"})
        self.assertEqual((mods[1]["size_gb"], mods[1]["type"], mods[1]["registered"], mods[1]["configured_mts"], mods[1]["part"]), (16, "DDR3", False, None, "PLAIN"))
        self.assertEqual(mods[2]["size_gb"], 0.02)

    def test_memory_modules_short_cut_or_absent(self):
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        self.assertNotIn("modules", c.memory(), "no table: no field, the rest works")
        self.assertIn("total_mib", c.memory())
        full = self._type17(size=32768, part="WHOLE") + self._type17(size=8192, part="CUT")
        one = len(self._type17(size=32768, part="WHOLE"))
        for cut in (one + 2, one + 30, one + 0x5C + 3, len(full) - 1):
            self._dmi(full, cut=cut)
            mods = c.memory()["modules"]
            self.assertEqual(mods[0]["part"], "WHOLE", cut)
            self.assertLessEqual(len(mods), 1, cut)     # a cut record is not a module
        self._dmi(self._type17(size=8192, short=True, part="OLD"))     # a short record: what it has
        m = c.memory()["modules"][0]
        self.assertEqual((m["size_gb"], m["configured_mts"], m["part"]), (8, None, "OLD"))
        self._dmi(b"\xff" * 300)      # junk, a record length that loops
        self.assertEqual(c.memory().get("modules", []), [])
        self._dmi(bytes([17, 2, 0, 0]) * 100)  # a record shorter than its header
        self.assertEqual(c.memory().get("modules", []), [])

    def test_map_topology(self):
        """what the board map shows slots with: PCI parents, a disk's port, USB without serials"""
        t = self.t
        d = "/sys/devices/pci0000:00/0000:00:00.0"
        t.put(d + "/0000:01:08.0/vendor", "0x1fff")
        t.put(d + "/0000:01:08.0/0000:08:00.0/vendor", "0x1002")
        t.link("/sys/bus/pci/devices/0000:01:08.0", d + "/0000:01:08.0")
        t.link("/sys/bus/pci/devices/0000:08:00.0", d + "/0000:01:08.0/0000:08:00.0")
        ata = d + "/0000:01:03.0/ata4/host3/target3:0:0/3:0:0:0"
        t.put(ata + "/model", "NT-512")
        t.put("/sys/block/sdz/size", "2048")
        t.link("/sys/block/sdz/device", ata)
        usb = d + "/0000:01:0b.1/usb4/4-1/4-1:1.0/host8/target8:0:0/8:0:0:0"
        t.put(usb + "/model", "Ultra Fit")
        t.put("/sys/block/sdy/size", "2048")
        t.link("/sys/block/sdy/device", usb)
        for n, vals in (("4-1", {"idVendor": "0781", "idProduct": "5583", "product": "Ultra Fit", "speed": "480", "maxchild": "0", "serial": "SECRET"}),
                        ("4-4", {"idVendor": "1d6b", "idProduct": "0107", "product": "USB Virtual Hub", "speed": "480", "maxchild": "5"}),
                        ("usb4", {"idVendor": "1d6b", "idProduct": "0002", "product": "EHCI", "speed": "480", "maxchild": "4"})):
            for k, v in vals.items():
                t.put("/sys/bus/usb/devices/%s/%s" % (n, k), v)
        inv = self.inv()
        pci = {x["slot"]: x for x in inv["pci"]}
        self.assertEqual(pci["0000:08:00.0"]["parent"], "0000:01:08.0")
        self.assertEqual(pci["0000:01:08.0"]["parent"], "0000:00:00.0")
        disks = {x["name"]: x for x in inv["disks"]}
        self.assertEqual(disks["sdz"]["bus"], {"pci": "0000:01:03.0", "ata": 4})
        self.assertEqual(disks["sdy"]["bus"]["usb"], "4-1")
        usbs = {x["name"]: x for x in inv["usb"]}
        self.assertEqual(sorted(usbs), ["4-1", "4-4"])
        self.assertEqual(usbs["4-1"], {"name": "4-1", "id": "0781:5583", "product": "Ultra Fit", "speed": 480, "hub": False})
        self.assertTrue(usbs["4-4"]["hub"])
        self.assertNotIn("SECRET", json.dumps(inv["usb"]))

    def test_inventory_is_json(self):
        json.dumps(self.inv())


# ------------------------------------------------------------------ metrics
class TestMetrics(Base):
    def m(self, cfg=""):
        return hd.Collector(self.fs, self.run, hd.parse_config(cfg)).metrics(1000.0)

    def test_load_mem(self):
        m = self.m()
        self.assertEqual(m["load"], [0.52, 0.40, 0.31])
        self.assertEqual(m["mem"]["total_kib"], 32864256)
        self.assertEqual(m["mem"]["avail_kib"], 24000000)
        self.assertEqual(m["uptime"], 3600)

    def test_edac(self):
        e = self.m()["edac"]
        self.assertTrue(e["loaded"])
        self.assertEqual((e["ce_total"], e["ue_total"]), (4, 0))  # 3 + 1 without info
        mc = e["mcs"][0]
        self.assertEqual((mc["mc"], mc["ce"], mc["ue"], mc["ce_noinfo"]), (0, 3, 0, 1))
        self.assertEqual([(d["label"], d["ce"], d["ue"]) for d in mc["dimms"]], [("DIMM0", 2, 0), ("DIMM1", 0, 0)])
        self.assertEqual([(r["csrow"], r["ce"]) for r in mc["csrows"]], [(0, 2), (1, 0)])

    def test_edac_counter_increase(self):
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        c.metrics(1)
        self.t.put("/sys/devices/system/edac/mc/mc0/ue_count", "1")
        self.t.put("/sys/devices/system/edac/mc/mc0/dimm1/dimm_ue_count", "1")
        e = c.metrics(2)["edac"]
        self.assertEqual(e["ue_total"], 1)
        self.assertEqual(e["mcs"][0]["dimms"][1]["ue"], 1)

    def test_edac_not_loaded(self):
        self.t.rm("/sys/devices/system/edac")
        e = self.m()["edac"]
        self.assertEqual(e, {"loaded": False, "mcs": [], "ce_total": 0, "ue_total": 0})

    def test_gpu(self):
        g = self.m()["gpu"]
        self.assertEqual((g["temp_edge"], g["temp_junction"], g["temp_mem"]), (52.0, 61.0, 58.0))
        self.assertEqual((g["crit_edge"], g["crit_junction"], g["crit_mem"]), (100.0, 110.0, 105.0))
        self.assertEqual(g["fan_rpm"], 0)
        self.assertEqual((g["pwm"], g["pwm_enable"], g["pwm_pct"]), (0, 2, 0.0))
        self.assertEqual(g["power_w"], 35.0)
        self.assertEqual(g["power_cap_w"], 180.0)
        self.assertEqual((g["sclk_mhz"], g["mclk_mhz"]), (800, 875))
        self.assertEqual((g["busy_pct"], g["mem_busy_pct"]), (7, 3))
        self.assertEqual((g["vram_used"], g["vram_total"]), (512 << 20, 8 << 30))
        self.assertEqual(g["link"], {"speed": "8.0 GT/s PCIe", "width": 16})

    def test_no_gpu(self):
        self.t.rm(GPU_DEV + "/driver")
        self.assertIsNone(self.m()["gpu"])

    def test_hwmon_temps(self):
        temps = {(x["chip"], x["label"]): x["value"] for x in self.m()["temps"]}
        self.assertEqual(temps[("nvme", "Composite")], 41.85)
        self.assertEqual(temps[("amdgpu", "junction")], 61.0)
        self.assertEqual(temps[("drivetemp", "temp1")], 35.0)

    def test_disk_temps(self):
        d = {x["name"]: x for x in self.m()["disks"]}
        self.assertEqual(d["nvme0n1"]["temp"], 41.85)
        self.assertEqual(d["sda"]["temp"], 35.0)
        self.assertIsNone(d["sda"]["smart"])  # no smartctl

    def test_smart(self):
        rep = {"smart_status": {"passed": False}, "temperature": {"current": 47}}
        self.run.table["smartctl"] = lambda argv: (0, json.dumps(rep))
        d = {x["name"]: x for x in self.m()["disks"]}
        self.assertEqual(d["sda"]["smart"], "FAILED")
        self.assertIn(["smartctl", "-j", "-H", "-A", "/dev/sda"], self.run.calls)
        n = len(self.run.calls)
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        c.metrics(0)
        c.metrics(60)  # cached: smartctl at most every SMART_SEC
        self.assertEqual(len([x for x in self.run.calls[n:] if x[0] == "smartctl"]), 2)

    def test_smart_off(self):
        self.run.table["smartctl"] = (0, "{}")
        self.m("SMART=no")
        self.assertFalse([c for c in self.run.calls if c[0] == "smartctl"])


# ------------------------------------------------------------------ GPU fan
class TestGpuFan(Base):
    HW = GPU_DEV + "/hwmon/hwmon2"

    def fan(self, floor=30, **kw):
        return hd.GpuFan(self.fs, floor=floor, **kw)

    def hw(self, k):
        return self.t.get(self.HW + "/" + k)

    # the policy kept across a restart (of the agent, of the host)
    def test_policy_survives_a_restart_with_the_bmc_down(self):
        self.fan().set_policy("manual", 50)
        f = self.fan()  # the new process, no word from the BMC yet
        self.assertEqual((f.mode, f.duty), ("manual", 50))
        self.assertTrue(f.lost_hold())
        f.tick(0, False)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "128"))

    def test_policy_low_duty_held_at_link_lost_duty_after_a_restart(self):
        self.fan().set_policy("manual", 30)
        f = self.fan(link_lost_duty=40)
        f.tick(0, False)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", str(int(40 * 255 / 100.0 + 0.5))))

    def test_policy_hot_or_unknown_card_goes_to_the_driver_after_a_restart(self):
        self.fan().set_policy("manual", 50)
        self.t.put(self.HW + "/temp1_input", "71000")
        f = self.fan()
        f.tick(0, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")
        self.t.rm(self.HW + "/temp1_input")
        f = self.fan()
        f.tick(0, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_policy_auto_from_the_bmc_overwrites(self):
        self.fan().set_policy("manual", 50)
        self.fan().set_policy("auto")
        f = self.fan()
        self.assertEqual(f.mode, "auto")
        self.assertFalse(f.lost_hold())
        f.tick(0, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_policy_a_bad_file_counts_for_nothing(self):
        for bad in ("", "{", "[]", "1", "null", '{"duty":50}', '{"mode":"turbo","duty":50}', '{"mode":"manual"}',
                    '{"mode":"manual","duty":null}', '{"mode":"manual","duty":"50"}', '{"mode":"manual","duty":true}',
                    '{"mode":"manual","duty":101}', '{"mode":"manual","duty":-1}', '{"mode":"manual","duty":NaN}',
                    '{"mode":["manual"],"duty":50}', "\xff\xfe\x00"):
            self.t.put(hd.GPU_POLICY, bad)
            f = self.fan()
            self.assertEqual((f.mode, f.duty), ("auto", None), bad)
            self.assertFalse(f.lost_hold(), bad)

    def test_policy_valid_file_read_with_the_floor(self):
        self.t.put(hd.GPU_POLICY, '{"mode": "manual", "duty": 10}')
        f = self.fan()
        self.assertEqual((f.mode, f.duty), ("manual", 30))

    def test_policy_refused_is_not_written(self):
        self.fan().set_policy("manual", 50)
        self.assertFalse(self.fan().set_policy("manual", 500)[0])
        self.assertEqual(self.fan().duty, 50)

    def test_policy_written_atomically(self):
        f = self.fan()
        f.set_policy("manual", 50)
        self.assertEqual(os.listdir(os.path.dirname(self.t.p(hd.GPU_POLICY))), [os.path.basename(hd.GPU_POLICY)])
        rename, hd.os.rename = hd.os.rename, lambda *a: (_ for _ in ()).throw(OSError("no"))
        try:
            ok, _ = f.set_policy("manual", 60)
        finally:
            hd.os.rename = rename
        self.assertTrue(ok, "not saved: still the policy of this process")
        self.assertEqual(f.duty, 60)
        self.assertEqual(self.fan().duty, 50, "the old file whole")

    def test_policy_unwritable_directory_does_not_raise(self):
        self.t.put("/var/lib/reimu-hostd", "a file where the directory should be")
        ok, _ = self.fan().set_policy("manual", 50)
        self.assertTrue(ok)

    def test_policy_same_again_is_not_written_again(self):
        f = self.fan()
        f.set_policy("manual", 50)
        ino = os.stat(self.t.p(hd.GPU_POLICY)).st_ino
        f.set_policy("manual", 50)
        self.assertEqual(os.stat(self.t.p(hd.GPU_POLICY)).st_ino, ino)
        g = self.fan()
        g.set_policy("manual", 50)
        self.assertEqual(os.stat(self.t.p(hd.GPU_POLICY)).st_ino, ino, "a reconnect sends it again: no write")

    def test_policy_stays_through_restore_auto(self):
        f = self.fan()
        f.set_policy("manual", 50)
        f.tick(0, True)
        f.restore_auto("agent stopped")
        self.assertEqual(self.hw("pwm1_enable"), "2", "still given back at stop")
        self.assertEqual(self.fan().mode, "manual")

    def test_policy_not_applied_when_the_host_does_not_allow_it(self):
        self.fan().set_policy("manual", 50)
        cfg = hd.parse_config("ALLOW=diag")
        a = hd.Agent(cfg, {"KEY": "00", "FINGERPRINT": "00"}, self.fs, lambda argv, timeout=10: (127, ""))
        self.assertEqual(a.fan.mode, "auto")

    def test_policy_removed_with_its_directory_if_empty(self):
        self.fan().set_policy("manual", 50)
        hd.remove_gpu_policy(self.fs)
        self.assertFalse(os.path.exists(self.t.p(os.path.dirname(hd.GPU_POLICY))))
        hd.remove_gpu_policy(self.fs)  # twice: nothing there
        self.fan().set_policy("manual", 50)
        self.t.put("/var/lib/reimu-hostd/other", "x")
        hd.remove_gpu_policy(self.fs)
        self.assertFalse(os.path.exists(self.t.p(hd.GPU_POLICY)))
        self.assertTrue(os.path.exists(self.t.p("/var/lib/reimu-hostd/other")))

    def test_manual(self):
        f = self.fan()
        ok, msg = f.set_policy("manual", 50)
        self.assertTrue(ok, msg)
        f.tick(0, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "128"))

    def test_safety_floor(self):
        f = self.fan()
        ok, msg = f.set_policy("manual", 10)
        self.assertTrue(ok)
        self.assertIn("30", msg)
        f.tick(0, True)
        self.assertEqual(self.hw("pwm1"), "77")  # 30 % of 255
        self.assertEqual(f.state(0)["duty"], 30)

    def test_floor_cannot_be_configured_below_20(self):
        self.assertEqual(hd.parse_config("GPU_FAN_FLOOR=5")["GPU_FAN_FLOOR"], 20)

    def test_bad_mode_and_duty(self):
        f = self.fan()
        self.assertFalse(f.set_policy("rocket", 50)[0])
        self.assertFalse(f.set_policy("manual", "abc")[0])
        self.assertFalse(f.set_policy("manual", 150)[0])
        f.tick(0, True)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_auto(self):
        f = self.fan()
        f.set_policy("manual", 60)
        f.tick(0, True)
        f.set_policy("auto")
        f.tick(1, True)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_reapply_after_gpu_reset(self):
        """the driver resets pwm1_enable to 2 (and the fans stop) after a hang"""
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        self.t.put(self.HW + "/pwm1_enable", "2")
        self.t.put(self.HW + "/pwm1", "0")
        ev = f.tick(2, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "102"))
        self.assertEqual([e["kind"] for e in ev], ["gpu_fan_reapplied"])
        self.assertEqual(f.state(2)["reapplied"], 1)

    def test_policy_change_is_not_a_reapply(self):
        """a new duty, turbo on and off: written, but no "re-applied" event"""
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        f.set_policy("manual", 60)
        ev = f.tick(2, True)
        f.turbo(1, 2)
        ev += f.tick(4, True)
        ev += f.tick(70, True)  # turbo over: back to 60 %
        self.assertEqual(self.hw("pwm1"), "153")
        self.assertEqual(ev, [])
        self.assertEqual(f.state(70)["reapplied"], 0)

    def test_reapply_after_hwmon_renumbered(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        self.t.rm(self.HW)
        self.t.rm("/sys/class/hwmon/hwmon2")
        gpu_hwmon(self.t, n=5, enable=2, pwm=0)
        ev = f.tick(2, True)
        hw5 = GPU_DEV + "/hwmon/hwmon5"
        self.assertEqual((self.t.get(hw5 + "/pwm1_enable"), self.t.get(hw5 + "/pwm1")), ("1", "102"))
        self.assertTrue(ev)

    def test_gpu_gone_then_back(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        self.t.rm(GPU_DEV + "/hwmon")
        f.tick(2, True)  # no crash
        self.assertFalse(f.state(2)["present"])
        gpu_hwmon(self.t, n=6)
        ev = f.tick(4, True)
        self.assertEqual(self.t.get(GPU_DEV + "/hwmon/hwmon6/pwm1_enable"), "1")
        self.assertEqual([e["kind"] for e in ev], ["gpu_fan_reapplied"])

    def lost(self, duty=30, **kw):
        f = self.fan(**kw)
        f.set_policy("manual", duty)
        f.tick(0, True)
        return f

    def test_link_lost_holds_the_floor(self):
        """the idle driver stops the fan (0 rpm): the IOHUB behind the card went to 86 C"""
        f = self.lost(30)
        ev = f.tick(61, False)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "102"))
        self.assertEqual([e["kind"] for e in ev], ["gpu_fan_floor_link_lost"])
        self.assertEqual(f.tick(70, False), [])

    def test_link_lost_keeps_a_higher_duty(self):
        f = self.lost(60)
        f.tick(61, False)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "153"))

    def test_link_lost_hot_card_to_the_driver_and_back(self):
        f = self.lost(40)
        self.t.put(self.HW + "/temp1_input", "71000")
        ev = f.tick(61, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")
        self.assertEqual([e["kind"] for e in ev], ["gpu_fan_auto_link_lost"])
        self.t.put(self.HW + "/temp1_input", "65000")  # between: stays the driver's
        f.tick(70, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")
        self.t.put(self.HW + "/temp1_input", "59000")
        f.tick(80, False)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "102"))

    def test_link_lost_no_temperature_to_the_driver(self):
        f = self.lost(40)
        os.unlink(self.t.p(self.HW + "/temp1_input"))
        f.tick(61, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_link_lost_auto_policy_stays_the_drivers(self):
        f = self.fan()
        f.set_policy("auto")
        f.tick(0, True)
        f.tick(61, False)
        self.assertNotEqual(self.hw("pwm1_enable"), "1")

    def test_link_back_after_the_floor(self):
        f = self.lost(30)
        f.tick(61, False)
        f.tick(70, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "77"))

    def test_agent_stop_after_the_floor_gives_it_back(self):
        f = self.lost(30)
        f.tick(61, False)
        f.restore_auto("stop")
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_link_lost_returns_to_auto(self):
        f = self.fan(link_lost_duty=0)
        f.set_policy("manual", 40)
        f.tick(0, True)
        ev = f.tick(61, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")
        self.assertEqual([e["kind"] for e in ev], ["gpu_fan_auto_link_lost"])
        # and stays so (the driver's) while the link is down
        f.tick(70, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_link_lost_restore_retried_after_a_failed_write(self):
        """review: pwm1_enable=2 failing once on link loss was never retried"""
        f = self.fan(link_lost_duty=0)
        f.set_policy("manual", 40)
        f.tick(0, True)
        real, fails = f.fs.write, [1]

        def flaky(path, value):
            if path.endswith("pwm1_enable") and fails[0]:
                fails[0] -= 1
                raise OSError(5, "EIO")
            return real(path, value)
        f.fs.write = flaky
        f.tick(61, False)
        self.assertEqual(self.hw("pwm1_enable"), "1")  # the write failed
        f.tick(63, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")  # retried

    def test_link_back_policy_again(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        f.tick(61, False)
        f.set_policy("manual", 45)  # the BMC sends the policy on reconnect
        f.tick(62, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "115"))

    def test_restore_auto_on_exit(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        f.restore_auto("exit")
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_restart_finds_its_policy_in_place_then_exit_restores(self):
        """the agent killed (SIGKILL) left manual 40 on the card; the new one
        gets the same policy, writes nothing, and must still hand the fan
        back to the driver when it stops"""
        self.t.put(self.HW + "/pwm1_enable", "1")
        self.t.put(self.HW + "/pwm1", "102")
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        f.restore_auto("exit")
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_restore_auto_leaves_untouched_when_never_manual(self):
        self.t.put(self.HW + "/pwm1_enable", "0")  # someone else's choice
        f = self.fan()
        f.restore_auto("exit")
        self.assertEqual(self.hw("pwm1_enable"), "0")

    def test_turbo(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        ok, _ = f.turbo(5, 0)
        self.assertTrue(ok)
        f.tick(1, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "255"))
        self.assertEqual(f.state(1)["mode"], "turbo")
        self.assertEqual(f.state(1)["turbo_left"], 299)
        f.tick(301, True)
        self.assertEqual((self.hw("pwm1_enable"), self.hw("pwm1")), ("1", "102"))
        self.assertEqual(f.state(301)["mode"], "manual")

    def test_turbo_from_auto_back_to_auto(self):
        f = self.fan()
        f.turbo(1, 0)
        f.tick(0, True)
        self.assertEqual(self.hw("pwm1"), "255")
        f.tick(61, True)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_turbo_limits(self):
        f = self.fan()
        self.assertFalse(f.turbo(0, 0)[0])
        self.assertFalse(f.turbo(121, 0)[0])
        self.assertTrue(f.turbo(0, 0, cancel=True)[0])

    def test_turbo_link_lost(self):
        f = self.fan()
        f.turbo(30, 0)
        f.tick(0, True)
        f.tick(65, False)
        self.assertEqual(self.hw("pwm1_enable"), "2")

    def test_no_write_when_already_right(self):
        f = self.fan()
        f.set_policy("manual", 40)
        f.tick(0, True)
        os.chmod(self.t.p(self.HW + "/pwm1"), 0o444)
        try:
            ev = f.tick(2, True)  # nothing to write: no error either
        finally:
            os.chmod(self.t.p(self.HW + "/pwm1"), 0o644)
        self.assertEqual(ev, [])


# ------------------------------------------------------------------ control
class TestControl(Base):
    def ctl(self, cfg=""):
        self.cfg = hd.parse_config(cfg)
        self.fan = hd.GpuFan(self.fs, floor=self.cfg["GPU_FAN_FLOOR"])
        return hd.Controller(self.cfg, self.fan, self.run)

    def test_gpu_fan(self):
        c = self.ctl()
        r = c.handle({"t": "control", "id": 7, "op": "gpu_fan", "mode": "manual", "duty": 55}, 0)
        self.assertEqual((r["t"], r["id"], r["ok"]), ("result", 7, True))
        self.fan.tick(0, True)
        self.assertEqual(self.t.get(GPU_DEV + "/hwmon/hwmon2/pwm1"), "140")

    def test_unknown_op_refused(self):
        r = self.ctl().handle({"t": "control", "id": 1, "op": "exec", "cmd": "rm -rf /"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("not allowed", r["err"])
        self.assertEqual(self.run.calls, [])

    def test_extra_fields_never_reach_a_command(self):
        c = self.ctl()
        self.run.table["systemctl"] = (0, "")
        r = c.handle({"t": "control", "id": 2, "op": "os_power", "action": "reboot", "argv": ["sh", "-c", "id"],
                      "cmd": "x"}, 0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.run.calls, [["systemctl", "reboot"]])

    def test_os_power(self):
        c = self.ctl()
        c.handle({"t": "control", "id": 3, "op": "os_power", "action": "poweroff"}, 0)
        self.assertEqual(self.run.calls, [["systemctl", "poweroff"]])
        r = c.handle({"t": "control", "id": 4, "op": "os_power", "action": "halt; id"}, 0)
        self.assertFalse(r["ok"])
        self.assertEqual(len(self.run.calls), 1)

    def test_os_power_disabled(self):
        c = self.ctl("ALLOW=gpu_fan gpu_turbo")
        r = c.handle({"t": "control", "id": 5, "op": "os_power", "action": "poweroff"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("disabled", r["err"])
        self.assertEqual(self.run.calls, [])

    # the board's ALT 6.1 kernel ships the driver as e2k_edac.ko (CONFIG_EDAC_E2K):
    # "modprobe edac_e2k" failed there with "Module edac_e2k not found"
    def alt_modprobe(self, argv):
        return (0, "") if argv[1] == "e2k_edac" else (1, "modprobe: FATAL: Module %s not found" % argv[1])

    def diag_ctl(self):
        c = self.ctl()
        c.col = hd.Collector(self.fs, self.run, self.cfg)
        self.run.table["dmesg"] = lambda argv: (0, "kernel line one\n" + "x" * 2000 + "\nkernel line last\n")
        return c

    def report(self, r):
        return json.loads(gzip.decompress(base64.b64decode(r["gz"])).decode())

    def test_diag_report_fixed_set(self):
        r = self.diag_ctl().handle({"t": "control", "id": 8, "op": "diag"}, 0)
        self.assertTrue(r["ok"], r)
        d = self.report(r)
        self.assertEqual(set(d), {"inventory", "kernel_log", "edac", "gpu", "temps", "mem", "uptime", "bmc_usb_hub", "i2c_owner", "agent"})
        self.assertIn("kernel line last", d["kernel_log"])
        self.assertNotIn("gz", r["text"])

    def test_diag_reads_no_shared_bus_and_runs_only_dmesg_and_inventory_tools(self):
        c = self.diag_ctl()
        self.run.calls.clear()
        c.handle({"t": "control", "id": 8, "op": "diag"}, 0)
        self.assertNotIn(["i2cdump"], [x[:1] for x in self.run.calls])
        for argv in self.run.calls:
            self.assertFalse(argv[0].startswith("i2c"), argv)

    def test_diag_size_capped(self):
        c = self.diag_ctl()
        rnd = "".join(chr(33 + (i * 7919) % 90) + str(i) for i in range(400000))
        self.run.table["dmesg"] = lambda argv: (0, rnd)
        r = c.handle({"t": "control", "id": 8, "op": "diag"}, 0)
        self.assertTrue(r["ok"], r)
        self.assertLessEqual(len(r["gz"]), hd.DIAG_MAX_B64)

    def test_diag_disabled_by_allow(self):
        c = self.ctl("ALLOW=gpu_fan")
        r = c.handle({"t": "control", "id": 8, "op": "diag"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("disabled", r["err"])

    def test_edac_load_real_module_name(self):
        c = self.ctl()
        self.run.table["modprobe"] = self.alt_modprobe
        r = c.handle({"t": "control", "id": 6, "op": "edac_load"}, 0)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.run.calls[0], ["modprobe", "e2k_edac"])
        self.assertIn("e2k_edac", str(r.get("text")) + str(r.get("err")))

    def test_edac_load_both_names_missing(self):
        c = self.ctl()
        self.run.table["modprobe"] = lambda argv: (1, "modprobe: FATAL: Module %s not found" % argv[1])
        r = c.handle({"t": "control", "id": 6, "op": "edac_load"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("e2k_edac", r["err"])
        self.assertIn("edac_e2k", r["err"])

    def test_edac_autoload_real_module_name(self):
        self.t.rm("/sys/devices/system/edac")
        self.run.table["modprobe"] = self.alt_modprobe
        hd.edac_autoload(self.fs, self.run, hd.parse_config("EDAC_AUTOLOAD=yes"))
        self.assertIn(["modprobe", "e2k_edac"], self.run.calls)

    def test_edac_load(self):
        c = self.ctl()
        self.run.table["modprobe"] = (0, "")
        r = c.handle({"t": "control", "id": 6, "op": "edac_load"}, 0)
        self.assertTrue(r["ok"])
        self.assertEqual(self.run.calls, [["modprobe", "e2k_edac"]])

    def test_edac_load_failure_reported(self):
        c = self.ctl()
        self.run.table["modprobe"] = (1, "modprobe: FATAL: Module edac_e2k not found")
        r = c.handle({"t": "control", "id": 6, "op": "edac_load"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("not found", r["err"])

    def test_turbo(self):
        c = self.ctl()
        r = c.handle({"t": "control", "id": 8, "op": "gpu_turbo", "minutes": 10}, 0)
        self.assertTrue(r["ok"])
        self.assertEqual(self.fan.state(0)["mode"], "turbo")

    def test_bad_id_and_types(self):
        c = self.ctl()
        r = c.handle({"t": "control", "id": "x" * 500, "op": "gpu_turbo", "minutes": "ten"}, 0)
        self.assertFalse(r["ok"])
        self.assertLessEqual(len(json.dumps(r)), 300)

    def test_policy_message(self):
        c = self.ctl()
        c.policy({"t": "policy", "gpu_fan": {"mode": "manual", "duty": 35}, "turbo_left": 0}, 0)
        self.fan.tick(0, True)
        self.assertEqual(self.t.get(GPU_DEV + "/hwmon/hwmon2/pwm1"), "89")
        c.policy({"t": "policy", "gpu_fan": {"mode": "manual", "duty": 35}, "turbo_left": 120}, 10)
        self.assertEqual(self.fan.state(10)["turbo_left"], 120)

    def test_policy_respects_allow(self):
        """review: welcome/policy messages bypassed ALLOW"""
        c = self.ctl("ALLOW=os_power edac_load")
        c.policy({"t": "policy", "gpu_fan": {"mode": "manual", "duty": 60}, "turbo_left": 300}, 0)
        self.fan.tick(1, True)
        self.assertEqual(self.t.get(GPU_DEV + "/hwmon/hwmon2/pwm1_enable"), "2")
        self.assertEqual(self.fan.state(1)["mode"], "auto")
        c2 = self.ctl("ALLOW=gpu_fan")  # the duty yes, the turbo no
        c2.policy({"t": "policy", "gpu_fan": {"mode": "manual", "duty": 60}, "turbo_left": 300}, 0)
        self.fan.tick(1, True)
        self.assertEqual(self.t.get(GPU_DEV + "/hwmon/hwmon2/pwm1"), "153")

    def test_edac_autoload(self):
        self.t.rm("/sys/devices/system/edac")
        self.run.table["modprobe"] = (0, "")
        cfg = hd.parse_config("EDAC_AUTOLOAD=yes")
        hd.edac_autoload(self.fs, self.run, cfg)
        self.assertEqual(self.run.calls, [["modprobe", "e2k_edac"]])
        self.run.calls.clear()
        hd.edac_autoload(self.fs, self.run, hd.parse_config(""))
        self.assertEqual(self.run.calls, [])


# ------------------------------------------------------------------ transport
class TestStopRightAfterConnect(Base):
    def test_policy_applied_before_a_stop_is_seen(self):
        """the agent killed left manual 40 on the card; the new one connects and
        gets SIGTERM before its first loop: the fan must still go back to the driver"""
        hw = GPU_DEV + "/hwmon/hwmon2"
        self.t.put(hw + "/pwm1_enable", "1")
        self.t.put(hw + "/pwm1", "102")
        ag = hd.Agent(hd.parse_config(""), {}, self.fs, self.run)
        ag.handshake = lambda link, cand: {"policy": {"gpu_fan": {"mode": "manual", "duty": 40}, "turbo_left": 0}}
        ag.send_inventory = lambda link, force=False: None
        ag.stop = True  # the signal came during the handshake

        class Link:
            def send(self, m):
                pass

        ag.session(Link(), {"addr": "127.0.0.1", "scope": None, "port": 5564, "transport": "ipv4"})
        ag.fan.restore_auto("agent stopped")
        self.assertEqual(self.t.get(hw + "/pwm1_enable"), "2")


class TestCredentials(Base):
    def test_pair_while_running_new_key_used(self):
        """review: a re-pair while the service runs left it on the revoked key"""
        d = tempfile.mkdtemp()
        try:
            sp, cp = os.path.join(d, "secret"), os.path.join(d, "conf")
            hd.save_secret(sp, {"KEY": "aa" * 32, "FINGERPRINT": "bb" * 32, "AGENT_ID": "x"})
            open(cp, "w").write("BMC_IPV4=192.168.10.79\n")
            ag = hd.Agent(hd.load_config(cp), hd.load_secret(sp), self.fs, self.run, secret_path=sp, conf_path=cp)
            ag.revoked = True
            time.sleep(0.01)
            hd.save_secret(sp, {"KEY": "cc" * 32, "FINGERPRINT": "dd" * 32, "AGENT_ID": "x"})
            open(cp, "w").write("BMC_IPV4=10.0.0.9\n")
            os.utime(sp, (time.time() + 2, time.time() + 2))
            self.assertTrue(ag.credentials_changed())
            ag.refresh_credentials()
            self.assertEqual((ag.secret["KEY"], ag.secret["FINGERPRINT"]), ("cc" * 32, "dd" * 32))
            self.assertEqual(ag.cfg["BMC_IPV4"], "10.0.0.9")
            self.assertFalse(ag.revoked)
            self.assertFalse(ag.credentials_changed())
        finally:
            shutil.rmtree(d)


def usb_dev(t, name, vid, pid, control="auto", status="suspended"):
    d = "/sys/devices/platform/ehci/usb4/" + name
    t.put(d + "/idVendor", vid)
    t.put(d + "/idProduct", pid)
    t.put(d + "/power/control", control)
    t.put(d + "/power/runtime_status", status)
    t.link("/sys/bus/usb/devices/" + name, d)
    return d


class TestUsbHub(Base):
    """the BMC's virtual USB hub (1d6b:0107: the KVM keyboard/mouse, virtual
    media) autosuspended by the host when empty is never woken by the BMC (its
    remote wakeup doesn't work on the board): no KVM input after a BMC reboot"""

    def setUp(self):
        super().setUp()
        self.hub = usb_dev(self.t, "4-4", "1d6b", "0107")
        self.root_hub = usb_dev(self.t, "usb4", "1d6b", "0002")

    def test_autosuspend_turned_off(self):
        u = hd.UsbHub(self.fs, hd.parse_config(""))
        ev = u.tick()
        self.assertEqual(self.t.get(self.hub + "/power/control"), "on")
        self.assertEqual([e["kind"] for e in ev], ["bmc_usb_hub_on"])
        self.assertEqual(u.tick(), [], "once")
        self.assertEqual(self.t.get(self.root_hub + "/power/control"), "auto", "other USB devices untouched")

    def test_back_to_auto_fixed_again(self):
        u = hd.UsbHub(self.fs, hd.parse_config(""))
        u.tick()
        self.t.put(self.hub + "/power/control", "auto")  # re-plugged (BMC kexec): the kernel's default
        self.assertTrue(u.tick())
        self.assertEqual(self.t.get(self.hub + "/power/control"), "on")

    def test_not_in_allow(self):
        u = hd.UsbHub(self.fs, hd.parse_config("ALLOW=gpu_fan"))
        self.assertEqual(u.tick(), [])
        self.assertEqual(self.t.get(self.hub + "/power/control"), "auto")

    def test_not_a_bmc_command(self):
        fan = hd.GpuFan(self.fs)
        r = hd.Controller(hd.parse_config(""), fan, self.run).handle({"t": "control", "id": 1, "op": "usb_hub"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("not allowed", r["err"])

    def test_state_in_metrics_and_inventory(self):
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        self.assertEqual(c.metrics(0)["bmc_usb_hub"], {"present": True, "control": "auto", "status": "suspended"})
        self.assertEqual(c.inventory()["bmc_usb_hub"]["present"], True)
        self.t.rm("/sys/bus/usb/devices/4-4")
        self.assertEqual(c.metrics(1)["bmc_usb_hub"], {"present": False, "control": None, "status": None})

    def test_agent_fixes_it_without_the_bmc(self):
        """after a BMC reboot the link is down: the hub is fixed all the same"""
        ag = hd.Agent(hd.parse_config(""), {}, self.fs, self.run)
        ag.local_tick(0, link_ok=False)
        self.assertEqual(self.t.get(self.hub + "/power/control"), "on")

    def test_udev_rule(self):
        self.run.table["udevadm"] = (0, "")
        hd.hub_rule(self.fs, self.run, "install")
        rule = self.t.get("/etc/udev/rules.d/60-reimu-bmc-hub.rules")
        for part in ('SUBSYSTEM=="usb"', 'ATTR{idVendor}=="1d6b"', 'ATTR{idProduct}=="0107"', 'TEST=="power/control"',
                     'ATTR{power/control}="on"'):
            self.assertIn(part, rule)
        self.assertRegex(rule, r'ACTION=="add[|"]')
        self.assertIn(["udevadm", "control", "--reload"], self.run.calls)
        self.assertEqual(self.t.get(self.hub + "/power/control"), "on", "applied to the hub there now")
        hd.hub_rule(self.fs, self.run, "remove")
        self.assertFalse(os.path.exists(self.t.p("/etc/udev/rules.d/60-reimu-bmc-hub.rules")))

    def test_one_source_of_the_rule(self):
        """reimu-host.sh (the KVM side) uses the agent's rule, no copy of its own"""
        text = open(os.path.join(HERE, "..", "reimu-host.sh")).read()
        self.assertNotIn("ATTR{power/control}", text)
        self.assertIn("reimu-hostd.py\" hub-rule install", text)
        self.assertIn("reimu-hostd.py\" hub-rule remove", text)


class KernelFs(hd.Fs):
    """what the kernel does on a write to .../driver/unbind: the device loses
    its driver link; every unbind written down, in order"""

    def __init__(self, root, fail=()):
        super().__init__(root)
        self.unbinds, self.fail = [], set(fail)

    def write(self, path, value):
        if path.endswith("/driver/unbind"):
            if value in self.fail:
                raise OSError(16, "EBUSY")
            self.unbinds.append(value)
            os.remove(self.p(path[:-len("/unbind")]))
            return
        m = re.match(r"^/sys/bus/(i2c|platform)/drivers/([^/]+)/bind$", path)
        if m:  # the device gets its driver link back
            bus, drv = m.groups()
            base = "/sys/devices/platform/l_i2c/i2c-%s/%s" % (value.split("-")[0], value) if bus == "i2c" else "/sys/bus/platform/devices/" + value
            os.symlink(self.p("/sys/bus/%s/drivers/%s" % (bus, drv)), self.p(base + "/driver"))
            return
        super().write(path, value)


def i2c_client(t, name, driver=None):
    bus = name.split("-")[0]
    d = "/sys/devices/platform/l_i2c/i2c-%s/%s" % (bus, name)
    t.put(d + "/name", driver or "x")
    if driver:
        t.put("/sys/bus/i2c/drivers/%s/unbind" % driver, "")
        t.link(d + "/driver", "/sys/bus/i2c/drivers/" + driver)
    t.link("/sys/bus/i2c/devices/" + name, d)
    return d


def pwm_fan(t, name):
    d = "/sys/devices/platform/" + name
    t.put(d + "/modalias", "platform:pwm-fan")
    t.put("/sys/bus/platform/drivers/pwm-fan/unbind", "")
    t.link(d + "/driver", "/sys/bus/platform/drivers/pwm-fan")
    t.link("/sys/bus/platform/devices/" + name, d)
    return d


def shared_hwmon(t, client, n, chip):
    """a hwmon of an I2C client, in /sys/class/hwmon as the kernel has it"""
    h = client + "/hwmon/hwmon%d" % n
    t.put(h + "/name", chip)
    t.put(h + "/temp1_input", "47000")
    t.link(h + "/device", client)
    t.link("/sys/class/hwmon/hwmon%d" % n, h)


OWNED = ["0-004c", "0-0044", "0-0045", "0-0046", "0-0060", "1-004c", "1-002c", "1-002e", "1-0058", "1-0059"]
DRIVER = {"0-004c": "lm63", "1-004c": "lm63", "1-002c": "emc2305", "1-002e": "emc2305", "0-0060": "pmbus", "1-0058": "pmbus",
          "1-0059": "pmbus", "0-0044": "ir38064", "0-0045": "ir38064", "0-0046": "ir38064"}


class TestBusOwner(Base):
    """the BMC is the only master on the platform I2C buses the host shares:
    both polling put 0x98 in every writable register of lm96163 2-004c"""

    def setUp(self):
        super().setUp()
        self.kfs = KernelFs(self.t.root)
        for n in OWNED:
            i2c_client(self.t, n, DRIVER[n])
        pwm_fan(self.t, "pwm-fan0")
        pwm_fan(self.t, "pwm-fan1")
        self.fru = i2c_client(self.t, "3-0054", "at24")
        self.rtc = i2c_client(self.t, "3-006f", "rtc-ds1307")

    def owner(self, cfg=""):
        return hd.BusOwner(self.kfs, self.run, hd.parse_config(cfg))

    def bound(self, name):
        return os.path.lexists(self.t.p("/sys/bus/i2c/devices/%s/driver" % name))

    def test_unbound_pwm_fan_first(self):
        ev = self.owner().tick()
        self.assertEqual(self.kfs.unbinds[:2], ["pwm-fan0", "pwm-fan1"], "pwm-fan uses the lm63/emc2305 PWMs: first")
        self.assertEqual(sorted(self.kfs.unbinds[2:]), sorted(OWNED))
        self.assertFalse(any(self.bound(n) for n in OWNED))
        self.assertTrue(all(e["kind"] == "bmc_owns_i2c" for e in ev))
        self.assertEqual(len(ev), 12)
        self.assertTrue(any("0-004c" in e["text"] and "lm63" in e["text"] for e in ev))

    def test_nothing_to_do_then_silent(self):
        o = self.owner()
        o.tick()
        n = len(self.kfs.unbinds)
        self.assertEqual(o.tick(), [])
        self.assertEqual(len(self.kfs.unbinds), n)

    def test_other_clients_untouched(self):
        i2c_client(self.t, "0-0050", "at24")  # the same bus, not on the list
        self.owner().tick()
        self.assertTrue(self.bound("3-0054") and self.bound("3-006f") and self.bound("0-0050"))
        self.assertNotIn("3-0054", self.kfs.unbinds)

    def test_not_in_allow(self):
        self.t.put("/proc/4242/comm", "pwmd")
        self.assertEqual(self.owner("ALLOW=gpu_fan usb_hub").tick(), [])
        self.assertEqual(self.kfs.unbinds, [])
        self.assertEqual(self.run.calls, [])

    def test_not_a_bmc_command(self):
        r = hd.Controller(hd.parse_config(""), hd.GpuFan(self.fs), self.run).handle({"t": "control", "id": 1, "op": "bmc_owns_i2c"}, 0)
        self.assertFalse(r["ok"])
        self.assertIn("not allowed", r["err"])

    def test_pwmd_stopped(self):
        self.t.put("/proc/4242/comm", "pwmd")
        self.t.put("/proc/1/comm", "systemd")
        self.run.table["systemctl"] = (0, "")
        ev = self.owner().tick()
        self.assertIn(["systemctl", "stop", "pwmd"], self.run.calls)
        self.assertTrue(any("pwmd" in e["text"] for e in ev))

    def test_pwmd_not_stopping_is_killed_and_told_once(self):
        self.t.put("/proc/4242/comm", "pwmd")
        self.run.table["systemctl"] = (1, "Failed to stop")
        self.run.table["pkill"] = (0, "")
        o = self.owner()
        ev = o.tick()
        self.assertIn(["pkill", "-x", "pwmd"], self.run.calls)
        self.assertEqual(len([e for e in ev if "pwmd" in e["text"]]), 1)
        self.assertEqual([e for e in o.tick() if "pwmd" in e["text"]], [], "still there: no event flood")

    def test_no_pwmd_no_command(self):
        self.owner().tick()
        self.assertEqual(self.run.calls, [])

    def test_host_without_the_devices(self):
        self.t.rm("/sys/bus/i2c")
        self.t.rm("/sys/bus/platform/devices")
        self.assertEqual(self.owner().tick(), [])
        st = hd.bus_owner_state(self.fs, hd.parse_config(""))
        self.assertEqual((st["clean"], st["found"]), (True, []))

    def test_unbind_failure_retried_logged_once(self):
        self.kfs.fail = {"0-004c"}
        msgs = []
        hd.set_logger(msgs.append)
        try:
            o = self.owner()
            o.tick()
            o.tick()
            self.assertEqual(len([m for m in msgs if "0-004c" in m]), 1)
            self.assertTrue(self.bound("0-004c"))
            self.kfs.fail = set()
            ev = o.tick()
            self.assertFalse(self.bound("0-004c"), "tried again")
            self.assertEqual(len(ev), 1)
        finally:
            hd.set_logger(None)

    def test_state_in_inventory_and_metrics(self):
        self.t.put("/proc/4242/comm", "pwmd")
        c = hd.Collector(self.fs, self.run, hd.parse_config(""))
        st = c.metrics(0)["i2c_owner"]
        self.assertFalse(st["clean"])
        self.assertTrue(st["enforced"])
        for x in ("pwm-fan0", "0-004c (lm63)", "1-002e (emc2305)", "pwmd"):
            self.assertIn(x, st["found"])
        self.assertEqual(c.inventory()["i2c_owner"]["clean"], False)
        self.t.rm("/proc/4242")
        self.owner().tick()
        st = c.metrics(1)["i2c_owner"]
        self.assertEqual((st["clean"], st["found"]), (True, []))
        self.assertFalse(hd.bus_owner_state(self.fs, hd.parse_config("ALLOW=gpu_fan"))["enforced"])

    def test_agent_tick_with_the_link_down(self):
        ag = hd.Agent(hd.parse_config(""), {}, self.kfs, self.run)
        ev = ag.local_tick(0, False)
        self.assertEqual(len(self.kfs.unbinds), 12)
        self.assertTrue(any(e["kind"] == "bmc_owns_i2c" for e in ev))

    def test_bmc_gone_the_buses_given_back(self):
        """bug 171: the BMC down or back on its stock firmware (it doesn't drive
        the 4E8CB-MSWTX's fans): after BUS_RELEASE_SEC without it, the host's OS
        drives them again; the BMC back: its buses again"""
        self.t.put(self.STATE, "pwmd=enabled")
        self.t.put("/proc/1/comm", "systemd")
        self.run.table["systemctl"] = (0, "")
        self.run.table["modprobe"] = (0, "")
        o = self.owner("BUS_RELEASE_SEC=180")
        o.tick(0, True)
        self.assertEqual(len(self.kfs.unbinds), 12)
        self.run.calls.clear()
        self.assertEqual([e for e in o.tick(100, False) if e["kind"] == "bmc_owns_i2c_released"], [], "a BMC reboot: kept a while")
        ev = o.tick(181, False)
        self.assertTrue(any(e["kind"] == "bmc_owns_i2c_released" for e in ev), ev)
        for m in ("lm63", "emc2305", "pwm_fan", "pmbus", "ir38064"):
            self.assertIn(["modprobe", "-i", m], self.run.calls, "past the agent's install /bin/true")
        self.assertIn(["systemctl", "start", "pwmd"], self.run.calls, "pwmd was enabled: started")
        self.assertTrue(self.bound("0-004c") and self.bound("1-002c"), "the clients it unbound bound again")
        self.t.put("/proc/4242/comm", "pwmd")
        self.run.calls.clear()
        n = len(self.kfs.unbinds)
        self.assertEqual(o.tick(190, False), [], "released: nothing stopped, nothing unbound")
        self.assertEqual((len(self.kfs.unbinds), self.run.calls), (n, []))
        ev = o.tick(200, True)
        self.assertIn(["systemctl", "stop", "pwmd"], self.run.calls, "the BMC back: pwmd stopped again")
        self.assertFalse(self.bound("0-004c"), "and the clients unbound again")

    def test_bmc_gone_pwmd_was_off(self):
        self.t.put(self.STATE, "pwmd=disabled")
        self.run.table["modprobe"] = (0, "")
        o = self.owner("BUS_RELEASE_SEC=60")
        o.tick(0, True)
        o.tick(61, False)
        self.assertFalse([c for c in self.run.calls if "pwmd" in c], "pwmd off before the agent: left off")

    def test_metrics_do_not_read_the_shared_buses(self):
        d = "/sys/devices/platform/l_i2c/i2c-"
        shared_hwmon(self.t, d + "0/0-004c", 10, "lm63")
        shared_hwmon(self.t, d + "1/1-0058", 11, "pmbus")
        shared_hwmon(self.t, d + "3/3-006f", 12, "rtc")
        chips = {x["chip"] for x in hd.Collector(self.fs, self.run, hd.parse_config("")).temps()}
        self.assertNotIn("lm63", chips)
        self.assertNotIn("pmbus", chips)
        self.assertIn("rtc", chips, "i2c-3 is the host's")
        self.assertIn("amdgpu", chips)
        self.assertIn("nvme", chips)

    # ---- bus-owner install|remove
    CONF = "/etc/modprobe.d/reimu-bmc-owns-i2c.conf"
    STATE = "/etc/reimu-hostd/bus-owner.state"

    def systemd(self, was):
        calls = self.run.table
        calls["systemctl"] = lambda argv: (0 if was == "enabled" else 1, was + "\n") if argv[1] == "is-enabled" else (0, "")
        calls["chkconfig"] = (0, "")

    def test_install_and_remove_enabled(self):
        self.systemd("enabled")
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        conf = self.t.get(self.CONF)
        for m in ("lm63", "emc2305", "pwm_fan", "pmbus", "ir38064"):
            self.assertIn("blacklist %s\n" % m, conf + "\n")
            self.assertIn("install %s /bin/true\n" % m, conf + "\n")
        self.assertIn(["systemctl", "disable", "--now", "pwmd"], self.run.calls)
        self.assertEqual(self.t.get(self.STATE), "pwmd=enabled")
        self.assertEqual(len(self.kfs.unbinds), 12, "at once, too")
        # again (an update), pwmd now disabled: the original state is kept
        self.systemd("disabled")
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        self.assertEqual(self.t.get(self.STATE), "pwmd=enabled")
        n = len(self.kfs.unbinds)
        self.run.calls.clear()
        hd.bus_owner(self.kfs, self.run, "remove", hd.parse_config(""))
        self.assertFalse(os.path.exists(self.t.p(self.CONF)))
        self.assertFalse(os.path.exists(self.t.p(self.STATE)))
        self.assertIn(["systemctl", "enable", "--now", "pwmd"], self.run.calls)
        self.assertEqual(len(self.kfs.unbinds), n, "remove unbinds nothing")

    def test_remove_leaves_pwmd_off_when_it_was_off(self):
        self.systemd("disabled")
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        self.assertEqual(self.t.get(self.STATE), "pwmd=disabled")
        self.run.calls.clear()
        hd.bus_owner(self.kfs, self.run, "remove", hd.parse_config(""))
        self.assertFalse([c for c in self.run.calls if "enable" in c])

    def test_install_no_pwmd(self):
        self.run.table["systemctl"] = (1, "Failed to get unit file state for pwmd.service: No such file or directory\n")
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        self.assertEqual(self.t.get(self.STATE), "pwmd=absent")
        self.assertFalse([c for c in self.run.calls if "disable" in c])
        self.assertTrue(os.path.exists(self.t.p(self.CONF)))

    def test_install_init_script_service(self):
        """a SysV script systemd only generates a unit for: chkconfig has the state"""
        self.systemd("generated")
        self.run.table["chkconfig"] = (0, "")
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        self.assertEqual(self.t.get(self.STATE), "pwmd=generated")
        self.assertIn(["chkconfig", "pwmd", "off"], self.run.calls)
        self.assertIn(["systemctl", "stop", "pwmd"], self.run.calls)
        self.run.calls.clear()
        hd.bus_owner(self.kfs, self.run, "remove", hd.parse_config(""))
        self.assertIn(["chkconfig", "pwmd", "on"], self.run.calls)
        self.assertIn(["systemctl", "start", "pwmd"], self.run.calls)

    def test_install_not_in_allow(self):
        hd.bus_owner(self.kfs, self.run, "install", hd.parse_config("ALLOW=gpu_fan"))
        self.assertFalse(os.path.exists(self.t.p(self.CONF)))
        self.assertEqual(self.kfs.unbinds, [])
        self.assertEqual(self.run.calls, [])

    def test_initramfs_check(self):
        import gzip
        self.t.put("/proc/sys/kernel/osrelease", "6.1.0-e8c2")
        os.makedirs(self.t.p("/boot"))
        with open(self.t.p("/boot/initrd-6.1.0-e8c2.img"), "wb") as f:
            f.write(gzip.compress(b"\0" * 100 + b"lib/modules/6.1.0-e8c2/kernel/drivers/hwmon/lm63.ko.xz\0" + b"ext4.ko\0"))
        r = hd.initramfs_check(self.fs)
        self.assertEqual(r["found"], ["lm63"])
        self.assertIn("initrd-6.1.0-e8c2.img", r["file"])
        with open(self.t.p("/boot/initrd-6.1.0-e8c2.img"), "wb") as f:
            f.write(gzip.compress(b"ext4.ko\0"))
        self.assertEqual(hd.initramfs_check(self.fs)["found"], [])
        with open(self.t.p("/boot/initrd-6.1.0-e8c2.img"), "wb") as f:
            f.write(b"\x28\xb5\x2f\xfd not readable here")  # zstd
        self.assertIsNone(hd.initramfs_check(self.fs)["found"], "unknown, not clean")
        self.t.rm("/boot/initrd-6.1.0-e8c2.img")
        self.assertIsNone(hd.initramfs_check(self.fs)["file"])

    def test_install_says_what_to_do_about_the_initramfs(self):
        import gzip
        self.t.put("/proc/sys/kernel/osrelease", "6.1.0-e8c2")
        os.makedirs(self.t.p("/boot"))
        with open(self.t.p("/boot/initrd-6.1.0-e8c2.img"), "wb") as f:
            f.write(gzip.compress(b"kernel/drivers/hwmon/pmbus/ir38064.ko\0"))
        msgs = []
        hd.set_logger(msgs.append)
        try:
            hd.bus_owner(self.kfs, self.run, "install", hd.parse_config(""))
        finally:
            hd.set_logger(None)
        text = "\n".join(msgs)
        self.assertIn("ir38064", text)
        self.assertIn("make-initrd", text)


# ------------------------------------------------------------------ SysV init
class SysvBase(Base):
    def setUp(self):
        super().setUp()
        self._was = os.environ.get("REIMU_INIT")
        os.environ["REIMU_INIT"] = "sysv"
        hd.BusOwner.SETTLE = 0
        self.cfg = hd.parse_config("")
        self.logged = []
        hd._logger = self.logged.append

    def tearDown(self):
        hd._logger = None
        if self._was is None:
            del os.environ["REIMU_INIT"]
        else:
            os.environ["REIMU_INIT"] = self._was
        super().tearDown()

    def pwmd_script(self, level="/etc/rc3.d", prio="S20"):
        self.t.put("/etc/init.d/pwmd", "#!/bin/sh\n")
        if level:
            os.makedirs(self.t.p(level), exist_ok=True)
            os.symlink("../init.d/pwmd", self.t.p("%s/%spwmd" % (level, prio)))

    def owner(self):
        return hd.BusOwner(self.fs, self.run, self.cfg)

    def errors(self):
        return [x for x in self.logged if x.startswith("ERROR")]


class TestInitChoice(SysvBase):
    def test_detect(self):
        have = lambda n: "/bin/" + n
        none = lambda n: None
        self.assertEqual(hd.detect_init(self.fs, which=have), "sysv", "no /run/systemd/system")
        os.makedirs(self.t.p("/run/systemd/system"))
        self.assertEqual(hd.detect_init(self.fs, which=have), "systemd")
        self.assertEqual(hd.detect_init(self.fs, which=none), "sysv", "no systemctl")

    def test_environment_and_test_trees(self):
        self.assertEqual(hd.init_system(self.fs), "sysv")
        del os.environ["REIMU_INIT"]
        self.assertEqual(hd.init_system(self.fs), "systemd", "a test tree says nothing: as the installer's REIMU_ROOT")
        os.environ["REIMU_INIT"] = "sysv"

    def test_stop_by_script_then_service(self):
        self.pwmd_script()
        self.run.table["/etc/init.d/pwmd"] = (0, "")
        self.assertEqual(hd.Init(self.fs, self.run).ctl("stop", "pwmd")[0], 0)
        self.assertEqual(self.run.calls, [["/etc/init.d/pwmd", "stop"]])
        self.run.calls.clear()
        self.run.table["service"] = (0, "")
        del self.run.table["/etc/init.d/pwmd"]
        self.assertEqual(hd.Init(self.fs, self.run).ctl("stop", "pwmd")[0], 0)
        self.assertEqual(self.run.calls, [["/etc/init.d/pwmd", "stop"], ["service", "pwmd", "stop"]])

    def test_rc_d_init_d(self):
        self.t.put("/etc/rc.d/init.d/pwmd", "#!/bin/sh\n")
        self.run.table["/etc/rc.d/init.d/pwmd"] = (0, "")
        self.assertEqual(hd.Init(self.fs, self.run).ctl("stop", "pwmd")[0], 0)

    def test_no_commands_at_all_do_not_raise(self):
        self.assertEqual(hd.Init(self.fs, self.run).ctl("stop", "pwmd")[0], 127)
        self.assertEqual(hd.run_cmd(["no-such-command-here"])[0], 127)
        self.assertEqual(hd.run_cmd(["/etc/init.d/no-such-script", "stop"])[0], 127)

    def test_systemd_argv_unchanged(self):
        os.environ["REIMU_INIT"] = "systemd"
        self.run.table["systemctl"] = (0, "")
        i = hd.Init(self.fs, self.run)
        i.ctl("stop", "pwmd")
        i.disable_now("pwmd")
        i.enable_now("pwmd")
        self.assertEqual(self.run.calls, [["systemctl", "stop", "pwmd"], ["systemctl", "disable", "--now", "pwmd"],
                                          ["systemctl", "enable", "--now", "pwmd"]])

    def test_state(self):
        i = hd.Init(self.fs, self.run)
        self.assertEqual(i.state("pwmd"), "absent")
        self.pwmd_script(level=None)
        self.assertEqual(i.state("pwmd"), "disabled")
        os.makedirs(self.t.p("/etc/rc3.d"))
        os.symlink("../init.d/pwmd", self.t.p("/etc/rc3.d/K20pwmd"))
        self.assertEqual(i.state("pwmd"), "disabled")
        os.symlink("../init.d/pwmd", self.t.p("/etc/rc3.d/S20pwmd"))
        self.assertEqual(i.state("pwmd"), "enabled")
        self.assertEqual(i.state("wmd"), "absent", "the exact name")

    def test_state_rc_d(self):
        self.t.put("/etc/rc.d/init.d/pwmd", "#!/bin/sh\n")
        os.makedirs(self.t.p("/etc/rc.d/rc5.d"))
        os.symlink("../init.d/pwmd", self.t.p("/etc/rc.d/rc5.d/S20pwmd"))
        self.assertEqual(hd.Init(self.fs, self.run).state("pwmd"), "enabled")

    def test_disable_each_tool(self):
        self.pwmd_script(level=None)
        for tool, argv in (("update-rc.d", ["update-rc.d", "pwmd", "disable"]), ("chkconfig", ["chkconfig", "pwmd", "off"]),
                           ("insserv", ["insserv", "-r", "pwmd"])):
            with self.subTest(tool):
                self.run.calls.clear()
                self.run.table = {tool: (0, "")}
                self.assertTrue(hd.Init(self.fs, self.run).disable("pwmd"))
                self.assertIn(argv, self.run.calls)

    def test_enable_each_tool(self):
        for tool, argvs in (("update-rc.d", [["update-rc.d", "x", "defaults"], ["update-rc.d", "x", "enable"]]),
                            ("chkconfig", [["chkconfig", "--add", "x"], ["chkconfig", "x", "on"]]),
                            ("insserv", [["insserv", "x"]])):
            with self.subTest(tool):
                self.run.calls.clear()
                self.run.table = {tool: (0, "")}
                self.assertTrue(hd.Init(self.fs, self.run).enable("x"))
                for a in argvs:
                    self.assertIn(a, self.run.calls)

    def test_disable_enable_by_links(self):
        self.pwmd_script()
        i = hd.Init(self.fs, self.run)
        self.assertTrue(i.disable("pwmd"))
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["K20pwmd"])
        self.assertEqual(i.state("pwmd"), "disabled")
        self.assertTrue(i.enable("pwmd"))
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["S20pwmd"], "as it was")

    def test_enable_new_links(self):
        self.pwmd_script(level=None)
        for d in ("rc3.d", "rc5.d"):
            os.makedirs(self.t.p("/etc/" + d))
        self.assertTrue(hd.Init(self.fs, self.run).enable("pwmd"))
        self.assertEqual(os.readlink(self.t.p("/etc/rc5.d/S99pwmd")), "/etc/init.d/pwmd")

    def test_tool_said_yes_but_links_remain(self):
        self.pwmd_script()
        self.run.table["chkconfig"] = (0, "")
        self.assertTrue(hd.Init(self.fs, self.run).disable("pwmd"))
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["K20pwmd"])

    def test_cant_disable(self):
        self.pwmd_script(level=None)  # a script, and neither tool nor rc directory
        self.assertFalse(hd.Init(self.fs, self.run).disable("pwmd"))

    def test_os_power_shutdown(self):
        self.run.table["shutdown"] = (0, "")
        c = hd.Controller(self.cfg, hd.GpuFan(self.fs), self.run)
        self.assertTrue(c.op_os_power({"action": "poweroff"}, 0)[0])
        self.assertTrue(c.op_os_power({"action": "reboot"}, 0)[0])
        self.assertEqual(self.run.calls, [["shutdown", "-h", "now"], ["shutdown", "-r", "now"]])

    def test_os_power_no_shutdown(self):
        self.run.table["poweroff"] = (0, "")
        c = hd.Controller(self.cfg, hd.GpuFan(self.fs), self.run)
        ok, text = c.op_os_power({"action": "poweroff"}, 0)
        self.assertTrue(ok)
        self.assertIn(["poweroff"], self.run.calls)
        self.assertIn("poweroff", text)

    def test_os_power_nothing_there_does_not_raise(self):
        c = hd.Controller(self.cfg, hd.GpuFan(self.fs), self.run)
        self.assertFalse(c.op_os_power({"action": "reboot"}, 0)[0])

    def test_install_service(self):
        here = tempfile.mkdtemp(prefix="here-")
        self.addCleanup(shutil.rmtree, here)
        open(os.path.join(here, "reimu-hostd.init"), "w").write("#!/bin/sh\n")
        os.makedirs(self.t.p("/etc/rc3.d"))
        hd.install_service(self.fs, self.run, here)
        s = self.t.p("/etc/init.d/reimu-hostd")
        self.assertTrue(os.access(s, os.X_OK))
        self.assertIn(["/etc/init.d/reimu-hostd", "restart"], self.run.calls)
        self.assertTrue(os.path.lexists(self.t.p("/etc/rc3.d/S99reimu-hostd")))
        hd.remove_service(self.fs, self.run)
        self.assertFalse(os.path.exists(s))
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), [])

    def test_systemd_install_service_argv(self):
        os.environ["REIMU_INIT"] = "systemd"
        self.run.table["systemctl"] = (0, "")
        here = tempfile.mkdtemp(prefix="here-")
        self.addCleanup(shutil.rmtree, here)
        open(os.path.join(here, "reimu-hostd.service"), "w").write("[Unit]\n")
        hd.install_service(self.fs, self.run, here)
        self.assertTrue(os.path.exists(self.t.p(hd.UNIT)))
        self.assertEqual(self.run.calls, [["systemctl", "daemon-reload"], ["systemctl", "enable", "reimu-hostd.service"],
                                          ["systemctl", "restart", "reimu-hostd.service"]])

    def test_status_without_systemctl_does_not_raise(self):
        self.t.put("/etc/init.d/reimu-hostd", "#!/bin/sh\n")
        self.assertEqual(hd.Init(self.fs, self.run).status("reimu-hostd")[0], 127)


class TestPwmdSysv(SysvBase):
    def running(self):
        self.t.put("/proc/4242/comm", "pwmd")

    # installed unpaired, paired later: the first bus_owner run is the agent's
    def test_boot_check_writes_down_what_it_disables(self):
        self.pwmd_script()
        self.owner().tick()
        self.assertEqual(self.t.get(hd.BUS_STATE), "pwmd=enabled")
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["K20pwmd"])
        self.assertTrue(hd.bus_owner(self.fs, self.run, "remove", self.cfg))
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["S20pwmd"], "--uninstall gives it back")
        self.assertFalse(os.path.exists(self.t.p(hd.BUS_STATE)))

    def test_boot_check_keeps_what_was_written_down(self):
        self.pwmd_script()
        self.t.put(hd.BUS_STATE, "pwmd=disabled")  # the admin enabled it after our install
        self.owner().tick()
        self.assertEqual(self.t.get(hd.BUS_STATE), "pwmd=disabled")

    def test_boot_check_disables_even_if_it_cant_write_down(self):
        self.pwmd_script()
        self.t.put("/etc/reimu-hostd", "a file where the directory should be")
        self.owner().tick()
        self.assertEqual(os.listdir(self.t.p("/etc/rc3.d")), ["K20pwmd"], "one I2C master first")
        self.assertTrue(self.errors(), self.logged)

    def test_boot_check_and_install_write_the_same(self):
        self.pwmd_script()
        self.owner().tick()
        at_boot = open(self.t.p(hd.BUS_STATE)).read()
        os.remove(self.t.p(hd.BUS_STATE))
        os.rename(self.t.p("/etc/rc3.d/K20pwmd"), self.t.p("/etc/rc3.d/S20pwmd"))
        hd.bus_owner(self.fs, self.run, "install", self.cfg)
        self.assertEqual(open(self.t.p(hd.BUS_STATE)).read(), at_boot)

    def test_stopped_by_its_script(self):
        self.pwmd_script()
        self.running()
        self.run.table["/etc/init.d/pwmd"] = (0, "")
        ev = self.owner().tick()
        self.assertIn(["/etc/init.d/pwmd", "stop"], self.run.calls)
        self.assertNotIn(["pkill", "-x", "pwmd"], self.run.calls)
        self.assertTrue(any("pwmd stopped" in e["text"] for e in ev))
        self.assertEqual(self.errors(), [])

    def test_not_stoppable_error_and_reported(self):
        self.pwmd_script(level=None)
        self.running()
        self.run.table["/etc/init.d/pwmd"] = (1, "boom")
        o = self.owner()
        ev = [e for e in o.tick() if "pwmd" in e["text"]]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["kind"], "bmc_owns_i2c_failed")
        self.assertIn("NOT", ev[0]["text"])
        self.assertTrue(self.errors(), self.logged)
        st = hd.bus_owner_state(self.fs, self.cfg)
        self.assertFalse(st["clean"])
        self.assertTrue(any("NOT stopped" in x for x in st["found"]), st)
        self.assertEqual([e for e in o.tick() if "pwmd" in e["text"]], [], "no flood")
        self.assertEqual(len(self.errors()), 1)

    def test_gone_later_is_told_and_clears(self):
        self.pwmd_script(level=None)
        self.running()
        o = self.owner()
        o.tick()
        os.remove(self.t.p("/proc/4242/comm"))
        ev = o.tick()
        self.assertTrue(any("pwmd" in e["text"] and e["kind"] == "bmc_owns_i2c" for e in ev), ev)
        self.assertEqual(hd.bus_owner_state(self.fs, self.cfg)["found"][:0], [])
        self.assertNotIn("pwmd", " ".join(hd.bus_owner_state(self.fs, self.cfg)["found"]))

    def test_commands_said_yes_but_it_stays(self):
        self.pwmd_script(level=None)
        self.running()
        self.run.table["/etc/init.d/pwmd"] = (0, "")
        o = self.owner()
        o.tick()
        o.tick()
        self.assertEqual(self.errors(), [])
        ev = o.tick()
        self.assertTrue(any(e["kind"] == "bmc_owns_i2c_failed" for e in ev), ev)
        self.assertTrue(self.errors())

    def test_process_without_service_killed_by_name_and_said(self):
        self.running()
        self.run.table["pkill"] = (0, "")
        ev = self.owner().tick()
        self.assertIn(["pkill", "-x", "pwmd"], self.run.calls)
        t = " ".join(e["text"] for e in ev)
        self.assertIn("no service", t)
        self.assertEqual(self.errors(), [])

    def test_no_pkill_kill_by_pid_of_exact_comm(self):
        self.running()
        self.t.put("/proc/4243/comm", "pwmd2")
        self.run.table["kill"] = (0, "")
        self.owner().tick()
        self.assertIn(["kill", "4242"], self.run.calls)
        self.assertEqual(self.errors(), [])

    def test_nothing_can_kill_it(self):
        self.running()
        ev = self.owner().tick()
        self.assertTrue(any(e["kind"] == "bmc_owns_i2c_failed" for e in ev))
        self.assertTrue(self.errors())

    def test_other_processes_left_alone(self):
        self.t.put("/proc/4243/comm", "pwmd2")
        self.assertEqual(self.owner().tick(), [])
        self.assertEqual(self.run.calls, [])

    def test_systemd_stop_failing_too_is_an_error(self):
        os.environ["REIMU_INIT"] = "systemd"
        self.running()
        self.run.table["systemctl"] = (1, "nope")
        self.run.table["pkill"] = (1, "")
        ev = self.owner().tick()
        self.assertTrue(any(e["kind"] == "bmc_owns_i2c_failed" for e in ev), ev)
        self.assertTrue(self.errors())

    def test_install_disables_and_remove_gives_back(self):
        self.pwmd_script()
        self.assertTrue(hd.bus_owner(self.fs, self.run, "install", self.cfg))
        self.assertEqual(self.t.get(hd.BUS_STATE), "pwmd=enabled")
        self.assertEqual(hd.Init(self.fs, self.run).state("pwmd"), "disabled")
        self.assertIn(["/etc/init.d/pwmd", "stop"], self.run.calls)
        self.run.calls.clear()
        hd.bus_owner(self.fs, self.run, "remove", self.cfg)
        self.assertEqual(hd.Init(self.fs, self.run).state("pwmd"), "enabled")
        self.assertIn(["/etc/init.d/pwmd", "start"], self.run.calls)

    def test_remove_leaves_it_off_when_it_was_off(self):
        self.pwmd_script(level=None)
        hd.bus_owner(self.fs, self.run, "install", self.cfg)
        self.assertEqual(self.t.get(hd.BUS_STATE), "pwmd=disabled")
        self.run.calls.clear()
        hd.bus_owner(self.fs, self.run, "remove", self.cfg)
        self.assertEqual(self.run.calls, [])

    def test_install_cant_disable_says_so(self):
        # enabled by a link in a level the tools below can't touch: S in rc3.d,
        # which can't be renamed
        self.pwmd_script()
        real = os.rename
        def no(a, b):
            if "pwmd" in a and "rc3.d" in a:
                raise OSError("read-only")
            return real(a, b)
        hd.os.rename = no
        try:
            self.assertFalse(hd.bus_owner(self.fs, self.run, "install", self.cfg))
        finally:
            hd.os.rename = real
        self.assertTrue(self.errors(), self.logged)

    def test_install_cant_stop_says_so(self):
        self.pwmd_script(level=None)
        self.running()
        self.assertFalse(hd.bus_owner(self.fs, self.run, "install", self.cfg))
        self.assertTrue(self.errors())

    def test_agent_first_tick_finds_it_enabled_at_boot(self):
        self.pwmd_script()
        real = os.rename
        def no(a, b):
            if "pwmd" in a and "rc3.d" in a:
                raise OSError("read-only")
            return real(a, b)
        hd.os.rename = no
        try:
            o = self.owner()
            ev = o.tick()
            self.assertTrue(any(e["kind"] == "bmc_owns_i2c_failed" and "boot" in e["text"] for e in ev), ev)
            self.assertTrue(any("boot" in x for x in hd.bus_owner_state(self.fs, self.cfg)["found"]))
            self.assertEqual(o.tick(), [], "once")
        finally:
            hd.os.rename = real

    def test_agent_first_tick_disables_when_it_can(self):
        self.pwmd_script()
        self.assertEqual(self.owner().tick(), [])
        self.assertEqual(hd.Init(self.fs, self.run).state("pwmd"), "disabled")

    def test_journal_gets_the_priority_only_under_systemd(self):
        hd.log_error("x")
        self.assertEqual(self.logged[-1], "ERROR: x")
        os.environ["JOURNAL_STREAM"] = "1:2"
        try:
            hd.log_error("y")
            self.assertEqual(self.logged[-1], "<3>ERROR: y")
        finally:
            del os.environ["JOURNAL_STREAM"]


class TestOldSystems(SysvBase):
    def test_python_36_syntax(self):
        import ast
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reimu-hostd.py"), encoding="utf-8").read()
        ast.parse(src, feature_version=(3, 6))

    def test_diag_on_python_36_gzip(self):
        """gzip.compress has mtime= only from 3.8"""
        real = gzip.compress
        hd.gzip.compress = lambda data, compresslevel=9: real(data, compresslevel)
        try:
            c = hd.Controller(hd.parse_config("ALLOW=diag"), hd.GpuFan(self.fs), self.run, hd.Collector(self.fs, self.run, self.cfg))
            r = c.handle({"t": "control", "id": 1, "op": "diag"}, 0)
        finally:
            hd.gzip.compress = real
        self.assertTrue(r["ok"], r)
        self.assertIn("inventory", json.loads(gzip.decompress(base64.b64decode(r["gz"])).decode()))

    def test_hub_rule_failing_is_one_line(self):
        self.t.put("/etc/udev", "a file, not a directory")
        env = dict(os.environ, REIMU_HOSTD_ROOT=self.t.root)
        r = subprocess.run([sys.executable, hd.__file__, "hub-rule", "install"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertNotIn(b"Traceback", r.stdout)


class TestTransport(Base):
    def test_link_local_from_mac(self):
        self.assertEqual(hd.ll_from_mac("98:a7:b0:12:34:7e"), "fe80::9aa7:b0ff:fe12:347e")
        self.assertEqual(hd.ll_from_mac("00:00:00:00:00:00"), "fe80::200:ff:fe00:0")
        self.assertIsNone(hd.ll_from_mac("zz"))

    def test_candidates_link_local_first(self):
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79\nBMC_PORT=5564")
        c = hd.candidates(cfg, self.fs, [])
        self.assertEqual([(x["addr"], x["scope"], x["transport"]) for x in c],
                         [("fe80::9aa7:b0ff:fe12:347e", "enp1s1f1", "ipv6-ll"), ("192.168.10.79", None, "ipv4")])
        self.assertTrue(all(x["port"] == 5564 for x in c))

    def test_candidates_down_interface_skipped_but_listed_iface_kept(self):
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nIFACES=enp1s1f0 enp1s1f1")
        c = hd.candidates(cfg, self.fs, [])
        self.assertEqual([x["scope"] for x in c], ["enp1s1f1"])

    def test_candidates_discovered_and_last_good_first(self):
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79")
        disc = [{"addr": "fe80::1234", "scope": "enp1s1f1"}]
        c = hd.candidates(cfg, self.fs, disc, last={"addr": "192.168.10.79", "scope": None})
        self.assertEqual([x["addr"] for x in c], ["fe80::9aa7:b0ff:fe12:347e", "fe80::1234", "192.168.10.79"])

    def test_candidates_explicit_address(self):
        cfg = hd.parse_config("BMC=127.0.0.1:3364")
        c = hd.candidates(cfg, self.fs, [])
        self.assertEqual([(x["addr"], x["port"], x["transport"]) for x in c], [("127.0.0.1", 3364, "ipv4")])

    def test_connect_first_falls_back_to_ipv4(self):
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79")
        tried = []

        def conn(c):
            tried.append(c["transport"])
            if c["transport"] == "ipv6-ll":
                raise OSError("no route")
            return "sock"

        s, c = hd.connect_first(hd.candidates(cfg, self.fs, []), conn)
        self.assertEqual((s, c["transport"], tried), ("sock", "ipv4", ["ipv6-ll", "ipv4"]))

    def test_ipv4_disappears_stays_on_link_local(self):
        """the cable unplugged: no DHCP, the IPv4 address gone; link-local works"""
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79")

        def conn(c):
            if c["transport"] == "ipv4":
                raise OSError("network unreachable")
            return "ll"

        s, c = hd.connect_first(hd.candidates(cfg, self.fs, [], last={"addr": "192.168.10.79", "scope": None}), conn)
        self.assertEqual((s, c["transport"], c["scope"]), ("ll", "ipv6-ll", "enp1s1f1"))

    def test_nothing_reachable(self):
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e")

        def conn(c):
            raise OSError("x")

        self.assertEqual(hd.connect_first(hd.candidates(cfg, self.fs, []), conn), (None, None))

    def test_backoff(self):
        b = hd.Backoff(1, 60)
        self.assertEqual([b.next() for _ in range(8)], [1, 2, 4, 8, 16, 32, 60, 60])
        b.reset()
        self.assertEqual(b.next(), 1)

    def test_discovery_reply_parse(self):
        self.assertEqual(hd.parse_discovery(b"REIMU-HOSTLINK 1 5564 ab12cd"), {"port": 5564, "fp": "ab12cd"})
        self.assertIsNone(hd.parse_discovery(b"garbage"))
        self.assertIsNone(hd.parse_discovery(b"REIMU-HOSTLINK 2 5564 ab"))


import unittest.mock


# ------------------------------------------------------------------ the BMC's USB network (CDC-NCM)
USBNET = "enx9aa7b012347e"
USBNET_DEV = "/sys/devices/platform/ehci/usb4/4-4/4-4.5"


def bmc_usb_net(t, name=USBNET, state="up", product="REIMU BMC network", driver="cdc_ncm", up=True):
    """the BMC's USB network gadget as the host sees it: a USB device behind
    the BMC's hub (product string), its interface bound to cdc_ncm, the netdev"""
    t.put(USBNET_DEV + "/idVendor", "1d6b")
    t.put(USBNET_DEV + "/idProduct", "0104")
    t.put(USBNET_DEV + "/manufacturer", "OpenBMC")
    t.put(USBNET_DEV + "/product", product)
    intf = USBNET_DEV + "/4-4.5:1.0"
    t.put(intf + "/bInterfaceClass", "02")
    t.put("/sys/bus/usb/drivers/%s/uevent" % driver, "")
    t.link(intf + "/driver", "/sys/bus/usb/drivers/" + driver)
    n = intf + "/net/" + name
    t.put(n + "/address", "9a:a7:b0:12:34:7e")
    t.put(n + "/operstate", state)
    t.put(n + "/carrier", "1" if state == "up" else "0")
    t.put(n + "/flags", "0x1003" if up else "0x1002")
    t.put(n + "/speed", "-1")
    t.put(n + "/mtu", "1500")
    t.put(n + "/type", "1")
    t.link(n + "/device", intf)
    t.link("/sys/class/net/" + name, n)
    return n


ROUTE_HDR = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"


def routes(t, *rows):
    """/proc/net/route: (iface, gateway dotted, metric) default routes"""
    import socket as _s, struct as _st
    txt = ROUTE_HDR
    for i, gw, metric in rows:
        g = "%08X" % _st.unpack("<I", _s.inet_aton(gw))[0]
        txt += "%s\t00000000\t%s\t0003\t0\t0\t%d\t00000000\t0\t0\t0\n" % (i, g, metric)
    t.put("/proc/net/route", txt)


class TestUsbNet(Base):
    """reimu-usbnet on the BMC: an NCM network gadget on its USB hub, a link
    to the host that doesn't go out through the switch"""

    def test_the_bmcs_usb_interface_recognised(self):
        bmc_usb_net(self.t)
        self.assertEqual(hd.bmc_usb_ifaces(self.fs), [USBNET])
        self.assertTrue(hd.is_bmc_usb_iface(self.fs, USBNET))
        self.assertFalse(hd.is_bmc_usb_iface(self.fs, "enp1s1f1"))

    def test_another_usb_network_dongle_is_not_the_bmc(self):
        bmc_usb_net(self.t, name="enx001122334455", product="AX88179 Gigabit Ethernet", driver="cdc_ether")
        self.assertEqual(hd.bmc_usb_ifaces(self.fs), [])

    def test_ecm_driver_also_counts(self):
        bmc_usb_net(self.t, driver="cdc_ether")
        self.assertEqual(hd.bmc_usb_ifaces(self.fs), [USBNET])

    def test_candidates_usb_first(self):
        """the switch's LAN sorts first by name (enp < enx): USB must come first anyway"""
        bmc_usb_net(self.t)
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79")
        c = hd.candidates(cfg, self.fs, [])
        self.assertEqual([(x["scope"], x["transport"], x.get("usb")) for x in c],
                         [(USBNET, "ipv6-ll", True), ("enp1s1f1", "ipv6-ll", False), (None, "ipv4", False)])

    def test_candidates_usb_first_even_after_a_lan_session(self):
        bmc_usb_net(self.t)
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79")
        last = {"addr": "fe80::9aa7:b0ff:fe12:347e", "scope": "enp1s1f1", "transport": "ipv6-ll"}
        c = hd.candidates(cfg, self.fs, [], last=last)
        self.assertEqual([x["scope"] for x in c], [USBNET, "enp1s1f1", None])

    def test_discovered_on_usb_first(self):
        bmc_usb_net(self.t)
        cfg = hd.parse_config("BMC_IPV4=192.168.10.79")
        disc = [{"addr": "fe80::1", "scope": "enp1s1f1"}, {"addr": "fe80::1", "scope": USBNET}]
        c = hd.candidates(cfg, self.fs, disc)
        self.assertEqual([(x["scope"], x["usb"]) for x in c], [(USBNET, True), ("enp1s1f1", False), (None, False)])

    def test_usb_down_not_a_candidate(self):
        bmc_usb_net(self.t, state="down")
        cfg = hd.parse_config("BMC_MAC=98:a7:b0:12:34:7e")
        self.assertEqual([x["scope"] for x in hd.candidates(cfg, self.fs, [])], ["enp1s1f1"])

    def test_allow_has_usb_net_by_default(self):
        self.assertIn("usb_net", hd.parse_config("")["ALLOW"])
        self.assertNotIn("usb_net", hd.parse_config("ALLOW=gpu_fan")["ALLOW"])

    # -- connected over the switch while the USB link is there: moved over
    def agent(self, conf="BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79"):
        ag = hd.Agent(hd.parse_config(conf), {"KEY": "aa" * 32, "FINGERPRINT": "bb" * 32}, self.fs, self.run)
        ag.discover = lambda ifaces: []
        return ag

    LAN = {"addr": "fe80::9aa7:b0ff:fe12:347e", "scope": "enp1s1f1", "port": 5564, "transport": "ipv6-ll", "usb": False}

    def test_upgrade_to_usb_every_60_s(self):
        bmc_usb_net(self.t)
        ag = self.agent()
        tried = []

        def conn(c):
            tried.append(c["scope"])
            if len(tried) == 1:
                raise OSError("no answer")
            return "usb-sock"
        ag.try_connect = conn
        self.assertIsNone(ag.usb_upgrade(self.LAN, 100.0), "the first look a minute after the session began")
        self.assertIsNone(ag.usb_upgrade(self.LAN, 159.0))
        self.assertIsNone(ag.usb_upgrade(self.LAN, 160.0))
        self.assertEqual(tried, [USBNET])
        self.assertIsNone(ag.usb_upgrade(self.LAN, 200.0), "not again within a minute")
        sock, cand = ag.usb_upgrade(self.LAN, 220.0)
        self.assertEqual((sock, cand["scope"], cand["usb"]), ("usb-sock", USBNET, True))

    def test_no_upgrade_when_on_usb_or_without_it(self):
        ag = self.agent()
        ag.try_connect = lambda c: self.fail("no USB interface: nothing to try")
        ag.usb_upgrade(self.LAN, 0.0)
        self.assertIsNone(ag.usb_upgrade(self.LAN, 1000.0))
        bmc_usb_net(self.t)
        usb = dict(self.LAN, scope=USBNET, usb=True)
        ag.usb_upgrade(usb, 0.0)
        self.assertIsNone(ag.usb_upgrade(usb, 1000.0))

    def test_no_upgrade_with_a_fixed_address(self):
        bmc_usb_net(self.t)
        ag = self.agent("BMC=192.168.10.79:5564")
        ag.try_connect = lambda c: self.fail("BMC= set: the address is the user's")
        ip = {"addr": "192.168.10.79", "scope": None, "port": 5564, "transport": "ipv4", "usb": False}
        ag.usb_upgrade(ip, 0.0)
        self.assertIsNone(ag.usb_upgrade(ip, 1000.0))

    def test_switch_closes_the_lan_link_and_goes_on_over_usb_at_once(self):
        bmc_usb_net(self.t)
        ag = self.agent()
        usb = dict(self.LAN, scope=USBNET, usb=True)
        ag.connect = unittest.mock.Mock(return_value=("lan-sock", self.LAN))
        sessions, closed = [], []

        class FakeLink:
            def __init__(self, s):
                self.s = s

            def close(self):
                closed.append(self.s)

        def session(link, cand):
            sessions.append((link.s, cand["scope"]))
            if len(sessions) == 1:
                raise hd.SwitchLink("usb-sock", usb)
            ag.stop = True
        ag.session = session
        ag.local_tick = lambda now, ok: self.fail("no back-off wait before the USB session")
        with unittest.mock.patch.object(hd, "Link", FakeLink):
            ag.run_forever()
        self.assertEqual(sessions, [("lan-sock", "enp1s1f1"), ("usb-sock", USBNET)])
        self.assertEqual(closed, ["lan-sock", "usb-sock"])
        self.assertEqual(ag.connect.call_count, 1)

    def test_metrics_say_which_link(self):
        ag = self.agent()
        ag.col.metrics = lambda now: {}
        self.assertEqual(ag.metrics(0, self.LAN)["agent"]["via"], "lan")
        self.assertEqual(ag.metrics(0, dict(self.LAN, usb=True))["agent"]["via"], "usb")

    # -- internet through the BMC: its default route never above the LAN's
    def nm(self, uuid="5d2f6c1e-0000-4000-8000-000000000001"):
        def nmcli(argv):
            if argv[1:3] == ["-g", "GENERAL.CON-UUID"]:
                return 0, uuid + "\n"
            return 0, ""
        self.run.table["nmcli"] = nmcli

    def test_route_metric_raised_with_networkmanager(self):
        bmc_usb_net(self.t)
        routes(self.t, ("enp1s1f1", "192.168.10.1", 100), (USBNET, "172.31.83.1", 101))
        self.nm()
        u = hd.UsbNet(self.fs, self.run, hd.parse_config(""))
        ev = u.tick(0.0)
        self.assertIn(["nmcli", "connection", "modify", "5d2f6c1e-0000-4000-8000-000000000001",
                       "ipv4.route-metric", "700", "ipv6.route-metric", "700"], self.run.calls)
        self.assertIn(["nmcli", "device", "reapply", USBNET], self.run.calls)
        self.assertEqual([e["kind"] for e in ev], ["bmc_usb_net_metric"])
        routes(self.t, ("enp1s1f1", "192.168.10.1", 100), (USBNET, "172.31.83.1", 700))
        n = len(self.run.calls)
        self.assertEqual(u.tick(70.0), [])
        self.assertEqual(len(self.run.calls), n, "right already: nothing run")

    def test_route_metric_without_networkmanager(self):
        bmc_usb_net(self.t)
        routes(self.t, (USBNET, "172.31.83.1", 0))
        self.run.table["ip"] = (0, "")
        u = hd.UsbNet(self.fs, self.run, hd.parse_config(""))
        u.tick(0.0)
        self.assertIn(["ip", "route", "replace", "default", "via", "172.31.83.1", "dev", USBNET, "metric", "700"], self.run.calls)
        self.assertIn(["ip", "route", "del", "default", "via", "172.31.83.1", "dev", USBNET, "metric", "0"], self.run.calls)

    def test_route_fix_not_retried_within_a_minute(self):
        bmc_usb_net(self.t)
        routes(self.t, (USBNET, "172.31.83.1", 0))
        self.run.table["ip"] = (2, "RTNETLINK answers: Operation not permitted")
        u = hd.UsbNet(self.fs, self.run, hd.parse_config(""))
        u.tick(0.0)
        n = len(self.run.calls)
        u.tick(30.0)
        self.assertEqual(len(self.run.calls), n)
        u.tick(61.0)
        self.assertGreater(len(self.run.calls), n)

    def test_other_routes_untouched(self):
        routes(self.t, ("enp1s1f1", "192.168.10.1", 100))
        self.nm()
        hd.UsbNet(self.fs, self.run, hd.parse_config("")).tick(0.0)
        self.assertEqual(self.run.calls, [])

    def test_down_interface_brought_up_after_a_grace(self):
        """no NetworkManager on the host: nothing brings the new interface up,
        and without it up there is no link-local address to reach the BMC by"""
        bmc_usb_net(self.t, state="down", up=False)
        self.run.table["ip"] = (0, "")
        u = hd.UsbNet(self.fs, self.run, hd.parse_config(""))
        u.tick(0.0)
        u.tick(9.0)
        self.assertNotIn(["ip", "link", "set", USBNET, "up"], self.run.calls, "a network manager's chance first")
        ev = u.tick(10.0)
        self.assertIn(["ip", "link", "set", USBNET, "up"], self.run.calls)
        self.assertEqual([e["kind"] for e in ev], ["bmc_usb_net_up"])

    def test_up_without_carrier_left_alone(self):
        bmc_usb_net(self.t, state="down", up=True)
        u = hd.UsbNet(self.fs, self.run, hd.parse_config(""))
        u.tick(0.0)
        u.tick(100.0)
        self.assertEqual(self.run.calls, [])

    def test_not_in_allow(self):
        bmc_usb_net(self.t, state="down", up=False)
        routes(self.t, (USBNET, "172.31.83.1", 0))
        self.nm()
        u = hd.UsbNet(self.fs, self.run, hd.parse_config("ALLOW=gpu_fan usb_hub"))
        u.tick(0.0)
        u.tick(100.0)
        self.assertEqual(self.run.calls, [])

    def test_not_a_bmc_command(self):
        r = hd.Controller(hd.parse_config(""), hd.GpuFan(self.fs), self.run).handle({"t": "control", "id": 1, "op": "usb_net"}, 0)
        self.assertFalse(r["ok"])

    def test_state_in_metrics(self):
        bmc_usb_net(self.t)
        routes(self.t, (USBNET, "172.31.83.1", 700))
        s = hd.bmc_usb_net_state(self.fs)
        self.assertEqual(s, {"present": True, "iface": USBNET, "state": "up", "default_route": True, "metric": 700})
        self.t.rm("/sys/class/net/" + USBNET)
        self.assertEqual(hd.bmc_usb_net_state(self.fs)["present"], False)


# ------------------------------------------------------------------ the picture services (KVM)


def mock_env(**kw):
    return unittest.mock.patch.dict(os.environ, kw)


AST = "/sys/devices/pci0000:00/0000:00:04.0/0000:05:00.0"
H264_SRC = "#!/usr/bin/env python3\n# reimu-h264 (test copy)\n"
HOST_SH = "#!/bin/sh\n# reimu-host.sh (test copy)\n"
FBM_C = "/* reimu-fbmirror.c (test copy) */\n"


def drm_cards(t, ast=True, dgpu=True, dgpu_boot=True):
    """the DRM side of the board: card0 the ASPEED (the BMC's VGA), card1 the
    video card, as /sys/class/drm shows them"""
    if ast:
        pci_dev(t, "0000:05:00.0", "/sys/devices/pci0000:00/0000:00:04.0", "1a03", "2000", "030000", "ast")
        t.put(AST + "/boot_vga", "1" if not (dgpu and dgpu_boot) else "0")
        d = AST + "/drm/card0"
        t.link(d + "/device", AST)
        t.put(d + "/card0-VGA-1/status", "connected")
        t.link("/sys/class/drm/card0", d)
        t.link("/sys/class/drm/card0-VGA-1", d + "/card0-VGA-1")
    if dgpu:
        t.put(GPU_DEV + "/boot_vga", "1" if dgpu_boot else "0")
        d = GPU_DEV + "/drm/card1"
        t.link(d + "/device", GPU_DEV)
        t.put(d + "/card1-DP-1/status", "connected")
        t.put(d + "/card1-HDMI-A-1/status", "disconnected")
        t.link("/sys/class/drm/card1", d)
        t.link("/sys/class/drm/card1-DP-1", d + "/card1-DP-1")


class TestKvm(Base):
    """the agent installs, updates and reports the host's picture services
    (reimu-h264: H.264 from the video card; reimu-fbmirror: the X screen into
    the ASPEED VGA for the BMC's JPEG): before, reimu-host.sh was a second
    manual sudo step nobody updated, and the BMC never knew whether the host
    could give H.264 (2026-11-03: an old reimu-h264 without announcements, the
    KVM page silently on JPEG)"""

    CFG = "BMC_MAC=98:a7:b0:12:34:7e\nBMC_IPV4=192.168.10.79\n"

    def setUp(self):
        super().setUp()
        self.src = tempfile.mkdtemp(prefix="kvmsrc-")
        for n, body in (("reimu-h264.py", H264_SRC), ("reimu-host.sh", HOST_SH), ("reimu-fbmirror.c", FBM_C)):
            open(os.path.join(self.src, n), "w").write(body)
        self.t.put("/usr/bin/ffmpeg", "")
        self.t.put("/usr/bin/python3", "")
        self.run.table["pkg-config"] = (0, "-lxcb -lxcb-shm -lxcb-damage -lxcb-xfixes\n")

        def gcc(argv):
            out = argv[argv.index("-o") + 1]
            open(out, "w").write("ELF")
            return 0, ""
        self.run.table["gcc"] = gcc
        self.run.table["systemctl"] = (0, "")
        self.env = mock_env(REIMU_INIT="systemd")
        self.env.__enter__()

    def tearDown(self):
        self.env.__exit__(None, None, None)
        shutil.rmtree(self.src, ignore_errors=True)
        super().tearDown()

    def install(self, cfg=None):
        return hd.kvm_install(self.fs, self.run, hd.parse_config(cfg if cfg is not None else self.CFG), self.src)

    def unit(self, name):
        try:
            return self.t.get("/etc/systemd/system/%s.service" % name)
        except OSError:
            return None

    def sysctl(self):
        return [c[1:] for c in self.run.calls if c[0] == "systemctl"]

    def test_video_card_h264_and_mirror_installed_enabled_restarted(self):
        drm_cards(self.t)
        st = self.install()
        self.assertEqual((st["h264"]["on"], st["mirror"]["on"]), (True, True), st)
        u = self.unit("reimu-h264")
        self.assertIn(hd.KVM_MARK, u)
        self.assertRegex(u, r"ExecStart=/usr/bin/python3 /usr/local/lib/reimu/reimu-h264.py .*--allow 192.168.10.79,fe80::9aa7:b0ff:fe12:347e")
        self.assertIn("--state /run/reimu-h264/state", u)
        self.assertIn("RuntimeDirectory=reimu-h264", u)
        self.assertIn("ProtectSystem=strict", u)
        m = self.unit("reimu-fbmirror")
        self.assertIn("ExecStart=/usr/local/lib/reimu/reimu-host.sh run-mirror", m)
        self.assertIn(hd.KVM_MARK, m)
        for f, body in (("reimu-h264.py", H264_SRC), ("reimu-host.sh", HOST_SH), ("reimu-fbmirror", "ELF")):
            self.assertEqual(self.t.get("/usr/local/lib/reimu/" + f), body.strip(), f)
        self.assertTrue(os.access(self.t.p("/usr/local/lib/reimu/reimu-h264.py"), os.X_OK))
        calls = self.sysctl()
        self.assertIn(["daemon-reload"], calls)
        for s in ("reimu-h264.service", "reimu-fbmirror.service"):
            self.assertIn(["enable", s], calls)
            self.assertIn(["restart", s], calls)
        self.assertLess(calls.index(["daemon-reload"]), calls.index(["restart", "reimu-h264.service"]))
        self.assertIn('Option "AutoAddGPU" "false"', self.t.get(hd.KVM_XCONF), "X leaves the ASPEED to the mirror")
        self.assertEqual(json.loads(self.t.get(hd.KVM_STATE))["h264"]["on"], True)

    def test_no_video_card_nothing_installed(self):
        """only the ASPEED: X draws on it itself; a mirror would write over it,
        reimu-h264 would restart forever"""
        drm_cards(self.t, dgpu=False)
        st = self.install()
        self.assertEqual((st["h264"]["on"], st["h264"]["reason"]), (False, "no_gpu"))
        self.assertEqual((st["mirror"]["on"], st["mirror"]["reason"]), (False, "no_gpu"))
        self.assertIsNone(self.unit("reimu-h264"))
        self.assertIsNone(self.unit("reimu-fbmirror"))
        self.assertFalse(self.t_exists(hd.KVM_XCONF))
        self.assertFalse([c for c in self.sysctl() if c[:1] in (["enable"], ["restart"])], self.sysctl())

    def test_no_drm_at_all(self):
        st = self.install()
        self.assertEqual(st["h264"]["reason"], "no_gpu")
        self.assertIsNone(self.unit("reimu-h264"))

    def test_video_card_gone_its_old_units_stopped(self):
        """a unit of before (reimu-host.sh) on a host without the card now: stopped, not looping"""
        drm_cards(self.t, dgpu=False)
        self.t.put("/etc/systemd/system/reimu-h264.service", "[Service]\nExecStart=/usr/bin/python3 /usr/local/lib/reimu/reimu-h264.py\n")
        self.install()
        self.assertIn(["disable", "--now", "reimu-h264.service"], self.sysctl())
        self.assertIsNone(self.unit("reimu-h264"))

    def test_card_not_the_boot_vga_no_mirror_no_xconf(self):
        drm_cards(self.t, dgpu_boot=False)
        st = self.install()
        self.assertTrue(st["h264"]["on"])
        self.assertEqual((st["mirror"]["on"], st["mirror"]["reason"]), (False, "not_boot_vga"))
        self.assertIsNone(self.unit("reimu-fbmirror"))
        self.assertFalse(self.t_exists(hd.KVM_XCONF))

    def test_existing_x_config_kept(self):
        drm_cards(self.t)
        self.t.put("/etc/X11/xorg.conf.d/90-reimu-no-autogpu.conf", "# the user's own")
        self.install()
        self.assertFalse(self.t_exists(hd.KVM_XCONF))
        self.assertEqual(self.t.get("/etc/X11/xorg.conf.d/90-reimu-no-autogpu.conf"), "# the user's own")

    def test_no_ffmpeg(self):
        drm_cards(self.t)
        self.t.rm("/usr/bin/ffmpeg")
        st = self.install()
        self.assertEqual((st["h264"]["on"], st["h264"]["reason"]), (False, "no_ffmpeg"))
        self.assertIsNone(self.unit("reimu-h264"))

    def test_mirror_build_fails_h264_still_there(self):
        drm_cards(self.t)
        self.run.table["gcc"] = (1, "fatal error: xcb/xcb.h: No such file or directory")
        st = self.install()
        self.assertTrue(st["h264"]["on"])
        self.assertEqual((st["mirror"]["on"], st["mirror"]["reason"]), (False, "build_failed"))
        self.assertIn("xcb.h", st["mirror"]["text"])
        self.assertIsNone(self.unit("reimu-fbmirror"))

    def test_mirror_build_fails_old_binary_used(self):
        drm_cards(self.t)
        self.run.table["gcc"] = (1, "no gcc")
        self.t.put("/usr/local/lib/reimu/reimu-fbmirror", "OLD")
        st = self.install()
        self.assertTrue(st["mirror"]["on"])
        self.assertEqual(self.t.get("/usr/local/lib/reimu/reimu-fbmirror"), "OLD")

    def test_bitrate_and_fps_of_before_kept(self):
        drm_cards(self.t)
        self.t.put("/etc/systemd/system/reimu-h264.service",
                   "[Service]\nExecStart=/usr/bin/python3 /usr/local/lib/reimu/reimu-h264.py --allow 192.168.10.79 --bitrate 12 --fps 30\n")
        self.install()
        u = self.unit("reimu-h264")
        self.assertIn("--bitrate 12", u)
        self.assertIn("--fps 30", u)
        self.assertIn(hd.KVM_MARK, u)

    def test_allow_from_an_explicit_bmc(self):
        drm_cards(self.t)
        self.install("BMC=10.0.0.5:5564\n")
        self.assertIn("--allow 10.0.0.5 ", self.unit("reimu-h264"))

    def test_no_systemd(self):
        drm_cards(self.t)
        with mock_env(REIMU_INIT="sysv"):
            st = self.install()
        self.assertEqual((st["h264"]["on"], st["h264"]["reason"]), (False, "no_systemd"))
        self.assertIsNone(self.unit("reimu-h264"))

    def test_files_missing_in_the_bundle(self):
        """an older BMC's bundle (no picture files): the agent installs, the services are left as they are"""
        drm_cards(self.t)
        os.remove(os.path.join(self.src, "reimu-h264.py"))
        st = self.install()
        self.assertEqual(st["h264"]["reason"], "not_in_bundle")
        self.assertIsNone(self.unit("reimu-h264"))

    def test_remove_only_ours(self):
        drm_cards(self.t)
        self.install()
        hd.kvm_remove(self.fs, self.run)
        self.assertIsNone(self.unit("reimu-h264"))
        self.assertIsNone(self.unit("reimu-fbmirror"))
        self.assertIn(["disable", "--now", "reimu-h264.service"], self.sysctl())
        self.assertFalse(self.t_exists("/usr/local/lib/reimu/reimu-h264.py"))
        self.assertFalse(self.t_exists(hd.KVM_XCONF))
        self.t.put("/etc/systemd/system/reimu-h264.service", "[Service]\nExecStart=/x\n")  # reimu-host.sh's
        hd.kvm_remove(self.fs, self.run)
        self.assertIsNotNone(self.unit("reimu-h264"), "not the agent's: left")

    # -- the state the BMC gets
    def is_active(self, word):
        self.run.table["systemctl"] = lambda a: ((0 if word == "active" else 3), word + "\n") if a[1] == "is-active" else (0, "")

    def test_status_active_with_port(self):
        drm_cards(self.t)
        self.install()
        self.is_active("active")
        s = hd.kvm_status(self.fs, self.run)
        self.assertEqual((s["h264"]["state"], s["h264"]["port"]), ("active", 8555))
        self.assertEqual(s["mirror"]["state"], "active")

    def test_status_port_from_the_unit(self):
        self.t.put("/etc/systemd/system/reimu-h264.service", "[Service]\nExecStart=/usr/bin/python3 /x/reimu-h264.py --port 8600\n")
        self.is_active("active")
        self.assertEqual(hd.kvm_status(self.fs, self.run)["h264"]["port"], 8600)

    def test_status_failed(self):
        drm_cards(self.t)
        self.install()
        self.is_active("failed")
        s = hd.kvm_status(self.fs, self.run)
        self.assertEqual((s["h264"]["state"], s["h264"]["reason"]), ("off", "failed"))

    def test_status_capture_error_of_reimu_h264(self):
        drm_cards(self.t)
        self.install()
        self.is_active("active")
        self.t.put("/run/reimu-h264/state", json.dumps({"port": 8555, "error": "/dev/dri/card1: nothing on screen (blanked?)"}))
        s = hd.kvm_status(self.fs, self.run)
        self.assertEqual(s["h264"]["state"], "active")
        self.assertEqual(s["h264"]["error"], "/dev/dri/card1: nothing on screen (blanked?)")

    def test_status_not_installed_says_why(self):
        drm_cards(self.t, dgpu=False)
        self.install()
        s = hd.kvm_status(self.fs, self.run)
        self.assertEqual((s["h264"]["state"], s["h264"]["reason"]), ("off", "no_gpu"))

    def test_status_never_installed(self):
        s = hd.kvm_status(self.fs, self.run)
        self.assertEqual((s["h264"]["state"], s["h264"]["reason"]), ("off", "not_installed"))

    def test_status_sysv(self):
        with mock_env(REIMU_INIT="sysv"):
            s = hd.kvm_status(self.fs, self.run)
        self.assertEqual(s["h264"]["reason"], "no_systemd")

    def test_metrics_carry_it(self):
        drm_cards(self.t)
        self.install()
        self.is_active("active")
        ag = hd.Agent(hd.parse_config(self.CFG), {}, self.fs, self.run)
        m = ag.metrics(0, {"transport": "ipv4"})
        self.assertEqual(m["kvm"]["h264"]["state"], "active")
        self.assertEqual(m["kvm"]["h264"]["port"], 8555)
        self.assertEqual(m["agent"]["version"], hd.VERSION)

    def t_exists(self, path):
        return os.path.exists(self.t.p(path))


class TestH264(unittest.TestCase):
    """reimu-h264.py itself: who may connect, what it tells the agent"""

    @classmethod
    def setUpClass(cls):
        argv = sys.argv
        sys.argv = ["reimu-h264.py"]
        try:
            loader = importlib.machinery.SourceFileLoader("reimu_h264", os.path.join(HERE, "..", "reimu-h264.py"))
            spec = importlib.util.spec_from_loader("reimu_h264", loader)
            cls.m = importlib.util.module_from_spec(spec)
            loader.exec_module(cls.m)
        finally:
            sys.argv = argv

    def test_peer_link_local_scope_dropped(self):
        """Python gives a link-local peer with its %interface: it was never in --allow"""
        self.assertEqual(self.m.peer_of(("fe80::9aa7:b0ff:fe12:347e%enp1s1f1", 40000, 0, 2)), "fe80::9aa7:b0ff:fe12:347e")
        self.assertEqual(self.m.peer_of(("::ffff:192.168.10.79", 40000, 0, 0)), "192.168.10.79")

    def test_state_file(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "state")
            self.m.write_state(p, port=8555, error="x")
            self.assertEqual(json.load(open(p))["error"], "x")
            self.m.write_state(p, port=8555, error=None)
            self.assertIsNone(json.load(open(p))["error"])
            self.m.write_state("", port=1)  # no file asked: nothing
            self.m.write_state("/nonexistent/dir/state", port=1)  # unwritable: no exception
        finally:
            shutil.rmtree(d)


# ------------------------------------------------------------------ protocol
class TestProtocol(unittest.TestCase):
    KEY = bytes(range(32))
    N, C = "00112233445566778899aabbccddeeff", "ffeeddccbbaa99887766554433221100"

    def test_auth_vector(self):
        # the same vectors are in the BMC daemon's tests (tests/test_hostlink.c)
        self.assertEqual(hd.auth_mac(self.KEY, self.N, self.C, "host-1"),
                         "8a27b644054d9c44033e6af61345fd572d3ef9a90cab02e2c8bf2a0cb49cbaf5")
        self.assertEqual(hd.server_mac(self.KEY, self.C, self.N),
                         "9100cb9d44c8c48187b343cefa62d490437e319e5973e7e7c03b89c8ac34df6e")

    def test_parse_line(self):
        self.assertEqual(hd.parse_line(b'{"v":1,"t":"ping","future":[1,2]}\n'), {"v": 1, "t": "ping", "future": [1, 2]})
        self.assertIsNone(hd.parse_line(b"not json\n"))
        self.assertIsNone(hd.parse_line(b"[1,2]\n"))
        self.assertIsNone(hd.parse_line(b'{"t":"ping"}\n'))  # no version
        with self.assertRaises(hd.VersionError):
            hd.parse_line(b'{"v":2,"t":"ping"}\n')

    def test_encode(self):
        b = hd.encode({"t": "pong"})
        self.assertTrue(b.endswith(b"\n"))
        self.assertEqual(json.loads(b), {"v": 1, "t": "pong"})

    def test_pairing_string(self):
        s = hd.make_pair_string({"token": "tok", "fp": "ab" * 32, "mac": "98:a7:b0:12:34:7e", "v4": "192.168.10.79",
                                 "port": 5564})
        p = hd.parse_pair_string(s)
        self.assertEqual(p["token"], "tok")
        self.assertEqual(p["mac"], "98:a7:b0:12:34:7e")
        self.assertIsNone(hd.parse_pair_string("reimu1:@@@"))

    def test_secret_file_root_only(self):
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "secret")
            hd.save_secret(f, {"KEY": "aa" * 32, "FINGERPRINT": "bb" * 32, "AGENT_ID": "x"})
            self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)
            self.assertEqual(hd.load_secret(f)["KEY"], "aa" * 32)
        finally:
            shutil.rmtree(d)

    def test_log_never_prints_the_key(self):
        msgs = []
        hd.set_logger(msgs.append)
        try:
            hd.log("auth with KEY=%s" % ("aa" * 32))
        finally:
            hd.set_logger(None)
        self.assertNotIn("aa" * 32, msgs[0])

    def test_config_defaults(self):
        c = hd.parse_config("# nothing\nUNKNOWN_KEY=1\n")
        self.assertEqual((c["INTERVAL"], c["GPU_FAN_FLOOR"], c["LINK_LOST_SEC"], c["BMC_PORT"]), (10, 30, 60, 5564))
        self.assertEqual(c["ALLOW"], {"gpu_fan", "gpu_turbo", "os_power", "edac_load", "diag", "usb_hub", "bmc_owns_i2c", "usb_net"})
        self.assertEqual(hd.parse_config("INTERVAL=0")["INTERVAL"], 2)


# ------------------------------------------------------------------ the BMC's host console
class TestConsoleProbe(Base):
    """the serial port that is the BMC's host console found by a marker, a login
    there and console= in boot.conf: once"""

    def setUp(self):
        super().setUp()
        for n, typ in (("ttyS0", "4"), ("ttyS1", "4"), ("ttyS2", "0"), ("ttyS10", "4")):
            self.t.put("/sys/class/tty/%s/type" % n, typ)
        self.t.put("/boot/boot.conf", "default=alt\nlabel=alt\n  image=/boot/vmlinux\n  cmdline=root=/dev/sda1 console=ttyS0,115200\n")
        self.written, self.sent = {}, []
        self.run.table["systemctl"] = (0, "")
        self.cp = hd.ConsoleProbe(self.fs, self.run, hd.parse_config(""), writer=lambda p, d: self.written.__setitem__(p, d))

    def link(self):
        t = self

        class L:
            def send(self, m):
                t.sent.append(m)
        return L()

    def test_markers_question_setup(self):
        self.assertTrue(self.cp.start(self.link()))
        ports = sorted(os.path.basename(p) for p in self.written)
        self.assertEqual(ports, ["ttyS0", "ttyS1", "ttyS10"], "the UARTs there (type not 0)")
        nonce = self.sent[-1]["nonce"]
        self.assertEqual(self.sent[-1]["t"], "console_probe")
        self.assertIn(("REIMU-PROBE %s ttyS1" % nonce).encode(), self.written[self.fs.p("/dev/ttyS1")])
        self.assertIsNone(self.cp.answer({"t": "console_port", "nonce": "0" * 16, "port": "ttyS1"}), "another nonce: not ours")
        self.assertEqual(self.cp.answer({"t": "console_port", "nonce": nonce, "port": "ttyS1"}), "ttyS1")
        self.assertIn(["systemctl", "enable", "--now", "serial-getty@ttyS1.service"], self.run.calls)
        bc = self.t.get("/boot/boot.conf")
        self.assertIn("cmdline=root=/dev/sda1 console=ttyS0,115200 console=ttyS1,115200", bc)
        self.assertEqual(len(self.fs.glob("/boot/boot.conf.reimu.*")), 1, "boot.conf kept first")
        self.assertEqual(self.t.get(hd.CONSOLE_STATE), "ttyS1")
        self.sent.clear()
        self.assertFalse(hd.ConsoleProbe(self.fs, self.run, hd.parse_config(""), writer=lambda p, d: None).start(self.link()),
                         "found once: not again")
        self.assertEqual(self.sent, [])

    def test_no_port_reached(self):
        self.cp.start(self.link())
        self.assertIsNone(self.cp.answer({"t": "console_port", "nonce": self.sent[-1]["nonce"], "port": None}))
        self.assertFalse(any(c[0] == "systemctl" for c in self.run.calls))
        self.assertIsNone(self.fs.read(hd.CONSOLE_STATE))
        self.assertNotIn("console=ttyS1", self.t.get("/boot/boot.conf"))

    def test_bad_port_name(self):
        self.cp.start(self.link())
        self.assertIsNone(self.cp.answer({"t": "console_port", "nonce": self.sent[-1]["nonce"], "port": "../sda"}))
        self.assertFalse(any(c[0] == "systemctl" for c in self.run.calls))

    def test_already_there(self):
        self.t.put("/boot/boot.conf", "label=alt\n  cmdline=root=/dev/sda1 console=ttyS1,115200\n")
        self.cp.start(self.link())
        self.cp.answer({"t": "console_port", "nonce": self.sent[-1]["nonce"], "port": "ttyS1"})
        self.assertEqual(self.t.get("/boot/boot.conf").count("console=ttyS1"), 1)
        self.assertEqual(self.fs.glob("/boot/boot.conf.reimu.*"), [], "nothing changed: no copy")

    def test_off(self):
        cp = hd.ConsoleProbe(self.fs, self.run, hd.parse_config("CONSOLE_AUTO=no"), writer=lambda p, d: self.written.__setitem__(p, d))
        self.assertFalse(cp.start(self.link()))
        self.assertEqual(self.written, {})


if __name__ == "__main__":
    unittest.main()
