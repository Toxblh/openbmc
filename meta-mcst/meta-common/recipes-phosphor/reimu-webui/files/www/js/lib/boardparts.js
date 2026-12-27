// The parts a board is built of: one drawing for each kind of thing that stands on a board,
// a board says only where it stands (js/boards/*.js). All in mm from the board's top left
// corner, as the scene of js/lib/boardscene.js has it. Each part that a live value is
// about takes the model (m) and draws its state and its callout.
import { svgEl as $ } from "./boardscene.js";
import { LID } from "../boards/lid-elbrus-8sv.js";
import { ASPEED_LOGO } from "./chip-aspeed.js";

export const SILK = "#8d9096";
export const clip = (s, n) => s.slice(0, n);
export const fanText = (d) => (d.rpm !== null ? `${Math.round(d.rpm)} об/мин` : `${Math.round(d.pct)} %`);
const stateText = (d) => (d.state === "empty" ? "пусто" : "неизвестно");

// ------------------------------------------------------------------ the plate's own
// holes: mounting ones, and those of a cooler
export function holes(sc, list) {
  list.forEach(([x, y]) => {
    $("circle", { cx: x, cy: y, r: 2.4, fill: "#000", class: "bs-hole" }, sc.plate);
    $("circle", { cx: x, cy: y, r: 3.5, fill: "none", stroke: "#757b80", "stroke-width": 0.6 }, sc.plate);
  });
}
// the cooler of an Эльбрус-8СВ around (cx, cy), its middle: four holes, four slots
export const COOLER = { holes: [[-47, -28], [47, -28], [-47, 28], [47, 28]], slots: [[-39, -39, -43], [39, -39, 43], [-39, 39, 43], [39, 39, -43]] };
export const coolerHoles = (cx, cy) => COOLER.holes.map(([x, y]) => [cx + x, cy + y]);
export function coolerSlots(sc, cx, cy) {
  COOLER.slots.forEach(([dx, dy, a]) => {
    const [x, y] = [cx + dx, cy + dy];
    $("rect", { x: x - 3, y: y - 5, width: 6, height: 10, rx: 3, transform: `rotate(${a} ${x} ${y})`, fill: "#000", stroke: "#85898a", "stroke-width": 0.6 }, sc.plate);
  });
}
// the stickers: "МЦСТ:" with the serial number beside it, the part number; from the FRU
export function serialSticker(sc, m, x, y) {
  $("rect", { x, y, width: 17, height: 6, rx: 0.5, fill: "#2a2b2f" }, sc.plate);
  sc.txt(sc.plate, x + 8.5, y + 4.4, "МЦСТ:", 3, "#d4d5d8", "middle", 600);
  const sn = $("g", { class: "bs-part" }, sc.plate);
  sn.dataset.id = "SN";
  $("rect", { x: x + 19, y, width: 30, height: 6, rx: 0.6, fill: "#ececea" }, sn);
  if (m.board.serial) sc.txt(sn, x + 34, y + 4.3, m.board.serial, 3, "#1d1d1f", "middle", 500);
}
export function partSticker(sc, m, x, y, rot) {
  const pn = $("g", { class: "bs-part", ...(rot ? { transform: `rotate(${rot} ${x} ${y})` } : {}) }, sc.plate);
  pn.dataset.id = "PN";
  $("rect", { x, y, width: 51, height: 6.2, rx: 0.6, fill: "#ececea" }, pn);
  if (m.board.part) sc.txt(pn, x + 25.5, y + 4.4, m.board.part, 2.9, "#1d1d1f", "middle", 500);
}

