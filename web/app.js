"use strict";

// ETA Audio control panel: a sidebar of tabs, one per endpoint plus System. Each
// endpoint's tab carries its on/off switch and status; the selected tab shows all
// of that endpoint's options in one panel.

const $ = (id) => document.getElementById(id);
const STATE_TEXT = {
  active: "Running",
  activating: "Starting…",
  deactivating: "Stopping…",
  inactive: "Off",
  failed: "Failed",
  missing: "Not installed",
};
let pollTimer = null;
let defaultPassword = false;
let devices = [];
let current = null;            // selected tab id
const panels = new Map();      // id -> { row, tab, box, panel, ep, onEdit }
const busy = new Set();

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Requested-With": "rpi-audio-web" },
    body: JSON.stringify(body),
  };
  const res = await fetch(path, { credentials: "same-origin", ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

let errorFromRefresh = false;
function showError(message, fromRefresh = false) {
  errorFromRefresh = fromRefresh;
  $("error").textContent = message || "";
  $("error").hidden = !message;
}

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

// ------------------------------------------------------------------ tabs
// a tab row: the tab itself (name + status) and, for endpoints, its on/off switch
function addTab(id, label, panel, withSwitch) {
  const tab = el("button", { type: "button", className: "tab", id: `tab-${id}`, tabIndex: -1 },
    el("span", { className: "dot" }),
    el("span", { className: "tab-text" },
      el("span", { className: "tab-label", textContent: label }),
      withSwitch ? el("span", { className: "tab-state" }) : null));
  tab.setAttribute("role", "tab");
  tab.setAttribute("aria-selected", "false");
  tab.setAttribute("aria-controls", `panel-${id}`);
  tab.addEventListener("click", () => select(id, true));
  const row = el("div", { className: "tab-row" }, tab);
  row.setAttribute("role", "presentation");
  let box = null;
  if (withSwitch) {
    box = el("input", { type: "checkbox" });
    box.setAttribute("aria-label", `${label}: on at boot and running`);
    row.append(el("label", { className: "switch", title: "On: starts at boot and runs now" }, box, el("span")));
  }
  $("tabs").append(row);
  panel.id = `panel-${id}`;
  panel.setAttribute("aria-labelledby", tab.id);
  panel.hidden = true;
  $("stage").append(panel);
  return { row, tab, box };
}

function select(id, focus = false) {
  if (!panels.has(id)) id = panels.keys().next().value;
  current = id;
  for (const [key, { row, tab, panel }] of panels) {
    const on = key === id;
    row.classList.toggle("selected", on);
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
    panel.hidden = !on;
  }
  const { tab } = panels.get(id);
  tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  if (focus) tab.focus();
  // phones: the panel is below the tab list, so bring it into view
  if (focus && matchMedia("(max-width: 760px)").matches) panels.get(id).panel.scrollIntoView({ behavior: "smooth" });
  history.replaceState(null, "", `#${id}`);
}

// arrow keys move between tabs, as in any tab list
$("tabs").addEventListener("keydown", (ev) => {
  const ids = [...panels.keys()];
  const i = ids.indexOf(current);
  if (ev.target.type === "checkbox") return;
  const next = { ArrowDown: i + 1, ArrowUp: i - 1, ArrowRight: i + 1, ArrowLeft: i - 1,
    Home: 0, End: ids.length - 1 }[ev.key];
  if (next === undefined) return;
  ev.preventDefault();
  select(ids[(next + ids.length) % ids.length], true);
});

// ------------------------------------------------------------------ option fields
function field(s) {
  const help = s.help ? el("small", { textContent: s.help }) : null;
  let input;
  if (s.type === "bool") {
    input = el("input", { type: "checkbox", name: s.key });
    return el("label", { className: "field check" },
      el("span", { className: "switch" }, input, el("span")),
      el("span", { className: "check-text" }, el("span", { textContent: s.label }), help));
  }
  if (s.type === "select" || s.type === "device") {
    input = el("select", { name: s.key });
    if (s.empty) input.dataset.empty = s.empty;
    for (const [value, text] of s.options || []) input.append(el("option", { value, textContent: text }));
  } else {
    input = el("input", {
      name: s.key, type: s.type === "number" ? "number" : "text",
      placeholder: s.placeholder || "", autocomplete: "off", spellcheck: false,
    });
    if (s.type === "number") Object.assign(input, { min: s.min ?? 0, max: s.max ?? 999999, step: 1 });
    else input.maxLength = 40;
  }
  return el("label", { className: "field" + (s.type === "device" ? " wide" : "") },
    el("span", { className: "field-label", textContent: s.label }), input, help);
}

function fillDevices(select, value) {
  const empty = select.dataset.empty || "System default (card 0)";
  select.replaceChildren(el("option", { value: "", textContent: empty }));
  for (const d of devices) select.append(el("option", { value: d.value, textContent: d.label, title: d.value }));
  if (value && !devices.some((d) => d.value === value)) {
    select.append(el("option", { value, textContent: `${value} (not connected)` }));
  }
  select.value = value;
}

function formValues(form, settings) {
  const out = {};
  for (const s of settings) {
    const input = form.elements[s.key];
    out[s.key] = s.type === "bool" ? input.checked : input.value.trim();
  }
  return out;
}

function setValues(form, settings) {
  for (const s of settings) {
    const input = form.elements[s.key];
    if (s.type === "bool") input.checked = s.value === "1";
    else if (s.type === "device") fillDevices(input, s.value);
    else input.value = s.value;
  }
  form.dataset.saved = JSON.stringify(formValues(form, settings));
}

function isDirty(form, settings) {
  return form.dataset.saved !== JSON.stringify(formValues(form, settings));
}

// ------------------------------------------------------------------ endpoint panels
function buildEndpoint(ep) {
  const panel = $("endpoint-panel").content.firstElementChild.cloneNode(true);
  panel.querySelector(".name").textContent = ep.name;
  panel.querySelector(".desc").textContent = ep.desc;
  panel.querySelector(".note").textContent = ep.note || "";

  panel.querySelector(".restart").addEventListener("click", () => restart(ep.id));

  const form = panel.querySelector(".options");
  const fields = form.querySelector(".fields");
  if (ep.settings.length) {
    for (const s of ep.settings) fields.append(field(s));
    panel.querySelector(".info").textContent = ep.info || "";
  } else {
    // nothing to set here: the options panel says where it is set up instead
    const none = form.querySelector(".no-options");
    none.hidden = false;
    if (ep.info) none.textContent = ep.info;
    form.querySelector(".savebar").hidden = true;
  }
  const msg = form.querySelector(".saved-msg");
  const save = form.querySelector(".save");
  const revert = form.querySelector(".revert");
  const onEdit = () => {
    const dirty = ep.settings.length > 0 && isDirty(form, panels.get(ep.id).ep.settings);
    save.disabled = revert.disabled = !dirty;
    if (dirty) msg.textContent = "Unsaved changes";
    else if (msg.textContent === "Unsaved changes") msg.textContent = "";
    panels.get(ep.id).tab.classList.toggle("dirty", dirty);
  };
  form.addEventListener("input", onEdit);
  form.addEventListener("change", onEdit);
  revert.addEventListener("click", () => { setValues(form, panels.get(ep.id).ep.settings); onEdit(); });
  form.addEventListener("submit", (ev) => { ev.preventDefault(); saveSettings(ep.id); });

  const { row, tab, box } = addTab(ep.id, ep.name, panel, true);
  box.addEventListener("change", () => toggle(ep.id, box.checked));
  panels.set(ep.id, { row, tab, box, panel, ep, onEdit });
  setValues(form, ep.settings);
}

function updateEndpoint(ep) {
  const entry = panels.get(ep.id);
  if (!entry) return;
  entry.ep = ep;
  const { row, tab, box, panel } = entry;
  const cls = `state-${ep.state}` + (ep.installed ? "" : " missing") + (ep.enabled ? " enabled" : "");
  const isBusy = busy.has(ep.id) ? " busy" : "";
  row.className = `tab-row ${cls}${isBusy}` + (row.classList.contains("selected") ? " selected" : "");
  tab.className = "tab" + (tab.classList.contains("dirty") ? " dirty" : "");
  panel.className = `panel ${cls}${isBusy}`;

  // keep device lists current (a DAC plugged in later) without touching unsaved edits
  const form = panel.querySelector(".options");
  if (ep.settings.length && !isDirty(form, ep.settings) && !form.contains(document.activeElement)) {
    setValues(form, ep.settings);
  }
  if (busy.has(ep.id)) return;

  box.checked = ep.enabled;
  box.disabled = !ep.installed;
  panel.querySelector(".restart").disabled = ep.state !== "active" && ep.state !== "failed";
  let text = STATE_TEXT[ep.state] || ep.state;
  if (ep.state === "active" && !ep.enabled) text += " (off at next boot)";
  if (ep.state === "inactive" && ep.enabled) text = "On at boot, not running";
  panel.querySelector(".state").textContent = text;
  tab.querySelector(".tab-state").textContent = text;
}

function render(endpoints) {
  const first = panels.size === 0;
  for (const ep of endpoints) {
    if (!panels.has(ep.id)) buildEndpoint(ep);
    updateEndpoint(ep);
  }
  if (first) {
    buildSystem();
    select(location.hash.slice(1) || endpoints[0].id);
  }
}

function buildSystem() {
  const panel = $("system-panel").content.firstElementChild.cloneNode(true);
  const { row, tab } = addTab("system", "System", panel, false);
  row.classList.add("system");
  panels.set("system", { row, tab, panel });
  panel.querySelector("#password-form").addEventListener("submit", changePassword);
}

// ------------------------------------------------------------------ actions
async function refresh() {
  try {
    const data = await api("/api/endpoints");
    devices = data.devices;
    render(data.endpoints);
    if (errorFromRefresh) showError(""); // only clear our own error, not a failed switch
  } catch (e) {
    if (e.status === 401) return showLogin();
    showError(`Could not read the services: ${e.message}`, true);
  }
}

async function act(id, body, busyText) {
  const { row, tab, box, panel, ep } = panels.get(id);
  busy.add(id);
  box.disabled = true;
  row.classList.add("busy");
  panel.classList.add("busy");
  panel.querySelector(".state").textContent = busyText;
  tab.querySelector(".tab-state").textContent = busyText;
  try {
    const updated = await api(`/api/endpoints/${id}`, body);
    busy.delete(id);
    updateEndpoint(updated);
    showError("");
  } catch (e) {
    busy.delete(id);
    if (body.enabled !== undefined) box.checked = !body.enabled;   // put the switch back
    showError(`${ep.name}: ${e.message}`);
    if (e.status === 401) return showLogin();
    refresh();
  } finally {
    row.classList.remove("busy");
    panel.classList.remove("busy");
  }
}

const toggle = (id, on) => act(id, { enabled: on }, on ? "Starting…" : "Stopping…");
const restart = (id) => act(id, { action: "restart" }, "Restarting…");

async function saveSettings(id) {
  const entry = panels.get(id);
  const form = entry.panel.querySelector(".options");
  const msg = form.querySelector(".saved-msg");
  const save = form.querySelector(".save");
  save.disabled = true;
  msg.textContent = "Saving…";
  try {
    const updated = await api(`/api/endpoints/${id}/settings`, formValues(form, entry.ep.settings));
    entry.ep = updated;
    setValues(form, updated.settings);
    msg.textContent = updated.state === "active" ? "Saved and restarted." : "Saved. Used next time it starts.";
    entry.onEdit();
    updateEndpoint(updated);
  } catch (e) {
    msg.textContent = "";
    save.disabled = false;
    showError(`${entry.ep.name}: ${e.message}`);
    if (e.status === 401) showLogin();
  }
}

async function changePassword(ev) {
  ev.preventDefault();
  $("pw-msg").textContent = "";
  try {
    await api("/api/password", { current: $("pw-current").value, new: $("pw-new").value });
    $("pw-current").value = $("pw-new").value = "";
    $("pw-msg").textContent = "Password changed. Other browsers were logged out.";
    defaultPassword = false;
    $("default-banner").hidden = true;
  } catch (e) {
    $("pw-msg").textContent = e.message;
  }
}

// ------------------------------------------------------------------ session
function showLogin(message) {
  clearInterval(pollTimer);
  $("app").hidden = true;
  $("logout").hidden = true;
  $("login").hidden = false;
  $("default-banner").hidden = true;
  $("login-msg").textContent = message || "";
  $("login-password").focus();
}

async function showApp() {
  $("login").hidden = true;
  $("app").hidden = false;
  $("logout").hidden = false;
  $("default-banner").hidden = !defaultPassword;
  await refresh();
  clearInterval(pollTimer);
  pollTimer = setInterval(refresh, 5000);
}

async function start() {
  try {
    const s = await api("/api/session");
    $("host").textContent = s.hostname;
    document.title = `${s.hostname} · ETA Audio`;
    defaultPassword = s.defaultPassword;
    if (s.authenticated) showApp();
    else showLogin(s.passwordSet ? "" : "No password is set. Run rpi-audio-web-passwd over SSH.");
  } catch (e) {
    showError(e.message);
  }
}

$("login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("login-msg").textContent = "";
  try {
    await api("/api/login", { password: $("login-password").value });
    $("login-password").value = "";
    showApp();
  } catch (e) {
    $("login-msg").textContent = e.message;
  }
});

$("logout").addEventListener("click", async () => {
  await api("/api/logout", {}).catch(() => {});
  showLogin();
});

$("default-link").addEventListener("click", (ev) => {
  ev.preventDefault();
  select("system", true);
});

window.addEventListener("beforeunload", (ev) => {
  for (const { tab } of panels.values()) if (tab.classList.contains("dirty")) ev.preventDefault();
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("app").hidden) refresh();
});

start();
