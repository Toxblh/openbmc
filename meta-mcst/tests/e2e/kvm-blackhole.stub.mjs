// E2E without a BMC: the KVM page (js/pages/kvm.js, js/lib/directkvm.js, the
// real files) in a bare harness. reimu-kvm's port drops every packet, as on a
// BMC behind NAT that forwards only HTTPS (the 4E8CB-MSWTX lent remotely):
// the direct stream's socket never opens. After 2.5 s the page takes the same
// stream through its own port (bmcweb's /reimu/kvm, whatever the port is
// forwarded as), remembers that for the address, and goes on with VNC only
// when that fails too (bug 165: the page said "подключение…" for minutes).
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

// every socket recorded. The direct port: dropped packets, never opens.
// /reimu/kvm (bmcweb's proxy on the page's port): opens and sends stat, unless
// window.__proxyDown (then refused at once). /kvm/0 (VNC): left connecting.
const FAKE_WS = () => {
  window.__urls = [];
  window.__toasts = [];
  window.__proxyDown = localStorage.getItem("test-proxy-down") === "1";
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
      if (/\/reimu\/kvm$/.test(url))
        setTimeout(() => {
          if (window.__proxyDown) return this.close();
          this.readyState = 1;
          this.onopen && this.onopen({});
          this._t = setInterval(() => this.onmessage && this.onmessage({ data: JSON.stringify({ t: "stat", cap: 30, w: 1920, h: 1080, fps: 30, viewers: 1, signal: 1, leds: 0, host: "", hoststate: "" }) }), 300);
        }, 50);
    }
    send() {}
    close() {
      clearInterval(this._t);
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
await page.addInitScript(FAKE_WS);
await page.goto(`${ORIGIN}/harness.html`);
await page.evaluate(() => { localStorage.clear(); });
await page.reload();
await page.waitForTimeout(2000);
const state = () => page.evaluate(() => document.getElementById("kvm-state")?.textContent || "");
let urls = await page.evaluate(() => window.__urls);
check(urls.length === 1 && /:8443\/kvm/.test(urls[0]), `first the direct port (${urls.join(" ")})`);
await page.waitForTimeout(6000);
urls = await page.evaluate(() => window.__urls);
let toasts = await page.evaluate(() => window.__toasts);
check(urls.some((u) => u === "wss://reimu.test/reimu/kvm"), `its port silent for 2.5 s: the same stream through the page's own port (${urls.join(" ")})`);
check(/подключено/.test(await state()) && !urls.some((u) => /\/kvm\/0/.test(u)), `connected through it, no VNC (${await state()})`);
check(toasts.some((t) => /8443/.test(t) && /порт веб-интерфейса/.test(t)), `and it says so (${toasts.join(" | ")})`);
const srcText = await page.evaluate(() => document.getElementById("kvm-src")?.textContent || document.body.textContent);
check(/через порт веб-интерфейса|bmcweb → браузер/.test(srcText), "the status line names the way (through the web UI's port)");

// the next visit from this address: through the page's port at once
await page.reload();
await page.waitForTimeout(1500);
urls = await page.evaluate(() => window.__urls);
check(urls[0] === "wss://reimu.test/reimu/kvm" && /подключено/.test(await state()), `the next visit: through the page's port at once (${urls.join(" ")}, ${await state()})`);

// the proxy refused too (an older bmcweb without /reimu/kvm): VNC
await page.evaluate(() => { localStorage.clear(); localStorage.setItem("test-proxy-down", "1"); });
await page.reload();
await page.waitForTimeout(8000);
urls = await page.evaluate(() => window.__urls);
toasts = await page.evaluate(() => window.__toasts);
check(urls.some((u) => /\/reimu\/kvm$/.test(u)) && urls.some((u) => /\/kvm\/0/.test(u)), `no proxy either: VNC (${urls.join(" ")})`);
check(toasts.some((t) => /VNC/.test(t)), `and it says why (${toasts.join(" | ")})`);
check(!errors.length, `no page errors (${errors})`);
await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
console.log(failed ? `${failed} FAILED` : "all passed");
process.exit(failed ? 1 : 0);
