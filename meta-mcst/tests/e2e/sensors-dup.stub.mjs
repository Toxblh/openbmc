// E2E without a BMC: the whole web UI, the REST answers stubbed. reimu-hwmon
// publishes the platform's sensors on D-Bus, so Redfish lists them as well:
// the overview and the sensors page show each reading once (bug 160: twice,
// "CPU3 Cores 0 1" from Redfish and "ядра 0, 1 / Процессор 3" from
// reimu-hwmon's document), the BMC's own Redfish sensors still there.
//
//     node sensors-dup.stub.mjs       # WWW: the web tree, CHROME: chromium
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const HERE = path.dirname(new URL(import.meta.url).pathname);
const WWW = process.env.WWW || path.join(HERE, "../../meta-common/recipes-phosphor/reimu-webui/files/www");
const ORIGIN = "http://reimu.test";
const MIME = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".woff2": "font/woff2" };
let failed = 0;
const check = (c, what) => { console.log(`${c ? "PASS" : "FAIL"} ${what}`); if (!c) failed++; };

const plat = {
  version: 1, now: 2, platform: "on",
  sensors: [
    { kind: "temp", group: "Процессор 3", name: "ядра 0, 1", src: "5-0050", dbus: "CPU3_Cores_0_1", value: 56.8, status: "ok" },
    { kind: "temp", group: "CPU0 FAN Control (X24)", name: "Internal Temp", src: "4-004c", dbus: "CPU0_FAN_Control_X24_Internal_Temp", value: 27, warn: 70, status: "ok" },
    { kind: "in", group: "Power Control CORE0", name: "вход", src: "4-0060", dbus: "Power_Control_CORE0_in1", value: 12.1, status: "ok" },
  ],
};
const thermal = {
  Temperatures: [
    { Name: "CPU3 Cores 0 1", ReadingCelsius: 56.8, Status: { Health: "OK" } },
    { Name: "CPU0 FAN Control X24 Internal Temp", ReadingCelsius: 27, Status: { Health: "OK" } },
    { Name: "BMC Board Temp", ReadingCelsius: 41.5, Status: { Health: "OK" } },
  ],
  Fans: [],
};
const power = { Voltages: [{ Name: "Power Control CORE0 in1", ReadingVolts: 12.1 }, { Name: "BMC P3V3", ReadingVolts: 3.31 }] };

const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined });
const ctx = await browser.newContext({ locale: "ru-RU", viewport: { width: 1400, height: 1000 } });
await ctx.addCookies([{ name: "XSRF-TOKEN", value: "t", url: ORIGIN }]);
await ctx.route(`${ORIGIN}/**`, (route) => {
  const p = new URL(route.request().url()).pathname;
  const json = (o) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(o) });
  if (p === "/redfish/v1/SessionService/Sessions") return json({ Members: [] });
  if (p === "/redfish/v1/Systems/system") return json({ PowerState: "On" });
  if (p === "/redfish/v1/Chassis") return json({ Members: [{ "@odata.id": "/redfish/v1/Chassis/motherboard" }] });
  if (p === "/redfish/v1/Chassis/motherboard")
    return json({ Id: "motherboard", Thermal: { "@odata.id": "/redfish/v1/Chassis/motherboard/Thermal" }, Power: { "@odata.id": "/redfish/v1/Chassis/motherboard/Power" } });
  if (p === "/redfish/v1/Chassis/motherboard/Thermal") return json(thermal);
  if (p === "/redfish/v1/Chassis/motherboard/Power") return json(power);
  if (p === "/xyz/openbmc_project/reimu/sensors") return json({ data: { Json: JSON.stringify(plat) } });
  const f = path.join(WWW, p === "/" ? "index.html" : p);
  if (!f.startsWith(WWW) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  route.fulfill({ status: 200, contentType: MIME[path.extname(f)] || "application/octet-stream", body: fs.readFileSync(f) });
});
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
await page.goto(ORIGIN + "/#/");
await page.locator("#app:not(.hidden)").waitFor({ timeout: 15000 });
await page.waitForSelector(".temp-row", { timeout: 15000 }).catch(() => {});
await page.waitForTimeout(500);
const rows = await page.evaluate(() => [...document.querySelectorAll(".temp-row")].map((r) => r.textContent.replace(/\s+/g, " ").trim()));
check(rows.filter((r) => /56\.8/.test(r)).length === 1, `overview: CPU 3's cores once (${rows.filter((r) => /56\.8/.test(r)).join(" | ")})`);
check(rows.some((r) => /ядра 0, 1/.test(r)), "overview: the platform document's name kept");
check(rows.some((r) => /BMC Board Temp/.test(r)), "overview: the BMC's own Redfish sensor kept");

await page.evaluate(() => { location.hash = "#/sensors"; });
await page.waitForFunction(() => /BMC P3V3/.test(document.getElementById("sens-body")?.textContent || ""), null, { timeout: 15000 }).catch(() => {});
const body = await page.evaluate(() => [...document.querySelectorAll("#sens-body tr")].map((r) => r.textContent.replace(/\s+/g, " ").trim()));
const count = (re) => body.filter((r) => re.test(r)).length;
check(count(/56[.,]8/) === 1, `sensors: CPU 3's cores once (${body.filter((r) => /56[.,]8/.test(r)).join(" | ")})`);
check(count(/27[.,]0/) === 1, "sensors: the fan chip's own temperature once");
check(count(/12[.,]1/) === 1, "sensors: the rail's input voltage once");
check(count(/BMC Board Temp/) === 1 && count(/BMC P3V3/) === 1, "sensors: the BMC's own Redfish sensors kept");
check(!errors.length, `no page errors (${errors})`);

await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
console.log(failed ? `${failed} FAILED` : "all passed");
process.exit(failed ? 1 : 0);
