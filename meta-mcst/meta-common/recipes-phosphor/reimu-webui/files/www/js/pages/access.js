// Settings: who may log in and where the BMC reports to.
//  - users: Redfish AccountService/Accounts (add, delete, role, on/off, password)
//  - LDAP: AccountService.LDAP (phosphor-ldap-conf; the role of an LDAP group
//    by RemoteRoleMapping)
//  - remote syslog: D-Bus /xyz/openbmc_project/logging/config/remote
//    (phosphor-rsyslog-conf: Address, Port; the journal goes to rsyslog)
//  - SNMP traps: D-Bus /xyz/openbmc_project/network/snmp/manager
//    (phosphor-snmp keeps the destinations, reimu-logd sends the events)
import { api, h, toast } from "../api.js";

const ROLES = [
  ["Administrator", "администратор"],
  ["Operator", "оператор"],
  ["ReadOnly", "только чтение"],
];
const roleText = (r) => (ROLES.find((x) => x[0] === r) || [r, r])[1];
const field = (label, input) => h("label", {}, label, input);
const input = (value, attrs = {}) => h("input", { value: value == null ? "" : value, ...attrs });

async function run(fn, okText, then) {
  try {
    await fn();
    if (okText) toast(okText, "ok");
    if (then) setTimeout(then, 800);
  } catch (e) {
    toast(`Ошибка: ${e.message}`, "err");
  }
}

export async function accessData() {
  const [accounts, svc, syslog, snmp] = await Promise.all([
    api.collection("/redfish/v1/AccountService/Accounts").catch(() => []),
    api.get("/redfish/v1/AccountService").catch(() => null),
    api.get("/xyz/openbmc_project/logging/config/remote").catch(() => null),
    api.get("/xyz/openbmc_project/network/snmp/manager/enumerate").catch(() => null),
  ]);
  return { accounts, ldap: svc && svc.LDAP, syslog: syslog && syslog.data, snmp: snmp && snmp.data };
}

export function usersCard(accounts, rerender) {
  const rows = accounts.map((a) => {
    const role = h("select", {}, ...ROLES.map(([k, t]) => h("option", { value: k, selected: a.RoleId === k }, t)));
    role.addEventListener("change", () => run(() => api.patch(a["@odata.id"], { RoleId: role.value }), `${a.UserName}: ${roleText(role.value)}`, rerender));
    const on = h("input", { type: "checkbox", checked: !!a.Enabled, title: "Вход разрешён" });
    on.addEventListener("change", () => run(() => api.patch(a["@odata.id"], { Enabled: on.checked }), `${a.UserName}: ${on.checked ? "включён" : "отключён"}`, rerender));
    const pw = h("button", { class: "btn small" }, "Пароль");
    pw.addEventListener("click", () => {
      const p1 = prompt(`Новый пароль для ${a.UserName}:`);
      if (!p1) return;
      if (prompt("Повторите пароль:") !== p1) return toast("Пароли не совпадают", "err");
      run(() => api.patch(a["@odata.id"], { Password: p1 }), "Пароль изменён");
    });
    const del = h("button", { class: "btn small danger" }, "Удалить");
    del.addEventListener("click", () => {
      if (!confirm(`Удалить пользователя ${a.UserName}?`)) return;
      run(() => api.del(a["@odata.id"]), `${a.UserName} удалён`, rerender);
    });
    const root = a.UserName === "root";
    return h("tr", {}, h("td", {}, a.UserName), h("td", {}, root ? roleText(a.RoleId) : role), h("td", {}, root ? "" : h("label", { class: "inline" }, on, "вход")), h("td", { class: "row end" }, pw, root ? null : del));
  });
  const name = input("", { placeholder: "имя", size: 12, autocomplete: "off" });
  const pass = input("", { type: "password", placeholder: "пароль", size: 12, autocomplete: "new-password" });
  const role = h("select", {}, ...ROLES.map(([k, t]) => h("option", { value: k, selected: k === "ReadOnly" }, t)));
  const add = h("button", { class: "btn primary" }, "Добавить");
  add.addEventListener("click", () => {
    if (!name.value.trim() || !pass.value) return toast("Нужны имя и пароль", "err");
    run(() => api.post("/redfish/v1/AccountService/Accounts", { UserName: name.value.trim(), Password: pass.value, RoleId: role.value, Enabled: true }), `${name.value.trim()} добавлен`, rerender);
  });
  return h(
    "div",
    { class: "card", id: "users-card" },
    h("h3", {}, "Пользователи"),
    h("table", { class: "tbl" }, h("tbody", {}, rows)),
    h("div", { class: "row" }, name, pass, role, add),
    h("p", { class: "muted small" }, "Пароль VNC для внешних VNC-клиентов меняется командой vncpasswd в консоли BMC; в веб-интерфейсе он не нужен."),
  );
}

