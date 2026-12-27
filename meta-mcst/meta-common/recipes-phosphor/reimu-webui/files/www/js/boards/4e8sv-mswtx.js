// Панель 4Э8СВ-MSWTX, ТВГИ.469555.448. Положения: чертёж платы на mcst.ru и рисунки 1–3
// руководства ТВГИ.469555.448РЭ, мм от левого верхнего угла; справа внизу у платы вырез.
// Датчики и вентиляторы по плате (2026-12-27, регистры ID чипов): у каждого процессора свой
// LM96163 вентилятора на своей шине BMC (4, 6, 8, 13: каналы LTC4306 хоста по порядку), LM96163
// КПИ-2 0 и оба EMC2305 на шине 2, PCS процессора N на 5-00(20+0x10*N). Какие порты КПИ-2 в каких
// слотах и разъёмах, не известно (показано как неизвестное).
import { svgEl as $ } from "../lib/boardscene.js";
import * as B from "../lib/boardparts.js";

const W = 434;
const H = 406;
const K = 244 / W; // the scale of the scene: a callout's distance from the board in mm of this board
const RIGHT = W + 10 / K;
const LEFT = -10 / K;
const REAR = -30 / K;
// processors: id, the corner of the lid, the place (A1..A4) on the board
const CPUS = [["CPU0", 102.3, 171, "A1"], ["CPU1", 278.6, 43.7, "A2"], ["CPU2", 278.4, 171.6, "A3"], ["CPU3", 105.8, 43.4, "A4"]];
// memory: id, x, y; the left bank's callouts go left, the right bank's right
const MC = { X1: 0, X3: 1, X6: 2, X7: 3 };
const MEM = [
  ["A4_X6", 44.2, 4], ["A4_X7", 44.2, 12.4], ["A4_X1", 44.2, 113.4], ["A4_X3", 44.2, 121.9], ["A1_X6", 42.2, 131.9], ["A1_X7", 42.2, 140.3], ["A1_X1", 44.2, 241.3], ["A1_X3", 44.2, 249.8],
  ["A2_X1", 250.4, 4], ["A2_X3", 250.4, 12.4], ["A2_X6", 250.4, 113.4], ["A2_X7", 250.4, 121.9], ["A3_X1", 250.4, 131.9], ["A3_X3", 250.4, 140.3], ["A3_X6", 250.4, 241.3], ["A3_X7", 250.4, 249.8],
];
const cpuOf = (id) => CPUS.find((c) => c[3] === id.slice(0, 2))[0].slice(3);
const PCI = [["X33", 260.95, 8], ["X32", 280.85, 8], ["X35", 301.25, 1], ["X29", 321.65, 8], ["X30", 342.05, 8], ["X31", 362.45, 2], ["X34", 382.85, 1]];
// SATA: id, x, y, channel, turn; the right column, the block, the bottom row, X51 standing
const SATA = [
  ["X54", 283.85, 328.9, 15], ["X50", 283.85, 339.3, 11], ["X53", 283.85, 349.8, 14], ["X49", 283.85, 360.2, 10], ["X52", 283.85, 370.8, 13], ["X48", 283.85, 381.6, 9],
  ["X47", 259.65, 373.2, 8], ["X43", 247.45, 383.6, 4], ["X45", 265.75, 383.6, 6], ["X46", 247.45, 394.1, 7], ["X44", 265.75, 394.1, 5],
  ["X41", 174.2, 393.5, 2], ["X40", 192.9, 393.5, 1], ["X39", 211.2, 393.5, 0],
  ["X51", 308.9, 269.4, 12, 0],
];
const emc = (n, ch) => ({ chan: `EMC2305 ${n}, канал ${ch}`, src: n ? "2-002c" : "2-002e", name: `вентилятор ${n * 5 + ch}` });
// a header of two fans: channel ch of both controllers; the speed shown: of the second
const dual = (ch) => ({ chan: `EMC2305 0 и 1, каналы ${ch}`, src: "2-002c", name: `вентилятор ${5 + ch}` });
// a fan of an LM96163: its BMC bus:address; no tachometer reaches these, the duty is reimu-fand's
const lm = (what, src) => ({ chan: `LM96163 ${what}`, src, name: "вентилятор" });
const FANS = [
  { id: "X20", r: [30, 106, 10, 4], ...lm("процессора 3", "13-004c") },
  { id: "X24", r: [30, 197, 10, 4], ...lm("процессора 0", "4-004c") },
  { id: "X77", r: [420, 5.2, 10, 4], ...emc(0, 0) },
  { id: "X68", r: [418, 16.4, 15, 5], ...dual(0) },
  { id: "X78", r: [420, 26.4, 10, 4], ...emc(0, 1) },
  { id: "X69", r: [418, 37.5, 15, 5], ...dual(1) },
  { id: "X26", r: [420.7, 64.5, 10, 4], ...lm("процессора 1", "6-004c") },
  { id: "X79", r: [412.2, 87.8, 10, 4], ...emc(0, 2) },
  { id: "X70", r: [418, 94.5, 15, 5], ...dual(2) },
  { id: "X71", r: [418, 155, 15, 5], ...dual(3) },
  { id: "X80", r: [420, 164, 10, 4], ...emc(0, 3) },
  { id: "X22", r: [421, 173, 10, 4], ...lm("процессора 2", "8-004c") },
  { id: "X72", r: [418, 212, 15, 5], ...dual(4) },
  { id: "X81", r: [420, 221, 10, 4], ...emc(0, 4) },
  { id: "X76", r: [421, 229, 10, 4], ...lm("КПИ-2 0", "2-004c") },
  { id: "X73", r: [418, 261, 15, 5], ...lm("КПИ-2 0 и 2, двухканальный", "2-004c") },
];
const HEADERS = [
  ["X10", 1.5, 399.6, 4, 2, "программатор прошивки BMC (DD16)"],
  ["X8", 16, 399.6, 4, 2, "программатор ПНС (DD15)"],
  ["X66", 86, 399.6, 5, 2, "последовательный порт 5 BMC, RS-232"],
  ["X64", 112, 399.6, 5, 2, "последовательный порт А КПИ-2, RS-232"],
  ["X17", 130, 399.6, 3, 2, "программатор FRU ID EEPROM (DD40)"],
  ["X38", 284.5, 399.6, 5, 2, "USB 2.0, порты 4 и 6, передняя панель"],
  ["X3", 314, 399.6, 5, 2, "последовательный порт 2 BMC, RS-232"],
  ["X5", 222, 270, 5, 2, "JTAG процессоров и КПИ-2"],
  ["X7", 420.5, 268.6, 4, 1, "IPMB, I2C-2 КПИ-2"],
  ["X6", 420.5, 274.6, 4, 1, "IPMB, I2C-10 BMC"],
  ["X62", 16, 31.3, 4, 2, "отладочный"],
  ["X15", 327, 370, 8, 1, "блок питания с PMBus", true],
];
const around = (cx, cy) => [[cx - 41, cy - 40], [cx + 41, cy - 40], [cx - 41, cy + 40], [cx + 41, cy + 40]];
const HOLES = [[10.9, 5.2], [41.3, 5.2], [242.6, 4.5], [428.3, 53.7], [10.9, 69.2], [428.3, 140], [234.2, 223.4], [428, 284], [317.3, 310.5], [9.6, 264], [9.6, 388.3], [167.9, 389.6], [242, 389.6]];