// ------------------------------------------------------------------ chips
// Эльбрус-8СВ: its textolite of the size of the lid, nothing sticks out on the board; (x, y) its corner
export function cpu(sc, id, x, y) {
  const { part, box, top } = sc;
  const g = part(id, x + 29.5, y + 22);
  box(g, x, y, 59, 44, 0, 1, "#232427");
  box(g, x, y, 59, 44, 1, 1.5, "#b4b6b3");
  const inner = $("g", { transform: `translate(${x} ${y}) scale(0.1475 0.14667)` }, top(g, 2.5));
  const doc = new DOMParser().parseFromString(LID, "image/svg+xml");
  // its drawing as a group: an svg in an svg is a viewport of its own, the camera cannot take it apart
  $("g", { class: "bs-lid", fill: "none" }, inner).append(...document.importNode(doc.documentElement, true).children);
  return g;
}
// an Elbrus on a substrate with its lid over most of it (16С, 12С): w x h of the package, the lid of
// lw x lh in its middle; badge: the model on the lid, mark: the lines under the logo; rot (0, 90, 180,
// 270): how the lid's picture is turned on the board. The picture as on the official renders of the
// 16С and 12С: the logo across most of the lid, the badge over its right end, the marking under it
export function soc(sc, id, x, y, { w, h, lw, lh, badge, mark, rot = 0, es, z = 0 }) {
  const g = sc.part(id, x + w / 2, y + h / 2);
  sc.box(g, x, y, w, h, z, 1.2, "#2f5a3a");
  const sub = sc.top(g, z + 1.2);
  if (es) return esLid(sc, g, sub, x, y, w, h, lw, lh, mark, rot, z, es);
  // the gold pads of the substrate along its sides that the lid leaves open
  const along = lw / w < lh / h; // the substrate shows at the left and right
  for (const side of [0, 1]) for (let i = 0; i < 7; i++) {
    const f = 0.12 + i * 0.12;
    const r = along ? [side ? x + w - 2.2 : x + 1.2, y + h * f, 1, 1.6] : [x + w * f, side ? y + h - 2.2 : y + 1.2, 1.6, 1];
    $("rect", { x: r[0], y: r[1], width: r[2], height: r[3], rx: 0.3, fill: "#c9a94a" }, sub);
  }
  const lx = x + (w - lw) / 2, ly = y + (h - lh) / 2;
  sc.box(g, lx, ly, lw, lh, 1.2, 1.3, "#c9ccc9", "#e3e5e2");
  const t = sc.top(g, 2.5);
  // the picture upright, 400 across; turned onto the lid
  const turned = rot % 180 !== 0;
  const [pw, ph] = turned ? [lh, lw] : [lw, lh];
  const k = pw / 400;
  const H = ph / k;
  const inner = $("g", { transform: `translate(${lx + lw / 2} ${ly + lh / 2}) rotate(${rot}) translate(${-pw / 2} ${-ph / 2}) scale(${k})` }, t);
  const doc = new DOMParser().parseFromString(LID, "image/svg+xml");
  const logo = [...doc.documentElement.children].filter((e) => e.tagName === "g").pop();
  // the logo of the 8СВ's lid is 295 across at its place there: here 340, from 30
  const lg = $("g", { class: "bs-lid", transform: `translate(${30 - 51.92 * 1.153} ${H * 0.31 - 83.33 * 1.153}) scale(1.153)` }, inner);
  lg.append(document.importNode(logo, true));
  const bw = 78, bh = H * 0.12;
  $("rect", { x: 262, y: H * 0.14, width: bw, height: bh, rx: 6, fill: "#505651" }, inner);
  $("text", { x: 262 + bw / 2, y: H * 0.14 + bh * 0.74, "text-anchor": "middle", fill: "#f2f3f0", "font-size": bh * 0.72, "font-weight": 650 }, inner).textContent = badge;
  const mk = $("g", { fill: "#8c938b", "font-size": H * 0.045 }, inner);
  mark.forEach((l, i) => {
    $("text", { x: 36, y: H * (0.64 + i * 0.07) }, mk).textContent = l;
  });
  return g;
}
// an engineering sample's lid (as on ПЕРМ.469555.001): bare, the logo of МЦСТ and the marks engraved,
// the substrate's capacitors along its sides; the picture measured on the photo, mm on a lid 67.3 wide
// with the text along y, read from the bottom; es.lid: its offset from the middle of the substrate
function esLid(sc, g, sub, x, y, w, h, lw, lh, mark, rot, z, es) {
  const [ox, oy] = es.lid || [0, 0];
  for (const cx of [x + 1.4, x + w - 2.2]) for (const f of [0.15, 0.4, 0.6, 0.85]) for (let i = 0; i < 2; i++) {
    $("rect", { x: cx, y: y + h * f + i * 1.3, width: 0.8, height: 0.9, fill: "#b8bcbf" }, sub);
  }
  if (es.tag) {
    // a label on the substrate, its text along y
    const [tx, ty, tw, th, text] = es.tag;
    $("rect", { x: tx, y: ty, width: tw, height: th, fill: "#f1f1ee", stroke: "#222", "stroke-width": 0.2 }, sub);
    $("text", { x: 0, y: 0, transform: `translate(${tx + tw * 0.72} ${ty + th / 2}) rotate(-90)`, "text-anchor": "middle", "font-size": tw * 0.6, fill: "#111" }, sub).textContent = text;
  }
  const lx = x + (w - lw) / 2 + ox, ly = y + (h - lh) / 2 + oy;
  sc.box(g, lx, ly, lw, lh, z + 1.2, 1.3, "#b9b7b2", "#cfccc6");
  const t = sc.top(g, z + 2.5);
  const k = lw / 67.3;
  const p = $("g", { class: "bs-lid", transform: `translate(${lx + lw / 2} ${ly + lh / 2}) rotate(${rot}) scale(${k}) translate(-33.65 ${-lh / k / 2})` }, t);
  const [cx, cy, R, r] = [21.6, 24.55, 9.7, 5.2];
  const pt = (rr, a) => [cx + rr * Math.cos((a * Math.PI) / 180), cy + rr * Math.sin((a * Math.PI) / 180)].map((n) => n.toFixed(2)).join(" ");
  const arc = (a0, a1) => `M${pt(R, a0)}A${R} ${R} 0 0 1 ${pt(R, a1)}L${pt(r, a1)}A${r} ${r} 0 0 0 ${pt(r, a0)}Z`;
  $("path", { d: arc(223, 333) + arc(33, 135), fill: "#6b645d" }, p);
  $("path", { d: `M23.35 24.55L${pt(7.95, -24)}A7.95 7.95 0 0 1 ${pt(7.95, 24)}Z`, fill: "none", stroke: "#4f4a45", "stroke-width": 0.45, "stroke-linejoin": "round" }, p);
  const lines = [[37.9, 5.8, "#57524d"], [45.55, 3.9, "#7a756f"], [50.05, 3.9, "#7a756f"], [54.8, 3.9, "#7a756f"]];
  mark.forEach((l, i) => {
    const [bx, fs, col] = lines[i];
    $("text", { x: 0, y: 0, transform: `translate(${bx} 25.3) rotate(-90)`, "text-anchor": "middle", "font-size": fs, fill: col }, p).textContent = l;
  });
  return g;
}
// the socket of an engineering board: the loading plate with its opening, its screws and pins
export function socket(sc, id, { x, y, w, h, hole, screws, pins }) {
  const g = sc.part(id, x + w / 2, y + h / 2);
  sc.box(g, x, y, w, h, 0, 1, "#b39a80", "#c9ad92");
  const t = sc.top(g, 1);
  const [hx, hy, hw, hh] = hole;
  $("rect", { x: hx, y: hy, width: hw, height: hh, rx: 2.2, fill: "#16261e", stroke: "#8f7d68", "stroke-width": 0.4 }, t);
  pins.forEach(([px, py]) => $("circle", { cx: px, cy: py, r: 0.9, fill: "#d8d9d6", stroke: "#8b8f90", "stroke-width": 0.25 }, t));
  screws.forEach(([sx, sy]) => {
    $("circle", { cx: sx, cy: sy, r: 2.1, fill: "#4a4b4c" }, t);
    sc.cyl(g, sx, sy, 1.5, 1, 0.8, "#a9adb0");
  });
  return g;
}
// КПИ-2 with its pin heatsink
export function kpi(sc, id, x, y) {
  const g = sc.part(id, x + 18, y + 18);
  sc.box(g, x, y, 36, 36, 0, 2.5, "#45474b");
  // the far pins first: the view looks from the rear panel's side of the board
  for (let i = 5; i >= 0; i--) for (let j = 0; j < 6; j++) sc.box(g, x + 1.6 + i * 6, y + 1.6 + j * 6, 3.2, 3.2, 2.5, 7, "#52545a");
  return g;
}
// the AST2500, and the BMC's load in a cloud under it; id: another part's name for a board where the
// chip is only a video controller (the 1Э8СВ-uATX .483)
export function bmc(sc, m, x, y, id = "BMC") {
  const g = sc.part(id, x + 9.5, y + 9);
  sc.box(g, x, y, 19, 18, 0, 2, "#141517");
  const t = sc.top(g, 2);
  $("path", { d: ASPEED_LOGO, fill: "#e8e9ea", "fill-rule": "evenodd", transform: `translate(${x + 1.9} ${y + 4.2}) scale(.152)` }, t);
  sc.txt(t, x + 9.5, y + 12.6, "AST2500", 2.3, "#e8e9ea", "middle", 500);
  if (m.bmcLoad) sc.valueCloud("B:load", "BMC", [x + 9.5, y + 22, 0], "c", 0, `LA ${m.bmcLoad[0].toFixed(2)}`);
  return g;
}
// a chip with no heatsink: a flat square, a mark at pin 1
export function chip(sc, id, x, y, w, h, name) {
  const g = sc.part(id, x + w / 2, y + h / 2);
  sc.box(g, x, y, w, h, 0, 1.2, "#1a1b1e");
  const t = sc.top(g, 1.2);
  $("circle", { cx: x + 1.6, cy: y + 1.6, r: 0.6, fill: "#3c3d41" }, t);
  if (name) sc.txt(t, x + w / 2, y + h / 2 + 0.8, name, Math.min(2.3, w / 7), "#8e9095", "middle", 500);
  return g;
}

