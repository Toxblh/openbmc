// E2E without a BMC: the settings page's users, LDAP, remote syslog and SNMP
// cards (js/pages/access.js) with the REST answers stubbed: what each action
// sends. LDAP and syslog came back to the A/B image with SNMP traps (REGRESSIONS
// 173-175); the users card could only change a password before.
//
//     node settings-access.stub.mjs       # WWW: the web tree, CHROME: chromium
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const HERE = path.dirname(new URL(import.meta.url).pathname);
const WWW = process.env.WWW || path.join(HERE, "../../meta-common/recipes-phosphor/reimu-webui/files/www");
const ORIGIN = "http://reimu.test";
const MIME = { ".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml", ".woff2": "font/woff2" };
let failed = 0;
const check = (c, what) => { console.log(`${c ? "PASS" : "FAIL"} ${what}`); if (!c) failed++; };

const accounts = {
  "/redfish/v1/AccountService/Accounts/root": { "@odata.id": "/redfish/v1/AccountService/Accounts/root", UserName: "root", RoleId: "Administrator", Enabled: true },
  "/redfish/v1/AccountService/Accounts/ops": { "@odata.id": "/redfish/v1/AccountService/Accounts/ops", UserName: "ops", RoleId: "Operator", Enabled: true },
};
const svc = { LDAP: { ServiceEnabled: false, ServiceAddresses: [""], Authentication: { Username: "" }, LDAPService: { SearchSettings: { BaseDistinguishedNames: [""], UsernameAttribute: "", GroupsAttribute: "" } }, RemoteRoleMapping: [] } };
const snmp = { "/xyz/openbmc_project/network/snmp/manager/1": { Address: "10.0.0.5", Port: 162 } };
const sent = [];

