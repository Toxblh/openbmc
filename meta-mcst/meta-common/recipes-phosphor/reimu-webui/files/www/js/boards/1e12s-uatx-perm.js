// Панель 1Э12С-uATX, ПЕРМ.469555.001 вер. 1: инженерная плата, документации нет. Положения сняты
// с фотографии сверху (плата 244 x 244, повернута задней панелью влево), с точностью в несколько
// мм. Позиционных обозначений на фото почти не видно: детали названы по надписям на плате (GE_BMC,
// SATA0, HDA…), назначение части разъёмов угадано по виду. Слоты PCIe X12, X11, X9 по надписям.
// Процессор в сокете, крышка инженерного образца: кольцо МЦСТ и маркировка гравировкой, третья
// и четвёртая строки на фото не читаются. Датчики не известны: температура МП по аналогии с 1Э8СВ-uATX, у вентиляторов источника нет.
import * as B from "../lib/boardparts.js";

const W = 244;
const H = 244;
const RIGHT = W + 14;
const MEM = [["DIMM0", 141, "канал 0 (по фото)"], ["DIMM1", 150, "канал 1 (по фото)"]];
// PCIe x16 connectors, top to bottom
const PCI = [["X12", 160.3], ["X11", 177.6], ["X9", 220.3]];
const fan = (n) => ({ chan: `FAN[${n}] по надписи на плате, контроллер не известен` });
const FANS = [
  { id: "FAN0", r: [165, 157.5, 13, 6], ...fan(0) },
  { id: "FAN1", r: [183, 157.5, 13, 6], ...fan(1) },
  { id: "FAN4", r: [232, 191, 12, 6.5], ...fan(4) },
  { id: "FAN3", r: [232, 202, 12, 6.5], ...fan(3) },
  { id: "FAN2", r: [232, 212.5, 12, 6.5], ...fan(2) },
];
// headers: id, x, y, columns, rows, what, options
const HEADERS = [
  ["J_TOP1", 83.5, 0.5, 5, 2, "разъём 2 × 5, назначение не известно", { shroud: true }],
  ["J_TOP2", 96.6, 0.5, 5, 2, "разъём 2 × 5, назначение не известно", { shroud: true }],
  ["J_TOP3", 137.5, 0.5, 8, 2, "разъём 2 × 8 (по ширине на фото), назначение не известно", { shroud: true }],
  ["I2C_PMBUS", 13, 197, 5, 1, "I2C PMBus блока питания", { shroud: true, vertical: true }],
  ["HDA", 3, 229, 2, 5, "HDA передней панели"],
  ["USB23", 12, 225, 2, 5, "USB[2], USB[3] передней панели"],
  ["SSC", 21, 230, 5, 2, "Server Signal Connector", { shroud: true }],
  ["I2C_PCIE", 64, 236.5, 5, 1, "I2C PCIe", { shroud: true }],
  ["RS232_BMC", 79, 234, 5, 2, "RS-232 BMC", { shroud: true }],
  ["J_BOT2", 97, 234, 5, 2, "разъём 2 × 5 (по надписям рядом: JTAG или RS-232 МП)", { shroud: true }],
  ["J_BOT3", 115, 234, 5, 2, "разъём 2 × 5, назначение не известно", { shroud: true }],
  ["J_BOT4", 133, 234, 5, 2, "разъём 2 × 5, назначение не известно", { shroud: true }],
  ["PH1", 166, 167.5, 6, 2, "штыревой 2 × 6, назначение не известно"],
  ["PH2", 185, 167.5, 6, 2, "штыревой 2 × 6, назначение не известно"],
  ["FP", 199, 217.5, 12, 2, "штыревой 2 × 12, вероятно лицевая панель"],
];
const HOLES = [[33, 8], [163, 4.5], [238, 4], [8, 165], [158, 165], [237, 165], [8, 208], [159, 229], [237, 240]];