// a chip whole under a metal lid, as on the photo of the E1C-mITX (Эльбрус-1С+, КПИ-2): no substrate
// seen, a raised square in the lid, engraved on it the boxed logo, «МЦСТ», «ЭЛЬБРУС» and the marking
// lines. w: the side; rot (0, 90, 180, 270): how the engraving is turned (0: upright)
export function lidChip(sc, id, x, y, w, { lines = [], rot = 0, z = 0 } = {}) {
  const g = sc.part(id, x + w / 2, y + w / 2);
  sc.box(g, x, y, w, w, z, 2.2, "#c3c4c0", "#d2d3cf");
  const t = sc.top(g, z + 2.2);
  const m = w * 0.1;
  $("rect", { x: x + m, y: y + m, width: w - 2 * m, height: w - 2 * m, rx: 1.2, fill: "#d9dad6", stroke: "#b3b4b0", "stroke-width": 0.35 }, t);
  // the engraving drawn upright on a 100 x 100 square, turned onto the lid
  const k = (w - 2 * m) / 100;
  const p = $("g", { class: "bs-lid", transform: `translate(${x + w / 2} ${y + w / 2}) rotate(${rot}) scale(${k}) translate(-50 -50)` }, t);
  const ink = "#a9aaa6";
  $("rect", { x: 10, y: 22, width: 15, height: 15, fill: "none", stroke: ink, "stroke-width": 1.6 }, p);
  $("path", { d: "M13.5 25V34H21.5V25M17.5 25V34M13.5 25H23", fill: "none", stroke: ink, "stroke-width": 1.4 }, p);
  $("text", { x: 28, y: 36.5, "font-size": 17, "font-weight": 600, fill: ink }, p).textContent = "МЦСТ";
  $("text", { x: 28, y: 46, "font-size": 8.6, "font-weight": 600, fill: ink, "letter-spacing": 0.4 }, p).textContent = "ЭЛЬБРУС";
  lines.forEach((l, i) => {
    $("text", { x: 50, y: 59 + i * 10, "font-size": 8.4, "text-anchor": "middle", fill: "#b5b6b2" }, p).textContent = l;
  });
  return g;
}

