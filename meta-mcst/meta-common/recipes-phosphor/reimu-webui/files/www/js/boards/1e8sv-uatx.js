// Панель 1Э8СВ-uATX, ТВГИ.469555.445. Положения: рисунки 1, 2 и 9 руководства
// ТВГИ.469555.445РЭ и чертёж платы, мм от левого верхнего угла. approx: на
// чертеже такого нет, место выбрано рядом.
import * as B from "../lib/boardparts.js";

const MEM = [["X46", 48, 15, 147, 5, 3], ["X44", 48, 24, 147, 5, 2], ["X16", 48, 131, 147, 5, 0], ["X45", 48, 140, 147, 5, 1]];
const PCI = [["X31", 43, 159, 88, 7], ["X30", 43, 180, 88, 7], ["X32", 43, 220, 88, 7]];
const SATA = [["X26", 231, 138, 0], ["X20", 209, 101, 1], ["X21", 220, 120, 2], ["X22", 231, 120, 4], ["X23", 220, 138, 5], ["X24", 231, 101, 6], ["X25", 220, 101, 7]];
const FANS = [
  { id: "X37", r: [195, 43, 10, 5], chan: "LM96163 процессора", src: "6-004c", name: "вентилятор", at: [207, 45.5, 3], side: "r" },
  { id: "X38", r: [175, 150, 11, 4], chan: "LM96163 КПИ-2", src: "2-004c", name: "вентилятор", at: [180.5, 152, 3], dy: 1.5 },
  { id: "X39", r: [186, 150, 10, 4], chan: "LM96163 КПИ-2", noTach: "2-004c", at: [191, 150, 3], dy: -1.5 },
  { id: "X40", r: [164, 150, 10, 4], chan: "LM96163 КПИ-2", noTach: "2-004c", at: [169, 150, 3], dy: -1.5 },
  { id: "X5", r: [63, 1, 6, 10], chan: "EMC2305 0, канал 0", src: "2-002e", name: "вентилятор 0" },
  { id: "X6", r: [71, 1, 6, 10], chan: "EMC2305 0, канал 1", src: "2-002e", name: "вентилятор 1" },
  { id: "X41", r: [79, 1, 6, 10], chan: "EMC2305 0, канал 2", src: "2-002e", name: "вентилятор 2" },
  { id: "X54", r: [234, 25, 10, 4], chan: "EMC2305 0, канал 3", src: "2-002e", name: "вентилятор 3" },
  { id: "X55", r: [234, 33, 10, 4], chan: "EMC2305 0, канал 4", src: "2-002e", name: "вентилятор 4" },
  { id: "X56", r: [234, 41, 10, 4], chan: "EMC2305 1, канал 0", src: "2-002c", name: "вентилятор 5" },
  { id: "X57", r: [234, 66, 10, 4], chan: "EMC2305 1, канал 1", src: "2-002c", name: "вентилятор 6" },
  { id: "X58", r: [234, 74, 10, 4], chan: "EMC2305 1, канал 2", src: "2-002c", name: "вентилятор 7" },
  { id: "X59", r: [237, 188, 4, 10], chan: "EMC2305 1, канал 3", src: "2-002c", name: "вентилятор 8" },
  { id: "X60", r: [237, 207, 4, 10], chan: "EMC2305 1, канал 4", src: "2-002c", name: "вентилятор 9" },
];
const MEMROUTE = { X46: [[254, 17.5]], X44: [[205, 30.5], [254, 30.5]], X16: [[205, 136.5], [254, 136.5]], X45: [[205, 160], [254, 160]] };

function draw(sc, m) {
  const { plate: PL, txt } = sc;
  const silk = B.SILK;
  // silkscreen, stickers
  txt(PL, 95, 157.6, "PCIE x8", 2.6, silk);
  txt(PL, 95, 178.6, "PCIE x8", 2.6, silk);
  txt(PL, 95, 218.6, "PCIE x2", 2.6, silk);
  txt(PL, 210, 92.6, "M2 SATA3", 2.4, silk);
  txt(PL, 176, 176.8, "КПИ-2", 3, silk, "middle", 500);
  txt(PL, 142, 226.5, "1Э8СВ-uATX", 7.2, "#a6a8ad", "start", 600);
  B.serialSticker(sc, m, 63, 149.3);
  B.partSticker(sc, m, 92, 229.2);
  // holes: mounting, and around the CPU for the cooler
  B.holes(sc, [[33, 6], [165, 7], [237, 6], [10, 164], [165, 164], [237, 164], [10, 210], [165, 232], [237, 237], ...B.coolerHoles(132, 80)]);
  B.coolerSlots(sc, 132, 80);

  MEM.forEach(([id, x, y, w, h]) => B.dimm(sc, m, id, x, y, w, h, MEMROUTE[id]));
  PCI.forEach(([id, x, y, w, h]) => B.pcie(sc, m, id, x, y, w, h));
  // M.2 SATA X48: the connector and a 2280 module lying up from it
  B.m2(sc, m, "X48", { x: 210, y: 80, route: [[254, 84.5]] });
  SATA.forEach(([id, x, y]) => B.sata(sc, m, id, x, y));
  B.battery(sc, "X42", 99.5, 206.5);
  B.bmc(sc, m, 24, 68);
  B.block(sc, "X19", 30, 234, 16, 6);
  B.cpu(sc, "CPU", 102, 58);
  B.kpi(sc, "KPI", 158, 179);
  B.fans(sc, m, FANS);
  // the rear panel, along the edge as on the drawing: X4 (two USB, LAN over them),
  // the button, VGA, X15, X14, UID
  const R = B.rearPanel(sc, m);
  R.stack("X4", 20, "LAN BMC · USB ×2", "BMC");
  R.button("BTN", 42.5);
  R.vga("X28", 74.6);
  R.lan("X15", 108.8, "LAN GE1", "GE1");
  R.lan("X14", 128, "LAN GE0", "GE0");
  R.uid("UID", 145);

  m.sensors.forEach((s) => sc.tempCloud(s));
}