export function ldapCard(ldap, rerender) {
  if (!ldap) return h("div", { class: "card", id: "ldap-card" }, h("h3", {}, "LDAP"), h("p", { class: "muted" }, "Эта прошивка без LDAP."));
  const ss = (ldap.LDAPService && ldap.LDAPService.SearchSettings) || {};
  const map = (ldap.RemoteRoleMapping || [])[0] || {};
  const on = h("input", { type: "checkbox", checked: !!ldap.ServiceEnabled });
  const uri = input((ldap.ServiceAddresses || [])[0], { placeholder: "ldap://192.168.1.10 или ldaps://…" });
  const base = input((ss.BaseDistinguishedNames || [])[0], { placeholder: "dc=example,dc=com" });
  const user = input(ss.UsernameAttribute || "uid");
  const group = input(ss.GroupsAttribute || "gidNumber");
  const bind = input((ldap.Authentication || {}).Username, { placeholder: "cn=admin,dc=example,dc=com" });
  const bindpw = input("", { type: "password", placeholder: "не менять", autocomplete: "new-password" });
  const rgroup = input(map.RemoteGroup, { placeholder: "группа LDAP" });
  const lrole = h("select", {}, ...ROLES.map(([k, t]) => h("option", { value: k, selected: (map.LocalRole || "Administrator") === k }, t)));
  const save = h("button", { class: "btn primary" }, "Сохранить");
  save.addEventListener("click", () => {
    let body;
    if (!on.checked) body = { LDAP: { ServiceEnabled: false } };
    else {
      if (!uri.value.trim() || !base.value.trim()) return toast("Нужны адрес сервера и база поиска", "err");
      const auth = { Username: bind.value.trim() };
      if (bindpw.value) auth.Password = bindpw.value;
      body = {
        LDAP: {
          ServiceEnabled: true,
          ServiceAddresses: [uri.value.trim()],
          Authentication: auth,
          LDAPService: { SearchSettings: { BaseDistinguishedNames: [base.value.trim()], UsernameAttribute: user.value.trim(), GroupsAttribute: group.value.trim() } },
        },
      };
      if (rgroup.value.trim()) body.LDAP.RemoteRoleMapping = [{ RemoteGroup: rgroup.value.trim(), LocalRole: lrole.value }];
    }
    run(() => api.patch("/redfish/v1/AccountService", body), on.checked ? "LDAP включён" : "LDAP выключен", rerender);
  });
  return h(
    "div",
    { class: "card", id: "ldap-card" },
    h("h3", {}, "LDAP"),
    h("label", { class: "inline" }, on, "Вход пользователей LDAP"),
    field("Сервер", uri),
    field("База поиска", base),
    h("div", { class: "row" }, field("Атрибут имени", user), field("Атрибут группы", group)),
    field("Учётная запись для поиска", bind),
    field("Её пароль", bindpw),
    h("div", { class: "row" }, field("Группа LDAP", rgroup), field("Роль на BMC", lrole)),
    h("div", { class: "row end" }, save),
  );
}

export function syslogCard(sys, rerender) {
  if (!sys) return h("div", { class: "card", id: "syslog-card" }, h("h3", {}, "Удалённый журнал"), h("p", { class: "muted" }, "Эта прошивка без удалённого syslog."));
  const P = "/xyz/openbmc_project/logging/config/remote/attr/";
  const addr = input(sys.Address, { placeholder: "адрес сервера; пусто — не отправлять" });
  const port = input(sys.Port || 514, { type: "number", min: 1, max: 65535, size: 6 });
  const save = h("button", { class: "btn primary" }, "Сохранить");
  save.addEventListener("click", () =>
    run(async () => {
      await api.put(P + "Address", { data: addr.value.trim() });
      await api.put(P + "Port", { data: Number(port.value) || 514 });
    }, addr.value.trim() ? `Журнал уходит на ${addr.value.trim()}:${port.value}` : "Удалённый журнал выключен", rerender),
  );
  return h(
    "div",
    { class: "card", id: "syslog-card" },
    h("h3", {}, "Удалённый журнал (syslog)"),
    h("p", { class: "muted small" }, "Весь журнал BMC по TCP на сервер syslog (rsyslog, syslog-ng)."),
    h("div", { class: "row" }, field("Сервер", addr), field("Порт TCP", port)),
    h("div", { class: "row end" }, save),
  );
}

export function snmpCard(managers, rerender) {
  if (!managers) return h("div", { class: "card", id: "snmp-card" }, h("h3", {}, "SNMP-трапы"), h("p", { class: "muted" }, "Эта прошивка без SNMP."));
  const rows = Object.entries(managers).map(([path, m]) => {
    const del = h("button", { class: "btn small danger" }, "Убрать");
    del.addEventListener("click", () => run(() => api.post(path + "/action/Delete", { data: [] }), `${m.Address} убран`, rerender));
    return h("tr", {}, h("td", { class: "mono" }, `${m.Address}:${m.Port}`), h("td", { class: "row end" }, del));
  });
  const addr = input("", { placeholder: "адрес получателя" });
  const port = input(162, { type: "number", min: 1, max: 65535, size: 6 });
  const add = h("button", { class: "btn primary" }, "Добавить");
  add.addEventListener("click", () => {
    if (!addr.value.trim()) return toast("Нужен адрес", "err");
    run(() => api.post("/xyz/openbmc_project/network/snmp/manager/action/Client", { data: [addr.value.trim(), Number(port.value) || 162] }), `Трапы пойдут на ${addr.value.trim()}`, rerender);
  });
  return h(
    "div",
    { class: "card", id: "snmp-card" },
    h("h3", {}, "SNMP-трапы"),
    h("p", { class: "muted small" }, "События BMC (предупреждения и хуже) как трапы SNMPv2c, community public, MIB OpenBMC (49871)."),
    rows.length ? h("table", { class: "tbl" }, h("tbody", {}, rows)) : h("p", { class: "muted" }, "Получателей нет."),
    h("div", { class: "row" }, field("Получатель", addr), field("Порт UDP", port), add),
  );
}