// ------------------------------------------------------------------ connectors
// a memory slot along x; route: the callout's way to its label, from its right end, or its left (end)
export function dimm(sc, m, id, x, y, w, h, route, end) {
  const d = m.mem.slots[id];
  const g = sc.part(id, x + w / 2, y + h / 2);
  const busy = d.state === "busy";
  sc.box(g, x, y, w, h, 0, 7.5, "#232427");
  sc.slot(sc.top(g, 7.5), x, y, w, h, 0.42, busy, true);
  if (busy) sc.card(g, x + 3, y + h / 2 - 0.5, w - 6, 7.5, 6, "#2b2c30", `${d.size} ГБ`);
  const s = busy ? `${d.size} ГБ` : stateText(d);
  sc.label(id, [end ? x : x + w, y + h / 2, 7.5], route, `${id} · ${s}`, `${id} · ${busy ? `${d.size} ГБ` : "—"}`, { dim: !busy, end: !!end });
  return g;
}
// a PCI Express slot along x: the lit part and a card as long as the lanes in use; the callout to the left
export function pcie(sc, m, id, x, y, w, h, route) {
  const d = m.pcie[id];
  const g = sc.part(id, x + w / 2, y + h / 2);
  const busy = d.state === "busy";
  sc.box(g, x, y, w, h, 0, 11, "#232427");
  sc.slot(sc.top(g, 11), x, y, w, h, 0.14, busy ? d.width / d.slot : 0, false);
  let full;
  let short;
  if (busy) {
    const len = ((w - 3) * d.width) / d.slot;
    sc.card(g, x + 1.5, y + h / 2 - 0.5, len, 11, 10, d.kind === "gpu" ? "#34363b" : "#2b3330", `${d.short} · x${d.width}`);
    full = `${id} · x${d.width}${d.width !== d.slot ? ` из x${d.slot}` : ""} · ${d.dev}`;
    short = `${id} · x${d.width}/x${d.slot}`;
  } else {
    full = `${id} · x${d.slot} · ${stateText(d)}`;
    short = `${id} · x${d.slot}`;
  }
  sc.label(id, [x, y + h / 2, 11], route || [[-10, y + h / 2]], full, short, { end: true, dim: !busy });
  return g;
}
// M.2 2280: its connector and the module lying from it. o: x, y: the connector's corner;
// up: the module goes up (to smaller y) from a connector along x, else to the right of one along y
export function m2(sc, m, id, o) {
  const d = m.m2[id];
  const busy = d.state === "busy";
  const L = 80.5; // the module from the connector's middle to its far end
  const up = o.dir !== "right"; // along y: "up", or "down" from the connector
  const down = o.dir === "down";
  const [w, h] = up ? [22, 9] : [9, 22];
  const { x, y } = o;
  const g = up ? sc.part(id, x + w / 2, down ? y + 30 : y - 30) : sc.part(id, x + L / 2, y + h / 2);
  sc.box(g, x, y, w, h, 0, 3, "#131416");
  sc.slot(sc.top(g, 3), x, y, w, h, 0.3, busy, false);
  if (busy) {
    const t = up ? null : sc.top(g, 3.5);
    if (up) {
      const y0 = down ? y + 4.5 : y + 4.5 - L;
      // the far end: the screw; the chips from it, as on a module the other way round
      const far = (d, hh) => (down ? y0 + L - d - hh : y0 + d);
      // from the level of the connector's top: a side going lower would be drawn over its opening
      sc.box(g, x, y0, w, L, 3, 0.5, "#1b1c1f");
      const t2 = sc.top(g, 3.5);
      $("rect", { x: x + 3.5, y: far(12, 40), width: 15, height: 40, rx: 0.8, fill: "#303135" }, t2);
      $("rect", { x: x + 3.5, y: far(58, 9), width: 15, height: 9, rx: 0.5, fill: "#3a3b40" }, t2);
      $("circle", { cx: x + w / 2, cy: far(2.5, 0), r: 1.2, fill: "#000", stroke: "#6e706d", "stroke-width": 0.3 }, t2);
      // along the module; in the views from the side from the top corner down, so not upside down
      $("text", { "font-size": 2.8, fill: "#a0a2a7", "text-anchor": "middle", "font-weight": 500, transform: `translate(${x + 12} ${y0 + 32}) rotate(-90)` }, sc.only($("g", {}, t2), false)).textContent = clip(d.short, 22);
      $("text", { "font-size": 2.8, fill: "#a0a2a7", "text-anchor": "middle", "font-weight": 500, transform: `translate(${x + 10} ${y0 + 32}) rotate(90)` }, sc.only($("g", {}, t2), true)).textContent = clip(d.short, 22);
    } else {
      const x1 = x + 4.5 + L;
      sc.box(g, x + 4.5, y, L, h, 3, 0.5, "#1b1c1f");
      $("rect", { x: x1 - 52, y: y + 3.5, width: 40, height: 15, rx: 0.8, fill: "#303135" }, t);
      $("rect", { x: x1 - 67, y: y + 3.5, width: 9, height: 15, rx: 0.5, fill: "#3a3b40" }, t);
      $("circle", { cx: x1 - 2.5, cy: y + h / 2, r: 1.2, fill: "#000", stroke: "#6e706d", "stroke-width": 0.3 }, t);
      sc.txt(t, x1 - 32, y + h / 2 + 1, clip(d.short, 22), 2.8, "#a0a2a7", "middle", 500);
    }
  }
  const anc = up ? [x + w, y + 4.5, 3] : [x + w / 2, y + h, 3];
  sc.label(id, anc, o.route, busy ? `${id} · ${d.dev} · ${d.size}` : `${id} · ${stateText(d)}`, busy ? `${id} · ${d.size}` : `${id} · —`, { dim: !busy, end: !!o.end });
  return g;
}
// SATA, as on the photo: 6 x 15, the key at the top; rot (0, 90, 180, 270) turns it around its middle,
// (x, y) the corner of what it takes on the board. A short cable straight up in a port with a disk
export function sata(sc, m, id, x, y, rot = 0) {
  const busy = m.sata[id].state === "busy";
  const side = rot % 180 !== 0;
  const [W, H] = side ? [15, 6] : [6, 15];
  const [cx, cy] = [x + W / 2, y + H / 2];
  const g = sc.part(id, cx, cy);
  const r = (w, h) => (side ? [h, w] : [w, h]);
  const at = (w, h) => {
    const [a, b] = r(w, h);
    return [cx - a / 2, cy - b / 2, a, b];
  };
  sc.box(g, ...at(6, 15), 0, 5, "#0e0e10");
  const t0 = sc.top(g, 5);
  // drawn standing, at its place turned
  const t = rot ? $("g", { transform: `rotate(${rot} ${cx} ${cy})` }, t0) : t0;
  const [X, Y] = [cx - 3, cy - 7.5];
  $("path", { d: `M${X + 0.9},${Y}H${X + 5.1}L${X + 6},${Y + 0.9}V${Y + 15}H${X}V${Y + 0.9}Z`, fill: "#17181a", stroke: busy ? "#8a8c90" : "#3c3d41", "stroke-width": 0.2 }, t);
  $("rect", { x: X + 0.9, y: Y + 1.1, width: 4.2, height: 12.6, rx: 0.3, fill: "#050506", stroke: busy ? "#8a8c90" : "#2c2d30", "stroke-width": 0.2 }, t);
  $("path", { d: `M${X + 1.8},${Y + 2.5}H${X + 4.2}V${Y + 12.6}H${X + 3.3}V${Y + 3.4}H${X + 1.8}Z`, fill: busy ? "#c4c6ca" : "#6a6c71" }, t);
  if (busy) {
    sc.box(g, ...at(4, 11), 5, 3, "#2c2e32");
    sc.box(g, ...at(1.6, 3), 8, 12, "#1f2024");
  }
  return g;
}
// the battery
export function battery(sc, id, cx, cy) {
  const g = sc.part(id, cx, cy);
  sc.cyl(g, cx, cy, 10, 0, 3.2, "#b9bbb8");
  const t = sc.top(g, 3.2);
  sc.txt(t, cx, cy - 2, "+", 4, "#4a4c4b", "middle", 700);
  sc.txt(t, cx, cy + 4, "CR2032", 2.6, "#6b6d6c", "middle", 500);
  return g;
}
// a plain block: a header in its housing, a jumper block
export function block(sc, id, x, y, w, h, hh = 5, col = "#2c2d31") {
  const g = sc.part(id, x + w / 2, y + h / 2);
  sc.box(g, x, y, w, h, 0, hh, col);
  return g;
}
// a pin header: its housing, the pins in it at 2.54 mm; cols along the longer side
export function header(sc, id, x, y, cols, rows, o = {}) {
  const p = o.pitch || 2.54;
  const along = o.vertical ? [rows, cols] : [cols, rows];
  const [w, h] = [along[0] * p + 0.6, along[1] * p + 0.6];
  const g = sc.part(id, x + w / 2, y + h / 2);
  const hh = o.shroud ? 6 : 2.5;
  sc.box(g, x, y, w, h, 0, hh, o.col || "#1d1e21");
  const t = sc.top(g, hh);
  if (o.shroud) $("rect", { x: x + 0.5, y: y + 0.5, width: w - 1, height: h - 1, fill: "#0e0e10" }, t);
  for (let i = 0; i < along[0]; i++) for (let j = 0; j < along[1]; j++) {
    $("rect", { x: x + 0.3 + i * p + p / 2 - 0.32, y: y + 0.3 + j * p + p / 2 - 0.32, width: 0.64, height: 0.64, fill: "#c9b26a" }, t);
  }
  return g;
}
// a power connector of an ATX supply: 4.2 mm, two rows, the latch on one long side
export function power(sc, id, x, y, pins, vertical, latchNear) {
  const n = pins / 2;
  const [w, h] = vertical ? [9.6, n * 4.2 + 1] : [n * 4.2 + 1, 9.6];
  const g = sc.part(id, x + w / 2, y + h / 2);
  // the latch: on the side at y = 0 of one along x, at x = 0 of one along y. The side views look from
  // the corner at x = 0, y = H: a latch on the far side is behind the body, drawn before it
  const [lx, ly, lw, lh] = vertical ? [x - 1.6, y + h / 2 - 2, 1.6, 4] : [x + w / 2 - 2, y - 1.6, 4, 1.6];
  // latchNear (along x only): the latch on the side at y = h instead, in front of the body
  if (!vertical && !latchNear) sc.box(g, lx, ly, lw, lh, 3, 5, "#bfc0c4");
  sc.box(g, x, y, w, h, 0, 9, "#d3d4d8");
  if (vertical) sc.box(g, lx, ly, lw, lh, 3, 5, "#bfc0c4");
  if (!vertical && latchNear) sc.box(g, lx, y + h, lw, lh, 3, 5, "#bfc0c4");
  const t = sc.top(g, 9);
  for (let i = 0; i < n; i++) for (let j = 0; j < 2; j++) {
    const [px, py] = vertical ? [x + 1 + j * 4.2, y + 0.5 + i * 4.2] : [x + 0.5 + i * 4.2, y + 1 + j * 4.2];
    $("rect", { x: px + 0.35, y: py + 0.35, width: 3.5, height: 3.5, rx: 0.6, fill: "#1b1c1f" }, t);
  }
  return g;
}

