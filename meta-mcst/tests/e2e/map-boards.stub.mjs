// Every board with a map, "all in": each slot, port and header taken, each fan turning, each link up, the
// UID lit; in each view. What a look at the drawing finds without a person:
//   - no page errors;
//   - no two parts take the same place on the board (unless the board says they do: `overlaps`);
//   - no hole, sticker or silkscreen text under a part;
//   - nothing past the edge of the board but the rear panel.
// Screenshots of every view for a person, at twice the pixels.
//
//     node map-boards.stub.mjs [SHOTS_DIR] [board.js ...]   # WWW: the web tree, CHROME: chromium
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const HERE = path.dirname(new URL(import.meta.url).pathname);
const WWW = process.env.WWW || path.join(HERE, "../../meta-common/recipes-phosphor/reimu-webui/files/www");
const FIX = JSON.parse(fs.readFileSync(process.env.FIXTURE || path.join(HERE, "map-fixture.json"), "utf8"));
const ORIGIN = "http://reimu.test";
const P = "/xyz/openbmc_project/reimu";
const LED = "/xyz/openbmc_project/led/groups/enclosure_identify";

let failed = 0;
const check = (c, what) => { console.log(`${c ? "PASS" : "FAIL"} ${what}`); if (!c) failed++; };
const clone = (o) => JSON.parse(JSON.stringify(o));

const HARNESS = `<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/css/reimu.css"></head><body style="padding:12px;overflow:auto;height:auto">
<div id="toasts"></div><main id="page"></main>
<script type="module">import { mount } from "./js/pages/map.js"; mount(document.getElementById("page"));</script></body></html>`;

const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined });

const SHOTS = process.argv[2];
const ONLY = process.argv.slice(3);
const REFS = Object.fromEntries((process.env.REFS || "").split(",").filter(Boolean).map((x) => x.split("=")));

// the model with everything in: map.js as it is, its buildModel wrapped
const FULL = `
function buildModel(...a) {
  const m = buildModel0(...a);
  Object.values(m.mem.slots).forEach((d) => Object.assign(d, { state: "busy", size: 32 }));
  m.mem.total = 32 * Object.keys(m.mem.slots).length;
  Object.entries(m.pcie).forEach(([id, d], i) => Object.assign(d, { state: "busy", kind: i ? "other" : "gpu", dev: "Тестовая карта " + id, short: "Карта " + id, width: d.slot || 8, gts: 8 }));
  for (const o of [m.sata, m.m2]) Object.entries(o).forEach(([id, d]) => Object.assign(d, { state: "busy", dev: "Тестовый диск " + id, short: "Диск", size: "1 ТБ", name: "sd" + id }));
  Object.values(m.net).forEach((d) => Object.assign(d, { known: true, link: true, speed: 1000, ip: "192.0.2.1" }));
  for (const id of [...Object.keys(m.net), ...Object.keys(board.fixed)]) m.usb[id] = [{ product: "USB" }, { product: "USB" }];
  m.uid.on = true;
  Object.entries(m.fans).forEach(([id, f], i) => Object.assign(f, { conn: true, rpm: 1500 + i * 30 }));
  return m;
}
`;

