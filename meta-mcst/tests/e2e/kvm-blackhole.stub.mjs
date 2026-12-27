// E2E without a BMC: the KVM page (js/pages/kvm.js, js/lib/directkvm.js, the
// real files) in a bare harness. reimu-kvm's port drops every packet, as on a
// BMC behind NAT that forwards only HTTPS (the 4E8CB-MSWTX lent remotely):
// the direct stream's socket never opens. "Авто" gives up after 6 s and goes
// on with VNC through the web UI's port (/kvm/0), saying why (bug 165: the
// page said "подключение…" for minutes).
//
//     node kvm-blackhole.stub.mjs       # WWW: the web tree, CHROME: chromium
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const HERE = path.dirname(new URL(import.meta.url).pathname);
const WWW = process.env.WWW || path.join(HERE, "../../meta-common/recipes-phosphor/reimu-webui/files/www");
const ORIGIN = "https://reimu.test";
let failed = 0;
const check = (c, what) => { console.log(`${c ? "PASS" : "FAIL"} ${what}`); if (!c) failed++; };

const HARNESS = `<!doctype html><html><head><meta charset="utf-8"><link rel="stylesheet" href="/css/reimu.css"></head><body>
<div id="toasts"></div><main id="page" style="height:600px"></main>
<script type="module">import { mount } from "./js/pages/kvm.js"; mount(document.getElementById("page"));</script></body></html>`;

// every socket recorded; none ever opens (the direct port: dropped packets;
// /kvm/0: left connecting, only that it was tried matters here)
const FAKE_WS = () => {
  window.__urls = [];
  window.__toasts = [];
  document.addEventListener("DOMContentLoaded", () =>
    new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => window.__toasts.push(n.textContent)))).observe(document.getElementById("toasts"), { childList: true }));
  window.WebSocket = class {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSING = 2;
    static CLOSED = 3;
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.protocol = "";
      this.binaryType = "blob";
      this.onopen = this.onclose = this.onerror = this.onmessage = null;
      window.__urls.push(url);
    }
    send() {}
    close() {
      this.readyState = 3;
      setTimeout(() => this.onclose && this.onclose({ code: 1006 }), 0);
    }
    addEventListener(t, f) { this["on" + t] = f; }
    removeEventListener() {}
  };
};

const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined });
const ctx = await browser.newContext({ locale: "ru-RU", ignoreHTTPSErrors: true });
const page = await ctx.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
const types = { ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2" };
await page.route(`${ORIGIN}/**`, async (route) => {
  const p = new URL(route.request().url()).pathname;
  if (p === "/harness.html") return route.fulfill({ contentType: "text/html", body: HARNESS });
  if (p === "/js/app.js") return route.fulfill({ contentType: "text/javascript", body: 'export const appState = { power: "On", user: "root" };' });
  if (p === "/xyz/openbmc_project/reimu/kvm/action/Ticket")
    return route.fulfill({ contentType: "application/json", body: JSON.stringify({ data: JSON.stringify({ port: 8443, ticket: "t" }) }) });
  const f = path.join(WWW, p);
  if (!fs.existsSync(f) || fs.statSync(f).isDirectory()) return route.fulfill({ status: 404, body: "" });
  return route.fulfill({ contentType: types[path.extname(f)] || "application/octet-stream", body: fs.readFileSync(f) });
});
await page.addInitScript(() => localStorage.clear());
await page.addInitScript(FAKE_WS);
await page.goto(`${ORIGIN}/harness.html`);
await page.waitForTimeout(2000);
let urls = await page.evaluate(() => window.__urls);
check(urls.some((u) => /:8443\/kvm/.test(u)) && !urls.some((u) => /\/kvm\/0/.test(u)), `first the direct stream (${urls.join(" ")})`);
await page.waitForTimeout(7000);
urls = await page.evaluate(() => window.__urls);
const toasts = await page.evaluate(() => window.__toasts);
check(urls.some((u) => /\/kvm\/0/.test(u)), `its port silent for 6 s: VNC through the web UI's port (${urls.join(" ")})`);
check(toasts.some((t) => /8443/.test(t) && /VNC/.test(t)), `and it says why (${toasts.join(" | ")})`);
check(!errors.length, `no page errors (${errors})`);
await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
console.log(failed ? `${failed} FAILED` : "all passed");
process.exit(failed ? 1 : 0);