// ------------------------------------------------------------------ fans
// a fan header with a fan glyph, its speed in a cloud; dim when nothing is connected
export function fans(sc, m, list) {
  list.forEach((f) => {
    const [x, y, w, h] = f.r;
    const d = m.fans[f.id] || {};
    const g = sc.part(f.id, x + w / 2, y + h / 2);
    if (!d.conn) g.setAttribute("opacity", 0.35);
    sc.box(g, x, y, w, h, 0, 3, d.conn ? "#d3d4d8" : "#7c7d82");
    if (d.conn) {
      // on a large board, drawn smaller, the glyph keeps the size it has on the 1Э8СВ-uATX
      const r = (Math.min(w, h) * 0.48) / (sc.fit || 1);
      sc.fanGlyph(sc.top(g, 3), x + w / 2, y + h / 2, r, d.rpm !== null ? d.rpm : (d.pct || 0) * 25);
      // on a large board, drawn smaller, a cloud above a header would hide it: at the right edge the cloud
      // goes left of it, at the top edge under it, over the board
      const big = (sc.fit || 1) < 1 && !f.at;
      const right = big && x + w > sc.size[0] - 20;
      const top = big && !right && y < 20;
      const at = f.at || (right ? [x - 1, y + h / 2, 3] : top ? [x + w / 2, y + h + 3, 3] : [x + w / 2, y - 2, 3]);
      sc.valueCloud(`F:${f.id}`, f.id, at, right ? "l" : f.side, f.dy, fanText(d), [Math.min(x, x + w / 2 - r), Math.min(y, y + h / 2 - r), Math.max(w, 2 * r), Math.max(h, 2 * r)]);
    }
  });
}