export const fanText = B.fanText;

export default {
  name: "1Э8СВ-uATX",
  doc: "ТВГИ.469555.445РЭ",
  size: [244, 244],
  draw,
  fans: FANS,
  memory: Object.fromEntries(MEM.map(([id, , , , , ch]) => [id, ch])),
  sataPorts: Object.fromEntries(SATA.map(([id, , , ch]) => [id, ch])),
  m2: { X48: 3 }, // M.2 2280 SATA, канал 3
  cpus: 1,
  // the BMC's port: Redfish says its link; the host's: the agent, by nics below
  net: { X4: { bmc: true, name: "BMC", sub: "сеть BMC + USB 2.0 ×2" }, X15: { name: "GE1", sub: "сеть хоста GE1" }, X14: { name: "GE0", sub: "сеть хоста GE0" } },
  // what the board's sensors say; heat: a halo around a real sensor, r in mm
  temps: [
    { id: "CPU", title: "Процессор Эльбрус-8СВ", at: [148, 96], z: 2.5, side: "c", r: 44, srcs: /^5-00/, note: "Показан максимум по кристаллу." },
    { id: "KPI", title: "КПИ-2", at: [176, 197], z: 9.5, side: "c", r: 30, src: "2-004c", name: "IOHUB Temp" },
    { id: "LM_CPU", title: "LM96163 процессора", at: [200, 55], side: "r", approx: true, src: "6-004c", name: "Internal Temp" },
    { id: "LM_KPI", title: "LM96163 КПИ-2", at: [193, 158], side: "r", approx: true, src: "2-004c", name: "Internal Temp" },
    { id: "UNCORE", title: "Источник +UNCORE", at: [64, 94], side: "l", approx: true, src: "6-0044", name: "температура" },
    { id: "PWR", title: "Power Control", at: [64, 59], side: "l", approx: true, src: "6-0060", name: "температура" },
    { id: "V12_01", title: "Источник +1V2_01", at: [195, 121], side: "l", approx: true, src: "6-0045", name: "температура" },
    { id: "V12_23", title: "Источник +1V2_23", at: [193, 34], side: "l", approx: true, src: "6-0046", name: "температура" },
  ],
  // the cloud of a graphics card's temperature, by its slot's place
  gpuCloud: (slotId) => ({ X31: [40, 166.5], X30: [40, 187.5], X32: [40, 227.5] })[slotId],
  // Рисунок 9: GE0 -> X14, GE1 -> X15. PCI-функция -> GE по порядку; проверено кабелем на плате (2026-11-03: enp1s1f1 в X15)
  nics: { "0000:01:01.0": "X14", "0000:01:01.1": "X15", enp1s1f0: "X14", enp1s1f1: "X15" },
  // AHCI numbers its ports over both controllers: ataN = SATA N-1 (рисунок 9); checked on one: M.2 at ata4
  ata: (n) => n - 1,
  // Рисунок 9: X19 USB01, USB03; X4 USB10, USB12; USB13 is the BMC's. EHCI 01:0a: USB0x, 01:0b: USB1x
  // (checked: the BMC's virtual hub is 4-4). Root hub -> controller, port N -> USBx(N-1).
  // In X4 USB10 is the lower port, USB12 the upper: not in the manual, checked on the board (2026-11-02).
  usb: { roots: { 1: 0, 2: 0, 3: 1, 4: 1 }, ports: { "01": "X19", "03": "X19", 10: "X4", 12: "X4", 13: "BMC" }, order: { X4: ["10", "12"] }, headers: ["X19"] },
  // Слоты по рисунку 9 и шелкографии: x8, x8, x2. Какой порт в каком разъёме: X30 и X31 сказал
  // владелец платы, по видеокарте и NVMe; X32: порты x4, на которых нет ничего встроенного (01:05.0 это BMC)
  pcie: {
    gen: "2.0",
    slots: {
      X30: { roots: ["0000:01:08.0"], width: 8 },
      X31: { roots: ["0000:01:09.0"], width: 8 },
      X32: { roots: ["0000:01:04.0", "0000:01:06.0", "0000:01:07.0"], width: 2, inferred: true },
    },
  },
  fixed: {
    X28: ["X28", "VGA, задняя панель"],
    X42: ["X42", "батарея CR2032"],
    X19: ["X19", "USB 2.0, передняя панель"],
    BTN: ["Кнопка", "на задней панели"],
    BMC: ["BMC", "AST2500, удалённое управление"],
    CPU: ["Эльбрус-8СВ", "микропроцессор · 1891ВМ12Я"],
    KPI: ["КПИ-2", "контроллер периферийных интерфейсов · 1991ВГ2Я"],
  },
};