const browser = await chromium.launch({ executablePath: process.env.CHROME || undefined });
const ctx = await browser.newContext({ locale: "ru-RU", viewport: { width: 1400, height: 1000 } });
await ctx.addCookies([{ name: "XSRF-TOKEN", value: "t", url: ORIGIN }]);
let pending = 0;     // answers in flight (the card's redraw after an action reloads everything)
await ctx.route(`${ORIGIN}/**`, async (route) => {
  const req = route.request();
  pending++;
  try {
    await answer(route, req);
  } finally {
    pending--;
  }
});
async function answer(route, req) {
  const p = new URL(req.url()).pathname;
  const m = req.method();
  const json = (o, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(o) });
  // STUB_SLOW_MS: every answer late, as on a loaded CI runner (REGRESSIONS 177)
  if (process.env.STUB_SLOW_MS) await new Promise((r) => setTimeout(r, +process.env.STUB_SLOW_MS));
  if (m !== "GET") {
    sent.push({ m, p, body: req.postData() ? JSON.parse(req.postData()) : null });
    return json({});
  }
  if (p === "/redfish/v1/SessionService/Sessions") return json({ Members: [] });
  if (p === "/redfish/v1/Systems/system") return json({ PowerState: "On" });
  if (p === "/redfish/v1/AccountService/Accounts") return json({ Members: Object.keys(accounts).map((k) => ({ "@odata.id": k })) });
  if (accounts[p]) return json(accounts[p]);
  if (p === "/redfish/v1/AccountService") return json(svc);
  // the view: what the overview shows, no DHCP/gateway/origin of eth0, no DateTime
  if (p === "/xyz/openbmc_project/reimu/view/live") return json({ data: { Json: JSON.stringify({ static: "h1", power: "On", eth0: { MACAddress: "98:a7:b0:00:00:01", LinkStatus: "LinkUp" } }) } });
  if (p === "/xyz/openbmc_project/reimu/view/static") return json({ data: { Json: JSON.stringify({ hash: "h1", bmc: { FirmwareVersion: "reimu-test" } }) } });
  if (p === "/redfish/v1/Managers/bmc") return json({ Id: "bmc", FirmwareVersion: "reimu-test", DateTime: "2026-12-31T05:00:00+00:00" });
  if (p === "/redfish/v1/Managers/bmc/EthernetInterfaces") return json({ Members: [{ "@odata.id": "/redfish/v1/Managers/bmc/EthernetInterfaces/eth0" }, { "@odata.id": "/redfish/v1/Managers/bmc/EthernetInterfaces/sit0" }] });
  if (p.startsWith("/redfish/v1/Managers/bmc/EthernetInterfaces/")) return json({ Id: p.split("/").pop(), MACAddress: "98:a7:b0:00:00:01", DHCPv4: { DHCPEnabled: true }, IPv4Addresses: [{ Address: "192.168.10.79", SubnetMask: "255.255.255.0", Gateway: "192.168.10.1", AddressOrigin: "DHCP" }], IPv4StaticAddresses: [] });
  if (p === "/xyz/openbmc_project/logging/config/remote") return json({ data: { Address: "", Port: 0 } });
  if (p === "/xyz/openbmc_project/network/snmp/manager/enumerate") return json({ data: snmp });
  const f = path.join(WWW, p === "/" ? "index.html" : p);
  if (!f.startsWith(WWW) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) return json({}, 404);
  return route.fulfill({ status: 200, contentType: MIME[path.extname(f)] || "application/octet-stream", body: fs.readFileSync(f) });
}
const page = await ctx.newPage();
// STUB_CPU_SLOW=N: the browser's CPU N times slower, as on a loaded CI runner (REGRESSIONS 177)
if (process.env.STUB_CPU_SLOW) await (await ctx.newCDPSession(page)).send("Emulation.setCPUThrottlingRate", { rate: +process.env.STUB_CPU_SLOW });
const errors = [];
page.on("pageerror", (e) => errors.push(e.message));
page.on("dialog", (d) => d.accept(d.type() === "prompt" ? "Newpass1" : undefined));
await page.goto(ORIGIN + "/#/settings");
await page.locator("#app:not(.hidden)").waitFor({ timeout: 15000 });
await page.waitForSelector("#ldap-card", { timeout: 15000 });
const last = () => sent[sent.length - 1] || {};
// an action: its k requests, the page redrawn after it (every card replaced:
// a field filled before the redraw came was wiped, CI), then a quiet network
async function act(fn, k = 1) {
  const n = sent.length, end = Date.now() + 30000;
  await page.evaluate(() => document.querySelectorAll("#set-grid > *").forEach((e) => (e.dataset.old = "1")));
  await fn();
  while (sent.length < n + k && Date.now() < end) await page.waitForTimeout(50);
  while (Date.now() < end && !(await page.evaluate(() => !document.querySelector("#set-grid > [data-old]") && !!document.querySelector("#set-grid > .card")))) await page.waitForTimeout(50);
  for (let quiet = 0; quiet < 4 && Date.now() < end; ) {
    await page.waitForTimeout(100);
    quiet = pending ? 0 : quiet + 1;
  }
}

// the network card: ports, not the kernel's tunnel (sit0)
const netText = await page.evaluate(() => document.getElementById("set-grid").textContent);
check(/eth0/.test(netText) && !/sit0/.test(netText), "network: eth0 shown, sit0 not");
// bug 176: the network and the time from bmcweb, not from the view (which has
// neither DHCP nor the address's origin nor the manager's DateTime)
check(/192\.168\.10\.79\/255\.255\.255\.0 \(DHCP\)/.test(netText), `network: the address and its origin (${(netText.match(/Сейчас:[^А-Я]*/) || [""])[0]})`);
const dhcpOn = await page.evaluate(() => [...document.querySelectorAll("#set-grid label.inline")].find((l) => /DHCP/.test(l.textContent))?.querySelector("input")?.checked);
check(dhcpOn === true, `network: DHCP shown on for a DHCP port (${dhcpOn})`);
check(/2026-12-31 05:00:00/.test(netText), "time: the BMC's DateTime shown");