// ------------------------------------------------------------------ the rear panel
// a D-sub, RJ45, USB on a port's face: u along the edge, v up from the board.
// Each kind of connector has one size, here, in mm, by its standard: a port says only where
// it is. RJ45 opening, USB-A opening; VGA as drawn in the manual: shell, opening, screw posts.
export const JACK = { rj45: { w: 11.7, h: 8.2 }, usb: { w: 12.5, h: 5.1 }, vga: { w: 18.3, h: 9.8, openW: 14.7, openH: 7.2, screws: 25, post: 2.8, hole: 1.2 } };

function rj(g, cu, y, link) {
  const { w, h } = JACK.rj45, x = cu - w / 2;
  $("rect", { x, y, width: w, height: h, rx: 0.5, fill: "#121315" }, g);
  for (let i = 0; i < 8; i++) $("rect", { x: x + w * 0.2 + i * (w * 0.6 / 7) - 0.15, y: y + h - 2.2, width: 0.3, height: 1.6, fill: "#c9b26a" }, g);
  $("rect", { x: x + w / 2 - 2, y, width: 4, height: 1.4, fill: "#2a2b2e" }, g);
  $("rect", { x: x + 0.6, y: y + h + 0.6, width: 1.6, height: 1, rx: 0.2, fill: link ? "#30d158" : "#3a3b3e" }, g);
  $("rect", { x: x + w - 2.2, y: y + h + 0.6, width: 1.6, height: 1, rx: 0.2, fill: link ? "#ff9f0a" : "#3a3b3e" }, g);
}
function usb(g, cu, y) {
  const { w, h } = JACK.usb, x = cu - w / 2;
  $("rect", { x, y, width: w, height: h, rx: 0.4, fill: "#121315" }, g);
  $("rect", { x: x + 1.4, y: y + h * 0.52, width: w - 2.8, height: h * 0.3, fill: "#3a3b3e" }, g);
}
// the D of a shell: the wide side at +y, the corners round
function dShape(cx, cy, w, h, r) {
  const hw = w / 2 + 0.35, hh = h / 2, n = hw - 1.1; // the curve of a corner falls short of its point
  const pts = [[hw, hh], [n, -hh], [-n, -hh], [-hw, hh]].map(([x, y]) => [cx + x, cy + y]);
  const toward = (p, q) => { const l = Math.hypot(q[0] - p[0], q[1] - p[1]); return [p[0] + (q[0] - p[0]) * r / l, p[1] + (q[1] - p[1]) * r / l]; };
  return pts.map((p, i) => {
    const a = toward(p, pts[(i + 3) % 4]), b = toward(p, pts[(i + 1) % 4]);
    return `${i ? "L" : "M"}${a[0]},${a[1]}Q${p[0]},${p[1]} ${b[0]},${b[1]}`;
  }).join("") + "Z";
}
function vga(g, cx, cy) {
  const J = JACK.vga;
  $("path", { d: dShape(cx, cy, J.w, J.h, 3.4), fill: "#b4b6b3", stroke: "#6e706d", "stroke-width": 0.25 }, g);
  $("path", { d: dShape(cx, cy, J.openW, J.openH, 2.4), fill: "#121315" }, g);
  [[2, -4.58], [0, -3.435], [-2, -4.58]].forEach(([dy, x0]) => {
    for (let i = 0; i < 5; i++) $("circle", { cx: cx + x0 + i * 2.29, cy: cy + dy, r: 0.45, fill: "#8e9095" }, g);
  });
  [-1, 1].forEach((d) => {
    $("circle", { cx: cx + d * J.screws / 2, cy, r: J.post, fill: "#a8aaac", stroke: "#6e706d", "stroke-width": 0.25 }, g);
    $("circle", { cx: cx + d * J.screws / 2, cy, r: J.hole, fill: "#1d1e20" }, g);
  });
}
const led = (g, u, v, on, col) => {
  if (on) $("circle", { cx: u, cy: v, r: 2.6, fill: col, opacity: 0.35 }, g);
  $("circle", { cx: u, cy: v, r: 1.2, fill: on ? col : "#3a3b3e" }, g);
};

