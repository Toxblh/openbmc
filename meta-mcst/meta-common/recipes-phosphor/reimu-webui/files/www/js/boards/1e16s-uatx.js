// Панель 1Э16С-uATX, ТВГИ.469555.466. Положения: рисунки 1–4 руководства ТВГИ.469555.466РЭ,
// мм от левого верхнего угла (плата 244 x 244, задняя панель слева). Что из чего: таблица 3.
// Датчики BMC: дерево устройств ПНС этой платы (25.0.9, дерево 1.0_2024-01-18, снято с хоста): на
// шине BMC i2c3 (ей 2-…) вентиляторы корпуса на EMC2305 0x2c (0..4) и 0x2d (5), шины +1V8 и +2V5;
// память, преобразователи МП и датчики МП на шинах МП, BMC их не видит (узла pcs@N нет), вентиляторы
// МП на ШИМ самого МП. Номера слотов памяти по каналам: из того же дерева. Какие слоты PCIe на
// каких портах, не известно. Мелкие разъёмы по рисунку,
// с точностью в несколько мм; X43, X44 и X39 поставлены приблизительно.
import * as B from "../lib/boardparts.js";

const W = 244;
const H = 244;
const RIGHT = W + 14;
// memory: the bank over the processor and the one under it, top to bottom (рисунок 4)
const MEM = [
  ["X5", 11.5, "MC4"], ["X7", 19.3, "MC6"], ["X6", 27.1, "MC5"], ["X8", 34.9, "MC7"],
  ["X4", 127.5, "MC3"], ["X2", 135.3, "MC1"], ["X3", 143.1, "MC2"], ["X1", 150.9, "MC0"],
];
// PCIe 3.0 x8 in x16 connectors, top to bottom: id, y, what
const PCI = [["X12", 160.5, "IOWL_PE[7:0], x8 или 2 × x4"], ["X11", 180.8, "IOWL_PE[15:8], x8 или WLCC x8"], ["X10", 201.1, "IPLC_PE[7:0]"], ["X9", 221.4, "IPLC_PE[15:8]"]];
const emc = (n, ch, i) => ({ chan: `EMC2305 ${n}, канал ${ch}`, src: n ? "2-002d" : "2-002c", name: `вентилятор ${i}` });
const mp = (ch) => ({ chan: `ШИМ и тахометр МП, канал ${ch}; BMC их не видит` });
const FANS = [
  { id: "X37", r: [236.5, 15, 4.5, 10.5], ...mp(1) },
  { id: "X36", r: [232, 62.5, 11, 5], ...mp(0) },
  { id: "X23", r: [231.5, 105.5, 11, 5], ...emc(1, 0, 5) },
  { id: "X19", r: [174, 162.3, 10.5, 6.4], ...emc(0, 1, 1) },
  { id: "X18", r: [186.6, 162.3, 10.6, 6.4], ...emc(0, 0, 0) },
  { id: "X22", r: [232, 190, 11, 5], ...emc(0, 4, 4) },
  { id: "X21", r: [232, 198.5, 11, 5], ...emc(0, 3, 3) },
  { id: "X20", r: [232, 207, 11, 5], ...emc(0, 2, 2) },
];
// headers: id, x, y, columns, rows, what, options
const HEADERS = [
  ["X30", 92, 3, 7, 2, "VGA передней панели"],
  ["X54", 149, 3, 5, 1, "I2C, канал 3 BMC", { shroud: true }],
  ["X17", 169, 3, 6, 2, "I2C, канал 4 МП и канал 3 BMC, для контроллера USB-to-PMBus", { pitch: 2 }],
  ["X14", 31, 25, 4, 1, "IPMB, канал A BMC", { shroud: true }],
  ["X31", 232, 157, 4, 1, "USB 2.0 (UART: канал A МП, канал 5 BMC)", { shroud: true }],
  ["X48", 10, 229, 2, 5, "HDA передней панели"],
  ["X45", 22, 229, 5, 2, "USB 2.0 × 2 передней панели"],
  ["X40", 23, 238, 10, 2, "USB 3.0 × 2 передней панели", { pitch: 2 }],
  ["X46", 66, 239, 4, 1, "I2C, канал 8 BMC", { shroud: true }],
  ["X15", 79, 236.5, 5, 2, "RS-232, канал 2 BMC"],
  ["X27", 100, 236.5, 5, 2, "RS-232, канал A МП"],
  ["X35", 122, 236.5, 5, 2, "JTAG BMC"],
  ["X44", 143.5, 233, 2, 4, "SPI ПНС, микроОС, описание конфигурации (место приблизительное)"],
  ["X16", 158, 236.5, 5, 2, "JTAG МП"],
  ["X13", 134, 225, 4, 1, "IPMB, канал B BMC", { shroud: true }],
  ["X43", 152, 223, 4, 2, "SPI ПНС BMC (место приблизительное)"],
  ["X39", 197, 203.5, 6, 2, "соединитель для программирования МЦСТ (место приблизительное)"],
  ["X49", 149, 204, 2, 2, "излучатель звука: перемычка или внешний"],
  ["X51", 196, 220.3, 12, 2, "лицевая панель SSI EEB"],
  ["X52", 200, 226.6, 10, 2, "лицевая панель Supermicro"],
  ["X50", 230, 227, 5, 2, "лицевая панель Intel"],
];
// holes: the microATX ones, as on the drawing; the cooler's (TR4) around the processor
const HOLES = [[33, 6], [237, 6], [10, 164], [165.3, 165], [237, 164], [10, 210], [165, 232], [237, 237], [79.6, 51], [79.6, 116], [183.6, 60.6], [183.6, 106]];