function draw(sc, m) {
  const { plate: PL, txt } = sc;
  const silk = B.SILK;
  PCI.forEach(([, y, l]) => txt(PL, 95, y - 1.4, `PCIE x${l}`, 2.6, silk));
  txt(PL, 342, 258.4, "M2 SATA3", 2.4, silk);
  txt(PL, 196, 305, "SATA", 3.4, silk, "start", 500);
  // standing on the board, read from its bottom up
  txt($("g", { transform: "rotate(-90 222.4 204)" }, PL), 222.4, 204, "4Э8СВ-MSWTX", 7.2, "#a6a8ad", "start", 600);
  const st = $("g", { transform: "rotate(-90 223.5 214.4)" }, PL);
  B.serialSticker({ ...sc, plate: st }, m, 223.5, 214.4);
  B.partSticker(sc, m, 207.8, 205, -90);
  B.holes(sc, [...HOLES, ...CPUS.flatMap(([, x, y]) => around(x + 29.5, y + 22))]);

  // the left bank's callouts go left, but its first pair's: up between the banks and right, the
  // corner left of them is far from the screen's middle in the views from the side
  const UP = { A4_X6: [196, -14], A4_X7: [200, -6] };
  MEM.forEach(([id, x, y]) => (UP[id]
    ? B.dimm(sc, m, id, x, y, 147, 5, [[UP[id][0], y + 2.5], UP[id], [RIGHT, UP[id][1]]])
    : x < 200
      ? B.dimm(sc, m, id, x, y, 147, 5, [[LEFT - 4, y + 2.5]], true)
      : B.dimm(sc, m, id, x, y, 147, 5, [[RIGHT, y + 2.5]])));
  PCI.forEach(([id, y]) => B.pcie(sc, m, id, 44, y, 88, 7, [[LEFT, y + 3.5]]));
  B.m2(sc, m, "X65", { x: 330.5, y: 260.2, dir: "right", route: [[RIGHT, 282.2]] });
  SATA.forEach(([id, x, y, , rot]) => B.sata(sc, m, id, x, y, rot === undefined ? 90 : rot));
  B.battery(sc, "X36", 176.5, 291.3);
  B.bmc(sc, m, 7.5, 293.6);
  B.power(sc, "X56", 302.5, 293, 24, true);
  B.power(sc, "X57", 314.6, 349.8, 8, true);
  B.power(sc, "X28", 314.6, 371, 8, true);
  B.header(sc, "X58", 212.2, 15.2, 15, 2, { vertical: true });
  B.header(sc, "X61", 224, 4, 10, 2, { vertical: true });
  HEADERS.forEach(([id, x, y, c, r, , v]) => B.header(sc, id, x, y, c, r, { vertical: v }));
  B.block(sc, "X19", 227.5, 367.2, 10, 21);
  CPUS.forEach(([id, x, y]) => B.cpu(sc, id, x, y));
  B.kpi(sc, "KPI0", 166.4, 319.5);
  B.kpi(sc, "KPI2", 242.4, 287.25);
  B.fans(sc, m, FANS);
  // the rear panel: the button, two stacks, LAN, VGA, LAN, LAN, UID
  const R = B.rearPanel(sc, m);
  R.button("BTN", 103.4);
  R.stack("X1", 120.4, "LAN BMC · USB ×2", "BMC", [[REAR, 128.9]]);
  R.stack("X2", 139.3, "LAN GE3 · USB ×2", "GE3", [[REAR, 147.8]]);
  R.lan("X13", 157.05, "LAN GE2", "GE2", [[REAR, 165.4]]);
  R.vga("X60", 174.05, [[REAR, 189.75]]);
  R.lan("X12", 207.85, "LAN GE1", "GE1", [[REAR, 216.2]]);
  R.lan("X11", 226.75, "LAN GE0", "GE0", [[REAR, 235.1]]);
  R.uid("UID", 245.5);

  m.sensors.forEach((s) => sc.tempCloud(s));
}