function draw(sc, m) {
  const { plate: PL, txt } = sc;
  const silk = B.SILK;
  txt(PL, 97, 31, "Панель 1Э12С-uATX", 4, silk, "start", 500);
  B.partSticker(sc, m, 97, 33);
  B.holes(sc, HOLES);

  MEM.forEach(([id, y]) => B.dimm(sc, m, id, 61, y, 148, 6, [[RIGHT, y + 3]]));
  PCI.forEach(([id, y]) => B.pcie(sc, m, id, 38, y, 90, 7, [[-14, y + 3.5]]));
  B.sata(sc, m, "SATA1", 46, 38.5, 90);
  B.sata(sc, m, "SATA0", 44, 141, 0);
  B.m2(sc, m, "M2", { x: 43, y: 194, dir: "right", route: [[-14, 205]], end: true });
  B.battery(sc, "BAT", 176, 205);
  const bz = sc.part("BZ", 150, 218);
  sc.cyl(bz, 150, 218, 7, 0, 7, "#1d1e21");
  B.bmc(sc, m, 36, 75);
  B.power(sc, "ATX24", 180, 233.5, 24);
  B.power(sc, "ATX8", 200, 1.7, 8);
  HEADERS.forEach(([id, x, y, c, r, , o]) => B.header(sc, id, x, y, c, r, o));
  ["SW1", "SW2"].forEach((id, i) => B.block(sc, id, 198, 192.5 + i * 12, 17, 8.5, 3, "#d5d6d9"));
  ["S1", "S2"].forEach((id, i) => B.block(sc, id, 220, 193.5 + i * 12.5, 6, 6, 3.5, "#2c2d31"));
  // the VRM's heatsink at the right edge
  B.block(sc, "VRM", 214, 50, 20, 80, 9, "#1b1c1f");
  // the socket's loading plate and the processor in it (an engineering sample: a bare lid, the marks
  // engraved, wider than high); measured on the photo
  B.socket(sc, "FRAME", { x: 69.3, y: 41.4, w: 120.7, h: 80, hole: [86.1, 48.3, 86, 67], screws: [[77.1, 49.3], [77.1, 114.3], [183.1, 57.4], [183.1, 104.7]], pins: [[77.1, 82.1], [128.3, 44.3], [128.3, 118.6], [183.1, 81]] });
  B.soc(sc, "CPU", 89.3, 50, { w: 80.7, h: 64, lw: 67.3, lh: 51.2, es: { lid: [-0.7, -0.7], tag: [163.6, 77, 2.8, 7.2, "100044А"] }, mark: ["Эльбрус-12С", "К1891ВМ058", "LLLLLL.LL.WW", "YYYY"] });
  B.fans(sc, m, FANS);
  // the rear panel, from the top of the board
  const R = B.rearPanel(sc, m);
  R.lan("GE", 0, "LAN 1GE", "1GE", [[-41, 8.35]]);
  R.vga("VGA", 19, [[-41, 34.7]]);
  R.sfp("SFP", 52.5, [[-41, 60]]);
  R.usb("USB", 71);
  R.button("BTN", 113);
  R.uid("UID", 121);
  R.stack("GE_BMC", 132, "LAN BMC · USB ×2", "BMC", [[-41, 140.5]]);

  m.sensors.forEach((s) => sc.tempCloud(s));
}

export const fanText = B.fanText;

export default {
  name: "1Э12С-uATX",
  doc: "ПЕРМ.469555.001, по фотографии",
  size: [W, H],
  cpus: 1,
  cpuName: "Эльбрус-12С",
  // the processor in its frame
  overlaps: [["FRAME", "CPU"]],
  draw,
  fans: FANS,
  memory: Object.fromEntries(MEM.map(([id, , ch]) => [id, ch])),
  sataPorts: { SATA0: 0, SATA1: 1 },
  m2: { M2: 2 },
  net: { GE_BMC: { bmc: true, name: "BMC", sub: "сеть BMC + USB ×2" }, GE: { name: "1GE", sub: "сеть хоста" } },
  // as on the 1Э8СВ-uATX; not checked on this board
  temps: [
    { id: "CPU", title: "Эльбрус-12С", at: [112, 99], z: 2.5, side: "c", r: 40, srcs: /^5-00/, note: "Показан максимум по кристаллу." },
  ],
  gpuCloud: (slotId) => {
    const s = PCI.find(([id]) => id === slotId);
    return s ? [52, s[1] + 7.5] : null;
  },
  nics: {},
  ata: (n) => n - 1,
  usb: { roots: {}, ports: {}, order: {} },
  pcie: { gen: "3.0", slots: Object.fromEntries(PCI.map(([id]) => [id, { roots: [], width: 16 }])) },
  fixed: {
    VGA: ["VGA", "задняя панель"],
    SFP: ["SFP+", "задняя панель"],
    USB: ["USB", "задняя панель"],
    BAT: ["Батарея", "CR2032"],
    BZ: ["Излучатель звука", "внутренний"],
    BTN: ["Кнопка", "на задней панели"],
    BMC: ["BMC", "AST2500, удалённое управление"],
    CPU: ["Эльбрус-12С", "К1891ВМ058, инженерный образец в сокете"],
    FRAME: ["Сокет МП", "прижимная пластина; процессор не распаян, а стоит в сокете"],
    VRM: ["Радиатор", "преобразователи питания МП"],
    ATX24: ["Питание ATX", "24 конт."],
    ATX8: ["Питание +12 В", "8 конт."],
    SW1: ["Микропереключатели", "назначение не известно"],
    SW2: ["Микропереключатели", "назначение не известно"],
    S1: ["Кнопка", "назначение не известно"],
    S2: ["Кнопка", "назначение не известно"],
    ...Object.fromEntries(HEADERS.map(([id, , , , , what]) => [id, [id, what]])),
  },
};