async function open(fix) {
  const ctx = await browser.newContext({ locale: "ru-RU", viewport: { width: 1300, height: 900 }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  const s = { page, errors: [] };
  page.on("pageerror", (e) => s.errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && !/404/.test(m.text()) && s.errors.push(m.text()));
  const j = (v) => ({ contentType: "application/json", body: JSON.stringify({ data: { Json: JSON.stringify(v) } }) });
  const dbus = { [`${P}/pns`]: fix.pns, [`${P}/sensors`]: fix.sensors, [`${P}/fans`]: fix.fans, [`${P}/hostlink`]: fix.host };
  const obj = (q) => (dbus[q] ? { [q]: { Json: JSON.stringify(dbus[q]) } } : {});
  await page.route(`${ORIGIN}/**`, async (route) => {
    const p = new URL(route.request().url()).pathname;
    if (p === "/harness.html") return route.fulfill({ contentType: "text/html", body: HARNESS });
    if (p === "/js/app.js") return route.fulfill({ contentType: "text/javascript", body: 'export const appState = { power: "On", user: "root" };' });
    if (p === "/redfish/v1/Systems/system") return route.fulfill({ contentType: "application/json", body: JSON.stringify({ Model: "M", MemorySummary: { TotalSystemMemoryGiB: 125 } }) });
    if (p === LED) return route.fulfill({ contentType: "application/json", body: JSON.stringify({ data: { Asserted: true } }) });
    if (p === `${P}/view/live`)
      return route.fulfill(j({ version: 1, now: 0, power: "On", static: "h1", sensors: {},
        objects: { ...obj(`${P}/sensors`), ...obj(`${P}/fans`), ...obj(`${P}/hostlink`), [LED]: { Asserted: true } }, ...(fix.eth ? { eth0: fix.eth } : {}) }));
    if (p === `${P}/view/static`) return route.fulfill(j({ version: 1, hash: "h1", objects: obj(`${P}/pns`), bmc: null, inventory: {} }));
    if (p in dbus) return route.fulfill(j(dbus[p]));
    if (p.endsWith("/EthernetInterfaces/eth0")) return route.fulfill({ contentType: "application/json", body: JSON.stringify(fix.eth || {}) });
    const f = path.join(WWW, p);
    if (!fs.existsSync(f) || fs.statSync(f).isDirectory()) return route.fulfill({ status: 404, body: "" });
    let body = fs.readFileSync(f);
    if (p === "/js/pages/map.js") body = body.toString().replace("function buildModel(", "function buildModel0(") + FULL;
    const types = { ".js": "text/javascript", ".css": "text/css" };
    return route.fulfill({ contentType: types[path.extname(f)] || "application/octet-stream", body });
  });
  await page.goto(`${ORIGIN}/harness.html`);
  return s;
}

// what each board says it is: its model in the device tree, its name on the FRU
// the boards with a BMC (ElControl's copy also draws boards without one)
const BOARDS = [
  ["1e8sv-uatx.js", null, null],
  ["2e8sv-eatx.js", "2E8SV-EATX TVGI.469555.446", "2E8CB-EATX"],
  ["4e8sv-mswtx.js", "4E8SV-MSWTX TVGI.469555.448", "4E8CB-MSWTX"],
  ["1e16s-uatx.js", "1E16S-uATX TVGI.469555.466", "1E16C-uATX"],
  ["1e12s-uatx-perm.js", "1E12S-uATX PERM.469555.001", "1E12C-uATX"],
].filter(([f]) => !ONLY.length || ONLY.includes(f));

for (const [file, model, fru] of BOARDS) {
  const fix = clone(FIX);
  if (model) {
    fix.pns.devtree = `/ {\n\tmodel = "${model}";\n};`;
    fix.pns.fruXml = fix.pns.fruXml.replace("1E8CB-uATX", fru).replace("469555.445", `469555.${model.slice(-3)}`);
  }
  const s = await open(fix);
  const t = file.replace(".js", "");
  const ok = await s.page.waitForSelector(".bs-svg .bs-part[data-fp]", { state: "attached", timeout: 10000 }).then(() => true, () => false);
  check(ok, `${t}: drawn`);
  if (!ok) { await s.page.context().close(); continue; }
  await s.page.waitForTimeout(800);
  // the map picked this module by the board's name: its title is the module's
  const picked = await s.page.evaluate(async (f) => [document.querySelector(".bs-title").textContent, `Карта платы ${(await import(`/js/boards/${f}`)).default.name}`], file);
  check(picked[0] === picked[1], `${t}: picked by its name (${picked[0]})`);
  // from above: what lies on the plate measured as seen, turned or not
  await s.page.locator("[data-view-btn='top']").click();
  await s.page.waitForTimeout(1200);
  const found = await s.page.evaluate(async (f) => {
    const b = (await import(`/js/boards/${f}`)).default;
    const [W, H] = b.size;
    const allow = (b.overlaps || []).map((p) => p.slice().sort().join("|"));
    const parts = [...document.querySelectorAll(".bs-svg .bs-part[data-fp]")].map((g) => ({ id: g.dataset.id, fp: g.dataset.fp.split(" ").map(Number) }));
    const over = (a, c) => {
      const w = Math.min(a[2], c[2]) - Math.max(a[0], c[0]), h = Math.min(a[3], c[3]) - Math.max(a[1], c[1]);
      return w > 0.5 && h > 0.5 && w * h > 1 ? [w, h] : null;
    };
    const out = { overlap: [], under: [], outside: [] };
    parts.forEach((a, i) => parts.slice(i + 1).forEach((c) => {
      if (a.id === c.id || allow.includes([a.id, c.id].sort().join("|"))) return;
      const o = over(a.fp, c.fp);
      if (o) out.overlap.push(`${a.id}/${c.id} ${o[0].toFixed(1)}×${o[1].toFixed(1)}`);
    }));
    // on the plate: holes, stickers, silkscreen. The scene wraps each small thing on the plate into a
    // group of its own and takes the groups' turns away: measure them on the screen, from above, in
    // mm by the plate's outline
    const pr = [...document.querySelectorAll(".bs-svg .bs-part[data-id='BOARD'] polygon")].find((p) => p.getAttribute("fill") === "url(#bs-plate)").getBoundingClientRect();
    const mm = (r) => [(r.left - pr.left) / pr.width * W, (r.top - pr.top) / pr.height * H, (r.right - pr.left) / pr.width * W, (r.bottom - pr.top) / pr.height * H];
    const marks = [...document.querySelectorAll(".bs-svg .bs-part[data-id='BOARD'] :is(circle.bs-hole, text, rect)")].filter((e) => !e.closest("defs, clipPath"));
    for (const e of marks) {
      const r = mm(e.getBoundingClientRect());
      if (r[2] - r[0] <= 0 || r[2] - r[0] > W * 0.8) continue;
      // a hole and half its pad (the hole 2.4, the pad 3.5): a slot's end may touch the pad's edge
      const pad = e.classList.contains("bs-hole") ? 0.5 : 0;
      const fp = [r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad];
      const at = `${((r[0] + r[2]) / 2).toFixed(0)},${((r[1] + r[3]) / 2).toFixed(0)}`;
      const what = e.classList.contains("bs-hole") ? `отверстие ${at}` : e.tagName === "text" ? `надпись «${e.textContent}»` : `${e.tagName} ${at}`;
      for (const p of parts) if (over(fp, p.fp)) out.under.push(`${what} под ${p.id}`);
    }
    for (const p of parts) {
      const [x0, y0, x1, y1] = p.fp;
      if (x1 > W + 1 || y0 < -1 || y1 > H + 1) out.outside.push(`${p.id} ${p.fp.join(",")}`);
    }
    return out;
  }, file);
  for (const k of ["overlap", "under", "outside"]) {
    check(!found[k].length, `${t}: ${k} (${found[k].length})`);
    for (const x of found[k]) console.log(`      ${x}`);
  }
  for (const v of ["top", "iso", "persp"]) {
    await s.page.locator(`[data-view-btn='${v}']`).click();
    await s.page.waitForTimeout(1200);
    // from above, every value cloud readable: none on another
    if (v === "top") {
      const on = await s.page.evaluate(() => {
        const r = [...document.querySelectorAll(".bs-svg .bs-pill")].map((e) => [e.getBoundingClientRect(), (e.parentNode.textContent || "").trim() + "@" + Math.round(e.getBoundingClientRect().left) + "," + Math.round(e.getBoundingClientRect().top)]).filter(([x]) => x.width);
        const out = [];
        r.forEach(([a, ta], i) => r.slice(i + 1).forEach(([b, tb]) => { if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) out.push(`«${ta}»/«${tb}»`); }));
        return out;
      });
      check(!on.length, `${t}: top: no cloud on another (${on.join("; ")})`);
    }
    // from the side: of two parts one over the other on the board, the lower one first, the higher over it
    if (v !== "top") {
      const wrong = await s.page.evaluate(() => {
        const ps = [...document.querySelectorAll(".bs-svg > g > .bs-part[data-fp]")].map((g, i) => ({ i, id: g.dataset.id, f: g.dataset.fp.split(" ").map(Number) }));
        const out = [];
        ps.forEach((a, n) => ps.slice(n + 1).forEach((b) => {
          const w = Math.min(a.f[2], b.f[2]) - Math.max(a.f[0], b.f[0]), h = Math.min(a.f[3], b.f[3]) - Math.max(a.f[1], b.f[1]);
          if (w > 0.5 && h > 0.5 && w * h > 1 && Math.abs(a.f[4] - b.f[4]) > 0.3 && a.f[4] > b.f[4]) out.push(`${a.id} (${a.f[4]}) before ${b.id} (${b.f[4]})`);
        }));
        return out;
      });
      check(!wrong.length, `${t}: ${v}: a part over another drawn over it (${wrong.join("; ")})`);
    }
    if (SHOTS) await s.page.locator(".bs-svg").screenshot({ path: path.join(SHOTS, `full-${t}-${v}.png`) });
    // a drawing or photo of the board over the view from above, half seen: a check 1:1 by eye.
    // REFS="board.js=picture.png,…": the picture is the board itself, its corners at the board's
    if (SHOTS && v === "top" && REFS[file]) {
      const href = `data:image/png;base64,${fs.readFileSync(REFS[file]).toString("base64")}`;
      for (const op of [0.5, 0.8]) {
        await s.page.evaluate(([h, o]) => {
          document.querySelector("#bs-ref")?.remove();
          const svg = document.querySelector(".bs-svg");
          const r = [...svg.querySelectorAll(".bs-part[data-id='BOARD'] polygon")].find((p) => p.getAttribute("fill") === "url(#bs-plate)").getBBox();
          const img = document.createElementNS("http://www.w3.org/2000/svg", "image");
          Object.entries({ id: "bs-ref", href: h, x: r.x, y: r.y, width: r.width, height: r.height, opacity: o, preserveAspectRatio: "none", "pointer-events": "none" }).forEach(([k, val]) => img.setAttribute(k, val));
          svg.append(img);
        }, [href, op]);
        await s.page.waitForTimeout(300);
        await s.page.locator(".bs-svg").screenshot({ path: path.join(SHOTS, `ref-${t}-${op * 100}.png`) });
      }
      await s.page.evaluate(() => document.querySelector("#bs-ref")?.remove());
    }
  }
  check(!s.errors.length, `${t}: no page errors ${s.errors.join("; ").slice(0, 300)}`);
  await s.page.context().close();
}
await browser.close();
console.log(`${failed} failed`);
process.exit(failed ? 1 : 0);