// The rear panel along the board's edge at x = 0. From above: the bodies as they are, on them from
// the edge the port itself in its size (its height lies along x). y: where a port's body starts.
export function rearPanel(sc, m) {
  const { part, box, left, top, only, label } = sc;
  const N = m.net;
  const USB1_Z = 3.3; // the first USB of a stack over the board; the openings of single LANs at the same height
  const port = (id, y, depth, h, hh, face, fromAbove, col = "#8e9093") => {
    const g = part(id, depth / 2, y + h / 2);
    box(g, 0, y, depth, h, 0, hh, col);
    face(only(left(g, 0), true));
    (fromAbove || face)($("g", { transform: "matrix(0 1 1 0 1 0)" }, only(top(g, hh), false)));
    return g;
  };
  // a cable in a LAN port with a link: a plug at the edge, a short cord out
  const plug = (g, cu, z, hh, v) => {
    const { w, h } = JACK.rj45, u = cu - w / 2;
    const a = only($("g", {}, g), true);
    box(a, -7, u + 0.6, 7, w - 1.2, z + 0.5, h - 1, "#d9dadd");
    box(a, -22, u + w / 2 - 1.3, 15, 2.6, z + h / 2 - 1.3, 2.6, "#c2c4c8");
    const t = only(top(g, hh), false);
    const fr = 0.8;
    $("rect", { x: 1 + v, y: u, width: h, height: w, rx: 0.5, fill: "#121315" }, t);
    $("rect", { x: 1 + v + fr, y: u + fr, width: h - 2 * fr, height: w - 2 * fr, rx: 0.5, fill: "#d9dadd" }, t);
    $("rect", { x: -22, y: u + w / 2 - 1.3, width: 23 + v + h * 0.3, height: 2.6, fill: "#b5b7bb" }, t);
    $("rect", { x: 1 + v + h * 0.3, y: u + w * 0.3, width: h * 0.4, height: w * 0.4, rx: 0.3, fill: "#b5b7bb" }, t);
  };
  // a USB cable; dy: its cord from above moved aside from the LAN one
  const usbPlug = (g, cu, z, hh, v, dy) => {
    const { w, h } = JACK.usb, u = cu - w / 2;
    const a = only($("g", {}, g), true);
    box(a, -6, u + 1, 6, w - 2, z + 0.4, h - 0.8, "#2c2e32");
    box(a, -20, u + w / 2 - 1, 14, 2, z + h / 2 - 1, 2, "#3a3c41");
    const t = only(top(g, hh), false);
    $("rect", { x: 1 + v, y: u, width: h, height: w, rx: 0.4, fill: "#2c2e32", stroke: "#8a8c90", "stroke-width": 0.25 }, t);
    $("rect", { x: 1 + v + h * 0.3, y: u + w * 0.25, width: h * 0.4, height: w * 0.5, rx: 0.2, fill: "#6a6c71" }, t);
    $("rect", { x: -20, y: u + w / 2 + dy - 1, width: 21 + v + h * 0.6, height: 2, fill: "#6a6c71" }, t);
  };
  const lanLabel = (id, y, z, name, short, route) => {
    const d = N[id];
    const s = !d.known ? "неизвестно" : d.link ? (d.speed ? `${d.speed} Мбит/с` : "линк есть") : "нет линка";
    label(id, [d.link ? -22 : 0, y, z], route || [[-30, y]], `${name} · ${s}`, short, { end: true, dot: d.known ? (d.link ? "on" : "off") : null, dim: !d.link });
  };
  return {
    // two USB under an RJ45, as one part (on the 1Э8СВ X4: USB0/1 and the BMC's LAN)
    stack(id, y, name, short, route) {
      const u = y + 8.5, H = JACK.usb.h, gap = 1; // from above the three lie side by side from the edge
      const g = port(id, y, 26, 17, 30.5, (f) => { usb(f, u, USB1_Z); usb(f, u, 11.4); rj(f, u, 20.3, N[id].link); },
        (f) => { usb(f, u, 0); usb(f, u, H + gap); rj(f, u, 2 * (H + gap), N[id].link); });
      const us = m.usb[id] || [];
      if (us[0]) usbPlug(g, u, USB1_Z, 30.5, 0, 3.1);
      if (us[1]) usbPlug(g, u, 11.4, 30.5, H + gap, -3.1);
      if (N[id].link) plug(g, u, 20.3, 30.5, 2 * (H + gap));
      lanLabel(id, u, 24, name, short, route);
      return g;
    },
    // a single RJ45: the openings at the height of the stack's first USB
    lan(id, y, name, short, route) {
      const cu = y + 16.7 / 2;
      const g = port(id, y, 21, 16.7, 14, (f) => rj(f, cu, USB1_Z, N[id].link), (f) => rj(f, cu, 0, N[id].link));
      if (N[id].link) plug(g, cu, USB1_Z, 14, 0);
      lanLabel(id, cu, 9, name, short, route);
      return g;
    },
    vga(id, y, route) {
      const c = y + 15.7;
      const g = port(id, y, 15, 31.4, 13, (f) => vga($("g", { transform: "translate(0 5.8)" }, f), c, 0), (f) => vga($("g", { transform: `translate(0 ${JACK.vga.h / 2})` }, f), c, 0));
      label(id, [0, c, 5.6], route || [[-30, c]], "VGA", "VGA", { end: true });
      return g;
    },
    // a single USB-A lying flat
    usb(id, y) {
      const u = y + 7;
      const g = port(id, y, 14, 14, 7.2, (f) => usb(f, u, 1), (f) => usb(f, u, 1));
      if ((m.usb[id] || [])[0]) usbPlug(g, u, 1, 7.2, 1, 0);
      return g;
    },
    // an SFP+ cage: a long box into the board, the opening at the edge
    sfp(id, y, route, full = "SFP+ · SFI", short = "SFP+") {
      const c = y + 7.5;
      const face = (f) => {
        $("rect", { x: y + 0.6, y: 0.6, width: 13.8, height: 9, rx: 0.4, fill: "#b9bbbe" }, f);
        $("rect", { x: y + 1.6, y: 1.6, width: 11.8, height: 7, rx: 0.3, fill: "#121315" }, f);
        $("rect", { x: y + 4, y: 6.2, width: 7, height: 1, fill: "#3a3b3e" }, f);
      };
      const g = port(id, y, 35, 15, 10.2, face, (f) => {
        $("rect", { x: y + 0.6, y: 0, width: 13.8, height: 35, fill: "#a9abae" }, f);
        for (let i = 0; i < 6; i++) $("rect", { x: y + 3, y: 6 + i * 4.5, width: 9, height: 1.6, rx: 0.8, fill: "#8a8c90" }, f);
      });
      label(id, [0, c, 5], route || [[-30, c]], full, short, { end: true, dim: true });
      return g;
    },
    button(id, y) {
      const btn = (cy) => (f) => $("circle", { cx: y + 4.1, cy, r: 1.9, fill: "#121315", stroke: "#6e706d", "stroke-width": 0.3 }, f);
      return port(id, y, 6, 8.2, 4.7, btn(2.4), btn(1.9));
    },
    // two USB-A one over the other, no RJ45 (1Э8СВ-uATX .483, 1Э2С3-uATX, E1C-mITX): the body as
    // drawn in those manuals, 15 along the edge, 16 high; lower, upper as m.usb[id] lists them
    usb2(id, y, depth = 16) {
      const u = y + 7.5, H = JACK.usb.h, gap = 1, z2 = 10.6;
      const g = port(id, y, depth, 15, 16.3, (f) => { usb(f, u, USB1_Z); usb(f, u, z2); }, (f) => { usb(f, u, 0); usb(f, u, H + gap); });
      const us = m.usb[id] || [];
      if (us[0]) usbPlug(g, u, USB1_Z, 16.3, 0, 1.6);
      if (us[1]) usbPlug(g, u, z2, 16.3, H + gap, -1.6);
      return g;
    },
    // HDMI type A: the shell 15 x 5.6 with its lower corners cut, the tongue in it
    hdmi(id, y, route, depth = 12) {
      const c = y + 7.6;
      const shell = (f, v) => {
        const [w, h, k] = [15, 5.6, 1.6];
        const x0 = c - w / 2;
        $("path", { d: `M${x0},${v}H${x0 + w}V${v + h - k}L${x0 + w - k},${v + h}H${x0 + k}L${x0},${v + h - k}Z`, fill: "#b4b6b3", stroke: "#6e706d", "stroke-width": 0.25 }, f);
        $("path", { d: `M${x0 + 0.6},${v + 0.6}H${x0 + w - 0.6}V${v + h - k - 0.2}L${x0 + w - k - 0.2},${v + h - 0.6}H${x0 + k + 0.2}L${x0 + 0.6},${v + h - k - 0.2}Z`, fill: "#121315" }, f);
        $("rect", { x: x0 + 2.2, y: v + 1.6, width: w - 4.4, height: 1.5, rx: 0.2, fill: "#2a2b2e" }, f);
      };
      const g = port(id, y, depth, 15.2, 6.2, (f) => shell(f, 0.3), (f) => shell(f, 0.3));
      label(id, [0, c, 3], route || [[-30, c]], "HDMI", "HDMI", { end: true });
      return g;
    },
    // 3.5 mm audio jacks, one over the other (cols: their rings, lower first), or one alone; the
    // body black. w along the edge, hh high, as the manual draws it
    audio(id, y, cols, w = 13.5, hh = 26, depth = 11) {
      const n = cols.length;
      const u = y + w / 2;
      const step = hh / n;
      const face = (f) => cols.forEach((col, i) => {
        const v = step * (i + 0.5);
        $("circle", { cx: u, cy: v, r: Math.min(3.2, step * 0.42), fill: col }, f);
        $("circle", { cx: u, cy: v, r: 1.8, fill: "#0b0b0c" }, f);
      });
      // from above only the body's top: the jacks look out of the edge
      return port(id, y, depth, w, hh, face, () => {}, "#25262a");
    },
    uid(id, y) {
      const face = (y0, h, v) => (f) => {
        $("rect", { x: y + 0.6, y: y0, width: 8.8, height: h, fill: "#6f7175" }, f);
        led(f, y + 5, v, m.uid.on, "#0a84ff");
      };
      return port(id, y, 6.5, 10, 6.5, face(0.6, 5.3, 3.2), face(0, 5, 2.5));
    },
  };
}