// users
const users = page.locator("#users-card");
check((await users.locator("tbody tr").count()) === 2, "users: root and ops listed");
await act(() => users.locator("tbody tr").nth(1).locator("select").selectOption("ReadOnly"));
check(last().m === "PATCH" && last().p.endsWith("/ops") && last().body.RoleId === "ReadOnly", `ops made read-only (${JSON.stringify(last())})`);
await act(() => users.locator("tbody tr").nth(1).locator("button", { hasText: "Удалить" }).click());
check(last().m === "DELETE" && last().p.endsWith("/ops"), "ops deleted");
check((await users.locator("tbody tr").nth(0).locator("button", { hasText: "Удалить" }).count()) === 0, "root can't be deleted here");
await users.locator('input[placeholder="имя"]').fill("ivan");
await users.locator('input[placeholder="пароль"]').fill("Secret12");
await act(() => users.locator("button", { hasText: "Добавить" }).click());
check(last().m === "POST" && last().p === "/redfish/v1/AccountService/Accounts" && last().body.UserName === "ivan" && last().body.RoleId === "ReadOnly" && last().body.Enabled === true, `ivan added read-only (${JSON.stringify(last().body)})`);

// LDAP
const ldap = page.locator("#ldap-card");
await ldap.locator('input[type="checkbox"]').check();
await ldap.locator('input[placeholder^="ldap://"]').fill("ldap://192.168.5.97");
await ldap.locator('input[placeholder="dc=example,dc=com"]').fill("dc=reimu,dc=test");
await ldap.locator('input[placeholder="cn=admin,dc=example,dc=com"]').fill("cn=admin,dc=reimu,dc=test");
await ldap.locator('input[type="password"]').fill("adminpw");
await ldap.locator('input[placeholder="группа LDAP"]').fill("bmcadmins");
await act(() => ldap.locator("button", { hasText: "Сохранить" }).click());
const L = (last().body || {}).LDAP || {};
check(last().m === "PATCH" && last().p === "/redfish/v1/AccountService" && L.ServiceEnabled === true && L.ServiceAddresses[0] === "ldap://192.168.5.97"
      && L.LDAPService.SearchSettings.BaseDistinguishedNames[0] === "dc=reimu,dc=test" && L.LDAPService.SearchSettings.UsernameAttribute === "uid"
      && L.Authentication.Password === "adminpw" && L.RemoteRoleMapping[0].RemoteGroup === "bmcadmins" && L.RemoteRoleMapping[0].LocalRole === "Administrator",
      `LDAP enabled with its server, base, bind, group mapping (${JSON.stringify(L)})`);
await ldap.locator('input[type="checkbox"]').uncheck();
await act(() => ldap.locator("button", { hasText: "Сохранить" }).click());
check(JSON.stringify(last().body) === JSON.stringify({ LDAP: { ServiceEnabled: false } }), `LDAP off: only ServiceEnabled false (an empty address list gave 500) (${JSON.stringify(last().body)})`);

// syslog
const sys = page.locator("#syslog-card");
await sys.locator('input[placeholder^="адрес сервера"]').fill("192.168.5.97");
await sys.locator('input[type="number"]').fill("5514");
const n0 = sent.length;
await act(() => sys.locator("button", { hasText: "Сохранить" }).click(), 2);
const ss = sent.slice(n0);
check(ss.length === 2 && ss[0].m === "PUT" && ss[0].p.endsWith("/remote/attr/Address") && ss[0].body.data === "192.168.5.97" && ss[1].p.endsWith("/remote/attr/Port") && ss[1].body.data === 5514,
      `syslog: Address and Port written (${JSON.stringify(ss)})`);

// SNMP
const sn = page.locator("#snmp-card");
check((await sn.locator("tbody tr").count()) === 1 && /10\.0\.0\.5:162/.test(await sn.textContent()), "SNMP: the destination listed");
await sn.locator('input[placeholder="адрес получателя"]').fill("192.168.5.97");
await act(() => sn.locator("button", { hasText: "Добавить" }).click());
check(last().m === "POST" && last().p === "/xyz/openbmc_project/network/snmp/manager/action/Client" && JSON.stringify(last().body) === JSON.stringify({ data: ["192.168.5.97", 162] }), `SNMP destination added (${JSON.stringify(last())})`);
await act(() => sn.locator("button", { hasText: "Убрать" }).click());
check(last().m === "POST" && last().p === "/xyz/openbmc_project/network/snmp/manager/1/action/Delete", "SNMP destination removed");
check(!errors.length, `no page errors (${errors})`);
await Promise.race([browser.close(), new Promise((r) => setTimeout(r, 10000))]);
console.log(failed ? `${failed} FAILED` : "all passed");
process.exit(failed ? 1 : 0);