function draw(sc, m) {
  const { plate: PL, txt } = sc;
  const silk = B.SILK;
  PCI.forEach(([, y]) => txt(PL, 95, y - 1.4, "PCIE x8", 2.6, silk));
  txt(PL, 166.3, 175, "МЦСТ", 6.6, "#a6a8ad", "start", 600);
  txt(PL, 60, 214.5, "эльбрус", 6, "#a6a8ad", "start", 600);
  B.partSticker(sc, m, 172, 176);
  B.holes(sc, HOLES);

  MEM.forEach(([id, y]) => B.dimm(sc, m, id, 62, y, 144, 5, [[RIGHT, y + 2.5]]));
  PCI.forEach(([id, y]) => B.pcie(sc, m, id, 42, y, 89, 7, [[-14, y + 3.5]]));
  B.sata(sc, m, "X28", 46, 143.5, 0);
  B.battery(sc, "X34", 178, 200);
  B.bmc(sc, m, 36, 75);
  B.power(sc, "X53", 180, 234.4, 24);
  B.power(sc, "X24", 182.5, 1.7, 8);
  HEADERS.forEach(([id, x, y, c, r, , o]) => B.header(sc, id, x, y, c, r, o));
  ["SA1", "SA2"].forEach((id, i) => B.block(sc, id, 197, 188 + i * 7.7, 16, 6.5, 3, "#1d1e21"));
  ["S1", "S2"].forEach((id, i) => B.block(sc, id, 218, 194.5 + i * 11, 6, 6, 3.5, "#2c2d31"));
  const bz = sc.part("BZ", 161, 217);
  sc.cyl(bz, 161, 217, 6.5, 0, 7, "#1d1e21");
  B.soc(sc, "CPU", 92, 52, { w: 78, h: 64, lw: 58, lh: 58, badge: "16С", mark: ["1891ВМ038", "LLLLLL.LL.WW", "YYWW", "Эльбрус-16С"], rot: 180 });
  // M.2 over the BMC's corner, the module down from the connector
  B.m2(sc, m, "X26", { x: 45, y: 40, dir: "down", route: [[-41, 44.5]], end: true });
  B.fans(sc, m, FANS);
  // the rear panel (рисунок 3), from the top of the board
  const R = B.rearPanel(sc, m);
  R.lan("X33", 1, "LAN GE1", "GE1", [[-41, 9.35]]);
  R.vga("X29", 21, [[-41, 36.7]]);
  R.sfp("X42", 54, [[-41, 61.5]]);
  R.usb("X41", 73);
  R.button("BTN", 114);
  R.uid("UID", 122.5);
  R.stack("X38", 133, "LAN BMC · USB 3.0 ×2", "BMC", [[-41, 141.5]]);

  m.sensors.forEach((s) => sc.tempCloud(s));
}

export const fanText = B.fanText;

export default {
  name: "1Э16С-uATX",
  doc: "ТВГИ.469555.466РЭ",
  size: [W, H],
  cpus: 1,
  cpuName: "Эльбрус-16С",
  // the M.2 module lies over the BMC
  overlaps: [["X26", "BMC"]],
  draw,
  fans: FANS,
  memory: Object.fromEntries(MEM.map(([id, , ch]) => [id, ch])),
  sataPorts: { X28: 0 },
  m2: { X26: 1 }, // M.2 2280 SATA, канал 1
  net: { X38: { bmc: true, name: "BMC", sub: "сеть BMC + USB 3.0 ×2" }, X33: { name: "GE1", sub: "сеть хоста, канал 1 МП" } },
  // the BMC has no sensor of the processor on this board (no pcs@N in its device tree)
  temps: [],
  gpuCloud: (slotId) => {
    const s = PCI.find(([id]) => id === slotId);
    return s ? [56, s[1] + 7.5] : null;
  },
  nics: {},
  ata: (n) => n - 1,
  usb: { roots: {}, ports: {}, order: {} },
  pcie: { gen: "3.0", slots: Object.fromEntries(PCI.map(([id, , what]) => [id, { roots: [], width: 8, note: what }])) },
  fixed: {
    X29: ["X29", "VGA, задняя панель"],
    X42: ["X42", "SFP+ (SFI), задняя панель"],
    X41: ["X41", "USB 2.0, канал 3 МП"],
    X34: ["X34", "батарея CR2032"],
    BTN: ["Кнопка UID", "S3, на задней панели"],
    BMC: ["BMC", "AST2500, удалённое управление (место по рисунку приблизительное)"],
    CPU: ["Эльбрус-16С", "1891ВМ038, распаян на плате"],
    X53: ["X53", "питание ATX, 24 конт."],
    X24: ["X24", "питание +12 В, 8 конт."],
    SA1: ["SA1", "микропереключатели"],
    SA2: ["SA2", "микропереключатели"],
    S1: ["S1", "кнопка"],
    S2: ["S2", "кнопка"],
    BZ: ["Излучатель звука", "внутренний; перемычка на X49"],
    ...Object.fromEntries(HEADERS.map(([id, , , , , what]) => [id, [id, what]])),
  },
};