export const fanText = B.fanText;

export default {
  name: "4Э8СВ-MSWTX",
  doc: "ТВГИ.469555.448РЭ",
  size: [W, H],
  outline: [[0, 0], [W, 0], [W, 287], [336, 287], [336, H], [0, H]],
  cpus: 4,
  draw,
  fans: FANS,
  memory: Object.fromEntries(MEM.map(([id]) => [id, `процессор ${cpuOf(id)}, MC${MC[id.slice(3)]}`])),
  sataPorts: Object.fromEntries(SATA.map(([id, , , ch]) => [id, ch])),
  m2: { X65: 3 }, // M.2 2280 SATA, канал 3
  net: {
    X1: { bmc: true, name: "BMC", sub: "сеть BMC + USB 2.0 ×2" },
    X2: { name: "GE3", sub: "сеть хоста GE3 + USB 2.0 ×2" },
    X13: { name: "GE2", sub: "сеть хоста GE2" },
    X12: { name: "GE1", sub: "сеть хоста GE1" },
    X11: { name: "GE0", sub: "сеть хоста GE0" },
  },
  // each processor's PCS (5-0020.. CPU 0, 5-0030.. CPU 1, ...), the cloud over its lid; КПИ-2 0 by
  // the remote diode of its fan's LM96163 (КПИ-2 2's chip is on the host's other bus: not the BMC's)
  temps: [
    ...CPUS.map(([id, x, y]) => {
      const n = +id.slice(3);
      return { id, title: `Процессор ${n} Эльбрус-8СВ`, at: [x + 46.1, y + 38], z: 2.5, side: "c", r: 44, srcs: new RegExp(`^5-00${2 + n}`),
        note: "Показан максимум по кристаллу." };
    }),
    { id: "KPI0", title: "КПИ-2 0", at: [184.4, 337.5], z: 9.5, side: "c", r: 30, src: "2-004c", name: "IOHUB0 Temp" },
  ],
  gpuCloud: (slotId) => {
    const s = PCI.find(([id]) => id === slotId);
    return s ? [57, s[1] + 7.5] : null;
  },
  nics: {},
  ata: (n) => n - 1,
  usb: { roots: {}, ports: {}, order: {} },
  // Слоты по таблице 3: в каждом разъёме x16 подключено столько линий; какие порты КПИ-2, не известно
  pcie: { gen: "2.0", slots: Object.fromEntries(PCI.map(([id, , l]) => [id, { roots: [], width: l }])) },
  fixed: {
    X60: ["X60", "VGA, задняя панель"],
    X36: ["X36", "батарея CR2032"],
    BTN: ["Кнопка UID", "на задней панели"],
    BMC: ["BMC", "AST2500, удалённое управление"],
    ...Object.fromEntries(CPUS.map(([id, , , a]) => [id, ["Эльбрус-8СВ", `процессор ${id.slice(3)} (${a}) · 1891ВМ12Я`]])),
    KPI0: ["КПИ-2", "0 или 2: какая из двух, по чертежу не видно · 1991ВГ2Я"],
    KPI2: ["КПИ-2", "0 или 2: какая из двух, по чертежу не видно · 1991ВГ2Я"],
    X56: ["X56", "питание ATX, 24 конт."],
    X57: ["X57", "питание ATX, 8 конт."],
    X28: ["X28", "питание ATX, 8 конт."],
    X58: ["X58", "лицевая панель SSI EEB, расширенный, 30 конт."],
    X61: ["X61", "панель индикации и управления типа Supermicro"],
    X19: ["X19", "АПМДЗ-И/Э"],
    ...Object.fromEntries(HEADERS.map(([id, , , , , what]) => [id, [id, what]])),
  },
};
