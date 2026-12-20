"use strict";

// ODE control panel: a sidebar of tabs, one per endpoint plus System. Each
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

// ------------------------------------------------------------------ themes (System > Appearance)
// The ids match app.css and server.py; the Pi stores the choice, this browser remembers it
// for theme.js so the next visit starts in the right colours.
const THEMES = [
  { id: "wireframe", name: "Wireframe", desc: "ETA's site: black, cream and bronze line work. The default." },
  { id: "ode", name: "ODE violet", desc: "The same wireframe in ODE's indigo and lavender." },
  { id: "walnut", name: "Walnut", desc: "Warm minimal: deep brown, cream, hairlines." },
  { id: "studio", name: "Studio", desc: "Rack gear: brass rules on a dotted grid." },
];
let theme = document.documentElement.getAttribute("data-theme") || "wireframe";

function applyTheme(id) {
  if (!THEMES.some((t) => t.id === id)) id = "wireframe";
  theme = id;
  document.documentElement.setAttribute("data-theme", id);
  try { localStorage.setItem("ode-theme", id); } catch (e) { /* storage blocked */ }
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
  if (bg) document.querySelector('meta[name="theme-color"]').content = bg;
  document.querySelectorAll(".theme-card").forEach((c) => c.setAttribute("aria-checked", String(c.dataset.theme === id)));
  terms.forEach((t) => { t.xterm.options.theme = termColours(); });
}

function themeCard(t) {
  const card = el("div", { className: "theme-card", role: "radio", tabIndex: 0 },
    el("div", { className: "tp-panel", ariaHidden: "true" },
      el("div", { className: "tp-side" }),
      el("div", { className: "tp-main" },
        el("span", { className: "tp-label", textContent: "Output" }),
        el("span", { className: "tp-bar" }, el("i")),
        el("span", { className: "tp-btn" }))),
    el("span", { className: "tp-name", textContent: t.name }),
    el("span", { className: "tp-desc", textContent: t.desc }));
  card.dataset.theme = t.id;
  card.setAttribute("aria-checked", String(t.id === theme));
  const pick = () => chooseTheme(t.id);
  card.addEventListener("click", pick);
  card.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); } });
  return card;
}

async function chooseTheme(id) {
  if (id === theme) return;
  const before = theme;
  applyTheme(id);
  const msg = $("theme-msg");
  msg.textContent = "Saving…";
  try {
    await api("/api/theme", { theme: id });
    msg.textContent = "Saved on the Pi.";
  } catch (e) {
    applyTheme(before);
    msg.textContent = `Not saved: ${e.message}`;
  }
}

// the terminal's colours, from the theme in use when it opens
function termColours() {
  const v = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return { background: v("--field"), foreground: v("--text"), cursor: v("--accent-soft"), selectionBackground: v("--card-edge") };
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
  if (id === "performance") { loadPerformance(); loadMonitor(); }
  else if (id === "system") { loadNetwork(); loadTls(); loadUpdates(); }
  else if (!panels.get(id).built) loadSettings(id);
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
  const warn = s.warn ? el("small", { className: "warn-inline", hidden: true }) : null;
  return el("label", { className: "field" + (s.type === "device" ? " wide" : "") },
    el("span", { className: "field-label", textContent: s.label }), input, help, warn);
}

// names of the endpoints that are on, other than this one
function othersOn(id) {
  return [...panels.values()].filter((p) => p.ep && p.ep.id !== id && p.ep.enabled).map((p) => p.ep.name);
}

// a setting's "warn": {value: text} shows under it while that value is chosen;
// {others} becomes the other endpoints that are on
function updateWarnings(form, ep) {
  for (const s of ep.settings) {
    if (!s.warn) continue;
    const node = form.elements[s.key].closest(".field").querySelector(".warn-inline");
    const text = s.warn[form.elements[s.key].value];
    const others = othersOn(ep.id);
    node.textContent = text ? text.replace("{others}", others.length ? others.join(", ") : "none right now") : "";
    node.hidden = !text;
  }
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
  panel.querySelector(".install-name").textContent = ep.name;
  panel.querySelector(".install-btn").textContent = `Install ${ep.name}`;
  panel.querySelector(".install-what").textContent = `${ep.desc}.` + (ep.info ? ` ${ep.info}` : "");
  panel.querySelector(".install-btn").addEventListener("click", () => addonJob(ep.id, "install"));
  panel.querySelector(".remove-btn").textContent = `Remove ${ep.name}`;
  panel.querySelector(".remove-btn").addEventListener("click", (ev) => removeAddon(ep.id, ev.target));

  const form = panel.querySelector(".options");
  if (!ep.hasSettings) {
    // nothing to set here: the options panel says where it is set up instead
    const none = form.querySelector(".no-options");
    none.hidden = false;
    if (ep.info) none.textContent = ep.info;
    form.querySelector(".savebar").hidden = true;
  } else {
    form.querySelector(".fields").append(el("p", { className: "muted loading", textContent: "Loading settings…" }));
  }
  const msg = form.querySelector(".saved-msg");
  const save = form.querySelector(".save");
  const revert = form.querySelector(".revert");
  const onEdit = () => {
    const loaded = panels.get(ep.id).ep.settings;
    const dirty = loaded.length > 0 && isDirty(form, loaded);
    save.disabled = revert.disabled = !dirty;
    if (dirty) msg.textContent = "Unsaved changes";
    else if (msg.textContent === "Unsaved changes") msg.textContent = "";
    panels.get(ep.id).tab.classList.toggle("dirty", dirty);
    updateWarnings(form, panels.get(ep.id).ep);
  };
  form.addEventListener("input", onEdit);
  form.addEventListener("change", onEdit);
  revert.addEventListener("click", () => { setValues(form, panels.get(ep.id).ep.settings); onEdit(); });
  form.addEventListener("submit", (ev) => { ev.preventDefault(); saveSettings(ep.id); });

  // the first endpoint that isn't installed starts the sidebar's second group
  if (!ep.installed && !document.querySelector(".tab-group")) {
    $("tabs").append(el("p", { className: "tab-group", textContent: "Not installed" }));
  }
  const { row, tab, box } = addTab(ep.id, ep.name, panel, true);
  box.addEventListener("change", () => toggle(ep.id, box.checked));
  panels.set(ep.id, { row, tab, box, panel, ep: { ...ep, settings: [] }, onEdit, built: false });
}

// an endpoint's settings, fetched when its tab is opened or it's switched on
function applySettings(full) {
  const entry = panels.get(full.id);
  if (!entry || !full.settings) return;
  if (full.devices) devices = full.devices;
  const form = entry.panel.querySelector(".options");
  if (!entry.built) {
    const fields = form.querySelector(".fields");
    fields.replaceChildren(...full.settings.map(field));
    entry.panel.querySelector(".info").textContent = full.info || "";
    entry.built = true;
    entry.ep = full;
    setValues(form, full.settings);
  } else {
    // keep device lists current (a DAC plugged in later) without touching unsaved edits
    const dirty = isDirty(form, entry.ep.settings);
    entry.ep = { ...entry.ep, ...full };
    if (!dirty && !form.contains(document.activeElement)) setValues(form, full.settings);
  }
  entry.onEdit();
}

async function loadSettings(id) {
  const entry = panels.get(id);
  if (!entry || !entry.ep || !entry.ep.hasSettings || !entry.ep.installed) return;
  try {
    const full = await api(`/api/endpoints/${id}`);
    applySettings(full);
    updateEndpoint(full);
  } catch (e) {
    if (e.status === 401) return showLogin();
    if (!entry.built) entry.panel.querySelector(".loading").textContent = `Couldn't load the settings: ${e.message}`;
  }
}

function updateEndpoint(ep) {
  const entry = panels.get(ep.id);
  if (!entry) return;
  entry.ep = { ...ep, settings: ep.settings || entry.ep.settings };   // keep loaded settings
  const { row, tab, box, panel } = entry;
  const cls = `state-${ep.state}` + (ep.installed ? "" : " missing") + (ep.enabled ? " enabled" : "");
  const isBusy = busy.has(ep.id) ? " busy" : "";
  row.className = `tab-row ${cls}${isBusy}` + (row.classList.contains("selected") ? " selected" : "");
  tab.className = "tab" + (tab.classList.contains("dirty") ? " dirty" : "");
  panel.className = `panel ${cls}${isBusy}`;

  if (busy.has(ep.id)) return;

  box.checked = ep.enabled;
  box.disabled = !ep.installed;
  box.closest(".switch").hidden = !ep.installed;
  panel.querySelector(".install-prompt").hidden = ep.installed;
  panel.querySelector(".options").hidden = !ep.installed;
  panel.querySelector(".restart").hidden = !ep.installed;
  panel.querySelector(".restart").disabled = ep.state !== "active" && ep.state !== "failed";
  let text = STATE_TEXT[ep.state] || ep.state;
  if (ep.state === "active" && !ep.enabled) text += " (off at next boot)";
  if (ep.state === "inactive" && ep.enabled) text = "On at boot, not running";
  panel.querySelector(".state").textContent = text;
  tab.querySelector(".tab-state").textContent = text;
  showAddonJob(entry, ep);
}

// ------------------------------------------------------------------ add-ons
// Every player but ETA is an add-on (addons.py): Install downloads its signed module for
// this version and board; progress comes back in the endpoint's "job".
const JOB_TEXT = { starting: "Starting…", checking: "Checking the signature…", downloading: "Downloading",
  installing: "Installing…", removing: "Removing…" };
const jobRunning = (ep) => !!(ep.job && ep.job.state in JOB_TEXT);
let jobTimer = null;

function showAddonJob(entry, ep) {
  const { panel, tab } = entry;
  const running = jobRunning(ep);
  const btn = panel.querySelector(".install-btn");
  const prog = panel.querySelector(".install-progress");
  btn.disabled = !ep.addon || running;
  let text = "";
  if (running) {
    text = JOB_TEXT[ep.job.state];
    if (ep.job.state === "downloading" && ep.job.total) {
      text += ` ${MB(ep.job.done || 0)} of ${MB(ep.job.total)} (${Math.floor(100 * (ep.job.done || 0) / ep.job.total)} %)`;
    }
  } else if (ep.job && ep.job.state === "failed" && !ep.installed) {
    text = `Not installed: ${ep.job.message || "it failed"}`;
  } else if (ep.job && ep.job.state === "removed" && !ep.installed) {
    text = "Removed.";
  }
  prog.textContent = text;
  prog.hidden = !text;
  prog.classList.toggle("bad", !running && !!ep.job && ep.job.state === "failed");
  if (running) {
    tab.querySelector(".tab-state").textContent = ep.job.state === "removing" ? "Removing…" : "Installing…";
  }
  const manage = panel.querySelector(".addon-manage");
  manage.hidden = !(ep.addon && ep.installed);
  const rbtn = panel.querySelector(".remove-btn");
  rbtn.disabled = running;
  const rmsg = panel.querySelector(".remove-msg");
  rmsg.textContent = running && ep.job.state === "removing" ? "Removing…"
    : ep.job && ep.job.state === "failed" && ep.installed ? ep.job.message || "" : "";
  rmsg.classList.toggle("bad", !!ep.job && ep.job.state === "failed");
}

async function addonJob(id, job) {
  const entry = panels.get(id);
  try {
    const ep = await api(`/api/endpoints/${id}/${job}`, {});
    updateEndpoint(ep);
    showError("");
  } catch (e) {
    if (e.status === 401) return showLogin();
    showError(`${entry.ep.name}: ${e.message}`);
  }
  followJobs();
}

function removeAddon(id, btn) {
  if (btn.dataset.armed !== "1") {       // a second click confirms, as for updates
    btn.dataset.armed = "1";
    const label = btn.textContent;
    btn.textContent = "Click again to remove it";
    setTimeout(() => { btn.dataset.armed = ""; btn.textContent = label; }, 5000);
    return;
  }
  btn.dataset.armed = "";
  btn.textContent = `Remove ${panels.get(id).ep.name}`;
  addonJob(id, "remove");
}

// while an add-on installs, read the endpoints more often than the usual 5 s
function followJobs() {
  if (jobTimer) return;
  if ([...panels.values()].some((p) => p.ep && jobRunning(p.ep))) jobTimer = setTimeout(() => { jobTimer = null; refresh(); }, 1500);
}

// the sidebar follows the server's order (ETA, installed, then "Not installed"): an
// endpoint moves between the groups when it's installed or removed
function regroup(endpoints) {
  const tabs = $("tabs");
  const anchor = tabs.querySelector(".tab-row.system");
  let header = tabs.querySelector(".tab-group");
  if (!header) header = el("p", { className: "tab-group", textContent: "Not installed" });
  let headerPlaced = false;
  for (const ep of endpoints) {
    const entry = panels.get(ep.id);
    if (!entry) continue;
    if (!ep.installed && !headerPlaced) { tabs.insertBefore(header, anchor); headerPlaced = true; }
    tabs.insertBefore(entry.row, anchor);
  }
  header.hidden = !headerPlaced;
  if (!headerPlaced) tabs.insertBefore(header, anchor);
}

function render(endpoints) {
  const first = panels.size === 0;
  for (const ep of endpoints) {
    if (!panels.has(ep.id)) buildEndpoint(ep);
    updateEndpoint(ep);
  }
  // warnings that name the endpoints that are on
  for (const ep of endpoints) {
    const entry = panels.get(ep.id);
    // settings load for endpoints that are on (their warnings need them) and the open tab
    // (and an add-on's open tab, once it's installed)
    if ((ep.enabled || ep.id === current) && ep.installed && !entry.built && !entry.loading) {
      entry.loading = true; loadSettings(ep.id).finally(() => { entry.loading = false; });
    }
    updateWarnings(entry.panel.querySelector(".options"), entry.ep);
  }
  if (perf) perfWarnings();
  if (first) {
    buildPerformance();
    buildSystem();
    select(location.hash.slice(1) || endpoints[0].id);
  }
  regroup(endpoints);
  followJobs();
}

function buildSystem() {
  const panel = $("system-panel").content.firstElementChild.cloneNode(true);
  const { row, tab } = addTab("system", "System", panel, false);
  row.classList.add("system");
  panels.set("system", { row, tab, panel });
  panel.querySelector("#password-form").addEventListener("submit", changePassword);
  buildNetwork(panel);
  panel.querySelector("#upd-auto").addEventListener("change", (ev) => updateAction({ check: ev.target.checked }));
  panel.querySelector("#upd-check").addEventListener("click", () => updateAction({ action: "check" }, "Checking…"));
  panel.querySelector("#upd-install").addEventListener("click", installUpdate);
  panel.querySelector("#theme-cards").append(...THEMES.map(themeCard));
}

// ------------------------------------------------------------------ updates (System tab)
let updTimer = null;
const MB = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`;
const UPD_STATE = { starting: "Starting…", checking: "Checking the signature…", downloading: "Downloading",
  writing: "Writing to the card…", restarting: "Restarting into the new version…" };

function renderUpdates(u) {
  $("upd-current").textContent = u.version;
  $("upd-auto").checked = u.settings.check;
  const last = u.last, prog = u.progress, res = u.result;
  const r = $("upd-result");
  r.hidden = !res;
  if (res) {
    r.className = `status upd-result ${res.ok ? "" : "bad"}`;
    r.textContent = res.ok ? `Updated to ${res.version} (from ${res.from}).` : res.message || "The last update didn't finish.";
  }
  const running = prog && prog.state in UPD_STATE && Date.now() / 1000 - prog.time < 600;
  const state = $("upd-state");
  if (running) {
    let text = UPD_STATE[prog.state];
    if (prog.state === "downloading" && prog.total) text += ` ${Math.floor(100 * prog.done / prog.total)} %`;
    state.textContent = text; state.className = "tls-state on";
  } else if (last && last.available) {
    state.textContent = "update available"; state.className = "tls-state off";
  } else if (last && !last.error) {
    state.textContent = "up to date"; state.className = "tls-state on";
  } else { state.textContent = ""; }
  $("upd-msg").textContent = prog && prog.state === "failed" ? `Update failed: ${prog.message}`
    : last && last.error ? last.error
    : last ? `Last checked ${new Date(last.checked * 1000).toLocaleString()}` : "";
  const avail = $("upd-avail");
  avail.hidden = !(last && last.available) || running;
  if (last && last.available) {
    $("upd-latest").textContent = last.latest;
    $("upd-size").textContent = MB(last.size);
    $("upd-notes").href = last.notes || "#";
    $("upd-notes").hidden = !last.notes;
  }
  $("upd-install").disabled = !!running;
  clearTimeout(updTimer);
  if (running && prog.state === "restarting") {
    setTimeout(function wait() { fetch("/api/session").then(() => location.reload(), () => setTimeout(wait, 3000)); }, 25000);
  } else if (running) {
    updTimer = setTimeout(loadUpdates, 1500);
  }
}

async function loadUpdates() {
  try { renderUpdates(await api("/api/update")); } catch (e) { $("upd-msg").textContent = e.message; }
}

async function updateAction(body, busyText) {
  if (busyText) $("upd-msg").textContent = busyText;
  $("upd-check").disabled = true;
  try { renderUpdates(await api("/api/update", body)); } catch (e) { $("upd-msg").textContent = e.message; }
  $("upd-check").disabled = false;
}

async function installUpdate() {
  const btn = $("upd-install");
  if (btn.dataset.armed !== "1") {       // a second click confirms, no dialog
    btn.dataset.armed = "1";
    btn.textContent = "Click again to install and restart";
    setTimeout(() => { btn.dataset.armed = ""; btn.textContent = "Install and restart"; }, 5000);
    return;
  }
  btn.dataset.armed = ""; btn.textContent = "Install and restart";
  await updateAction({ action: "install" }, "Starting the update…");
}

// ------------------------------------------------------------------ Performance tab
let perf = null;           // last /api/performance answer
let monTimer = null;
const CORE_LABEL = (spec) => !spec ? "Any core" : spec.includes("-")
  ? `Cores ${spec.replace("-", "–")}` : `Core ${spec}`;

function buildPerformance() {
  const panel = $("performance-panel").content.firstElementChild.cloneNode(true);
  const { row, tab } = addTab("performance", "Performance", panel, false);
  row.classList.add("system", "perf");
  panels.set("performance", { row, tab, panel });
  const form = panel.querySelector("#perf-form");
  form.addEventListener("input", perfEdited);
  form.addEventListener("change", perfEdited);
  form.addEventListener("submit", (ev) => { ev.preventDefault(); savePerformance(); });
  panel.querySelector("#perf-revert").addEventListener("click", () => { setPerfValues(perf.settings); perfEdited(); $("perf-msg").textContent = ""; });
  panel.querySelector("#perf-reboot-btn").addEventListener("click", rebootPi);
  monTimer = setInterval(() => { if (current === "performance" && !document.hidden) loadMonitor(); }, 2000);
}

function perfFields(p) {
  const fields = $("perf-fields");
  const sel = (key, label, options, help, wide) => {
    const n = field({ key, type: "select", label, options, help });
    if (wide) n.classList.add("wide");
    return n;
  };
  fields.replaceChildren(
    el("h3", { className: "group", textContent: "CPU" }),
    sel("governor", "CPU governor", p.governors,
      "How the clock speed follows the load. Performance avoids speed changes while playing; it runs warmer."),
    sel("irq_core", "Network and USB interrupts", [["", "Kernel default (core 0)"], ...[0, 1, 2, 3].map((c) => [String(c), `Core ${c}`])],
      "The core that handles Ethernet and USB interrupts. On a Pi 4 or 5 the USB ones can't move (behind PCIe); Ethernet's can."),
    el("h3", { className: "group", textContent: "Cores" }),
    sel("cores", "Cores in use", [["4", "All 4"], ["3", "3 (core 3 parked)"], ["2", "2 (cores 2–3 parked)"], ["1", "1 (cores 1–3 parked)"]],
      "Parked cores are switched off: less heat and power, less to go wrong. Needs a restart of the Pi."),
    sel("isolated", "Reserved cores", p.isolatedOptions,
      "Kept free of everything but what you pin there (isolcpus, nohz_full, rcu_nocbs), e.g. ETA's busy-mode polling core. Needs a restart."),
    el("h3", { className: "group", textContent: "Affinity: the cores each endpoint runs on" }),
    ...p.endpoints.map((e) => sel(`aff-${e.id}`, e.name, p.coreSets.map((c) => [c, CORE_LABEL(c)]))),
    el("p", { className: "field-help-row muted", textContent: "ETA isn't listed: it places itself (its polling and interrupt cores are in ETA's tab). Applied at once, and to restarts. Pinning several running endpoints to the same core, or leaving them few cores, makes them compete and can reduce performance." }),
    el("div", { className: "field-warn perf-warn", id: "perf-warn", hidden: true }),
  );
}

function perfValues() {
  const f = $("perf-form").elements;
  const v = { governor: f.governor.value, cores: Number(f.cores.value), isolated: f.isolated.value,
    irq_core: f.irq_core.value, affinity: {} };
  for (const e of perf.endpoints) if (f[`aff-${e.id}`].value) v.affinity[e.id] = f[`aff-${e.id}`].value;
  return v;
}

function setPerfValues(s) {
  const f = $("perf-form").elements;
  for (const k of ["governor", "isolated", "irq_core"]) f[k].value = s[k];
  f.cores.value = String(s.cores);
  for (const e of perf.endpoints) f[`aff-${e.id}`].value = s.affinity[e.id] || "";
  $("perf-form").dataset.saved = JSON.stringify(perfValues());
}

function perfEdited() {
  const form = $("perf-form");
  const v = perfValues();
  // a parked core can't be picked for anything
  for (const opt of form.querySelectorAll("select option")) {
    const sel = opt.parentElement.name;
    if (!["isolated", "irq_core"].includes(sel) && !sel.startsWith("aff-")) continue;
    const cores = (opt.value.match(/\d/g) || []).map(Number);
    opt.disabled = cores.some((c) => c >= v.cores);
  }
  const dirty = form.dataset.saved !== JSON.stringify(v);
  $("perf-save").disabled = !dirty;
  $("perf-revert").disabled = !dirty;
  panels.get("performance").tab.classList.toggle("dirty", dirty);
  perfWarnings();
}

// warn when endpoints that are on will compete for the same cores
function perfWarnings() {
  const node = $("perf-warn");
  if (!node || !perf) return;
  const v = perfValues();
  const on = perf.endpoints.filter((e) => panels.get(e.id)?.ep?.enabled);
  // every endpoint that's on, ETA included (it isn't in the affinity list: it places itself)
  const running = [...panels.values()].filter((p) => p.ep && p.ep.enabled).map((p) => p.ep.name);
  const reserved = perfCpus(v.isolated);
  const free = [...Array(v.cores).keys()].filter((c) => !reserved.has(c));
  const warn = [];
  // pinned endpoints that are on and share a core
  const byCore = new Map();
  for (const e of on) {
    const spec = v.affinity[e.id];
    if (!spec) continue;
    for (const c of perfCpus(spec)) byCore.set(c, [...(byCore.get(c) || []), e.name]);
  }
  for (const [c, names] of [...byCore].sort((a, b) => a[0] - b[0]))
    if (names.length > 1) warn.push(`${names.join(" and ")} are pinned to core ${c} together: they take turns on it and may stutter or lose performance.`);
  const single = on.filter((e) => v.affinity[e.id] && perfCpus(v.affinity[e.id]).size === 1);
  if (single.length && running.length > 1)
    warn.push("An endpoint pinned to a single core can't move when that core is busy; with several programs running, performance may drop.");
  if (running.length > 1 && free.length <= 2 && (reserved.size || v.cores < 4))
    warn.push(`${running.length} endpoints are on (${running.join(", ")}) and only ${free.length === 1 ? "1 core is" : free.length + " cores are"} left for them and the system${reserved.size ? " (the rest are reserved)" : ""}: they compete, and performance may drop.`);
  const eta = panels.get("eta")?.ep;
  const etaBusy = eta && eta.enabled && eta.settings.some((s) => s.key === "mode" && s.value === "busy");
  if (etaBusy && on.length)
    warn.push(`ETA is in busy mode, which takes its polling core over completely: ${on.map((e) => e.name).join(", ")} share${on.length === 1 ? "s" : ""} the cores left and may stutter.`);
  node.replaceChildren(...warn.map((t) => el("p", { textContent: t })));
  node.hidden = !warn.length;
}

function showReboot(needed) {
  $("perf-reboot").hidden = !needed;
  $("perf-reboot-btn").hidden = !needed;
}

async function loadPerformance() {
  try {
    const data = await api("/api/performance");
    const first = !perf;
    perf = data;
    if (first) { perfFields(data); termLaunchers(data.monitors); }
    // never overwrite unsaved edits, or a save in flight
    if (first || (!perfSaving && $("perf-form").dataset.saved === JSON.stringify(perfValues()))) setPerfValues(data.settings);
    perfEdited();
    showReboot(data.rebootNeeded);
  } catch (e) {
    if (e.status === 401) return showLogin();
    $("perf-msg").textContent = `Could not read the settings: ${e.message}`;
  }
}

let perfSaving = false;
async function savePerformance() {
  perfSaving = true;
  $("perf-save").disabled = true;
  $("perf-msg").textContent = "Saving…";
  try {
    const data = await api("/api/performance", perfValues());
    perf = data;
    setPerfValues(data.settings);
    perfEdited();
    showReboot(data.rebootNeeded);
    $("perf-msg").textContent = data.errors.length ? `Saved, with problems: ${data.errors.join("; ")}`
      : data.rebootNeeded ? "Saved. Core changes need a restart of the Pi; the rest is applied." : "Saved and applied.";
  } catch (e) {
    $("perf-msg").textContent = e.message;
    $("perf-save").disabled = false;
    if (e.status === 401) showLogin();
  } finally {
    perfSaving = false;
  }
}

async function rebootPi() {
  const btn = $("perf-reboot-btn");
  if (btn.dataset.armed !== "1") {       // a second click confirms, no dialog
    btn.dataset.armed = "1";
    btn.textContent = "Click again to restart now";
    setTimeout(() => { btn.dataset.armed = ""; btn.textContent = "Restart the Pi"; }, 5000);
    return;
  }
  btn.disabled = true;
  try {
    await api("/api/reboot", {});
    $("perf-msg").textContent = "Restarting… this page reconnects when the Pi is back (about a minute).";
    setTimeout(function wait() { fetch("/api/session").then(() => location.reload(), () => setTimeout(wait, 3000)); }, 20000);
  } catch (e) {
    $("perf-msg").textContent = e.message;
    btn.disabled = false;
  }
}

// ---- browser terminals: one tab per program, each like a console of its own.
// The program runs on the Pi for as long as its tab is open; closing the tab ends it.
const terms = new Map();   // id -> { xterm, ws, fit, tab, screen, label }
let activeTerm = null;

function termLaunchers(list) {
  const box = $("term-launch");
  const have = (list || []).filter((m) => m.installed);
  const missing = (list || []).filter((m) => !m.installed).map((m) => m.label);
  box.replaceChildren(...have.map((m) => el("div", { className: "term-app" },
    el("button", { type: "button", className: "secondary", id: `term-open-${m.id}`, textContent: `Open ${m.label}`,
      onclick: () => openTerminal(m.id, m.label) }),
    el("small", { className: "muted", textContent: `${m.lang} · ${m.shows}` }))));
  if (!have.length) box.append(el("p", { className: "muted", textContent: "None of the monitors is installed on this system." }));
  $("term-missing").textContent = missing.length ? `Not on this image (they didn't build for the Pi): ${missing.join(", ")}.` : "";
  $("term-missing").hidden = !missing.length;
}

function loadScript(src) {
  return new Promise((ok, fail) => {
    if (document.querySelector(`script[src="${src}"]`)) return ok();
    document.head.append(el("script", { src, onload: ok, onerror: () => fail(new Error(`couldn't load ${src}`)) }));
  });
}

function showTerminal(id) {
  activeTerm = id;
  for (const [key, t] of terms) {
    const on = key === id;
    t.tab.classList.toggle("selected", on);
    t.tab.setAttribute("aria-selected", String(on));
    t.screen.hidden = !on;
  }
  const t = terms.get(id);
  if (t) { t.resize(); t.xterm.focus(); }
}

async function openTerminal(id, label) {
  if (terms.has(id)) return showTerminal(id);   // already open: just show it
  try {
    if (!document.querySelector('link[href="/vendor/xterm.css"]'))
      document.head.append(el("link", { rel: "stylesheet", href: "/vendor/xterm.css" }));
    await loadScript("/vendor/xterm.js");
    await loadScript("/vendor/addon-fit.js");
  } catch (e) {
    return showError(`Terminal: ${e.message}`);
  }
  $("term-box").hidden = false;
  const state = el("span", { className: "term-state", textContent: "connecting…" });
  const tab = el("div", { className: "term-tab", role: "tab", tabIndex: 0 },
    el("span", { className: "dot" }),
    el("span", { className: "term-name", textContent: label }),
    state,
    el("button", { type: "button", className: "term-x", title: `Close ${label} (ends it on the Pi)`, "aria-label": `Close ${label}`,
      textContent: "×", onclick: (ev) => { ev.stopPropagation(); closeTerminal(id); } }));
  tab.addEventListener("click", () => showTerminal(id));
  tab.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); showTerminal(id); } });
  const screen = el("div", { className: "term-screen" });
  $("term-tabs").append(tab);
  $("term-screens").append(screen);

  const xterm = new window.Terminal({
    cursorBlink: false, fontSize: 13, scrollback: 0,
    fontFamily: '"Cascadia Mono", "DejaVu Sans Mono", Menlo, monospace',
    theme: termColours(),
  });
  const fit = new window.FitAddon.FitAddon();
  xterm.loadAddon(fit);
  xterm.open(screen);
  fit.fit();
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/api/term?app=${encodeURIComponent(id)}&cols=${xterm.cols}&rows=${xterm.rows}`);
  ws.binaryType = "arraybuffer";
  const enc = new TextEncoder();
  const resize = () => {
    if (screen.hidden) return;
    fit.fit();
    if (ws.readyState === 1) ws.send(JSON.stringify({ resize: [xterm.cols, xterm.rows] }));
  };
  terms.set(id, { xterm, ws, fit, tab, screen, label, resize });
  ws.onopen = () => { state.textContent = "running"; tab.classList.add("live"); resize(); };
  ws.onmessage = (ev) => xterm.write(new Uint8Array(ev.data));
  ws.onclose = (ev) => {
    if (terms.get(id)?.ws !== ws) return;
    tab.classList.remove("live");
    state.textContent = ev.reason || "ended";
  };
  xterm.onData((d) => { if (ws.readyState === 1) ws.send(enc.encode(d)); });
  showTerminal(id);
}

function closeTerminal(id) {
  const t = terms.get(id);
  if (!t) return;
  terms.delete(id);
  try { t.ws.close(1000, "closed"); } catch { /* already closed */ }   // the Pi ends the program
  t.xterm.dispose();
  t.tab.remove();
  t.screen.remove();
  if (activeTerm === id) {
    const next = [...terms.keys()].pop();
    if (next) showTerminal(next); else activeTerm = null;
  }
  $("term-box").hidden = terms.size === 0;
}

function closeAllTerminals() { for (const id of [...terms.keys()]) closeTerminal(id); }
window.addEventListener("resize", () => terms.get(activeTerm)?.resize());

const fmtBytes = (n) => n == null ? "—" : n >= 1 << 30 ? `${(n / (1 << 30)).toFixed(1)} GB` : `${Math.round(n / (1 << 20))} MB`;
function fmtUptime(s) {
  if (s == null) return "—";
  const d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24, m = Math.floor(s / 60) % 60;
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

function stat(label, value, cls = "") {
  return el("div", { className: `stat ${cls}` }, el("span", { className: "stat-label", textContent: label }),
    el("span", { className: "stat-value", textContent: value }));
}

async function loadMonitor() {
  let m;
  try { m = await api("/api/monitor"); } catch (e) { if (e.status === 401) showLogin(); return; }
  const used = m.memTotal && m.memAvailable != null ? m.memTotal - m.memAvailable : null;
  const thr = m.throttled;
  const thrText = thr == null ? "—" : thr & 0xF ? "now: " + [thr & 1 && "low voltage", thr & 2 && "clock capped", thr & 4 && "throttled", thr & 8 && "too hot"].filter(Boolean).join(", ")
    : thr & 0xF0000 ? "earlier, not now" : "no";
  $("mon-stats").replaceChildren(
    stat("CPU", m.total == null ? "…" : `${Math.round(m.total)} %`),
    stat("Temperature", m.temp == null ? "—" : `${m.temp} °C`, m.temp >= 80 ? "bad" : m.temp >= 70 ? "warn" : ""),
    stat("Memory", used == null ? "—" : `${fmtBytes(used)} of ${fmtBytes(m.memTotal)}`),
    stat("System in RAM", m.ramRoot ? `${fmtBytes(m.ramRoot.used)} changed` : "—"),
    stat("Load", m.load.join("  ") || "—"),
    stat("Up", fmtUptime(m.uptime)),
    stat("Throttling", thrText, thr & 0xF ? "bad" : ""),
  );
  const iso = perf ? perfCpus(m.isolated) : new Set();
  $("mon-cores").replaceChildren(...m.cores.map((c) => {
    const tag = !c.online ? "parked" : iso.has(c.core) ? "reserved" : "";
    const pct = c.usage == null ? 0 : c.usage;
    return el("div", { className: `corebar ${c.online ? "" : "off"}` },
      el("span", { className: "core-name", textContent: `Core ${c.core}` }),
      el("span", { className: "bar" }, el("span", { className: "fill", style: `width:${Math.min(100, pct)}%` })),
      el("span", { className: "core-num", textContent: !c.online ? "—" : c.usage == null ? "…" : `${Math.round(pct)} %` }),
      el("span", { className: "core-mhz muted", textContent: c.online && c.mhz ? `${c.mhz} MHz` : "" }),
      el("span", { className: "core-tag", textContent: tag }));
  }));
  const names = Object.fromEntries((perf ? perf.endpoints : []).map((e) => [e.id, e.name]));
  $("mon-top").replaceChildren(...(m.top.length ? m.top.map((p) => el("tr", {},
    el("td", { textContent: p.name }), el("td", { className: "muted", textContent: names[p.service] || p.service || "—" }),
    el("td", { textContent: String(p.core) }), el("td", { className: "num", textContent: `${p.cpu.toFixed(1)} %` }),
    el("td", { className: "num", textContent: fmtBytes(p.rss) })))
    : [el("tr", {}, el("td", { colSpan: 5, className: "muted", textContent: "Measuring…" }))]));
}

function perfCpus(spec) {
  const out = new Set();
  for (const part of (spec || "").split(",").filter(Boolean)) {
    const [a, b] = part.split("-").map(Number);
    for (let c = a; c <= (b ?? a); c++) out.add(c);
  }
  return out;
}

// ------------------------------------------------------------------ System: network
const NET_FIELDS = [
  { group: "Name" },
  { key: "hostname", type: "text", label: "Hostname", wide: true,
    help: "The Pi's name on the network: endpoints announce it, and this panel is at http://<name>.local/." },
  { group: "Ethernet" },
  { key: "eth_mode", type: "select", label: "Address", options: [["dhcp", "Automatic (DHCP)"], ["static", "Fixed address"]] },
  { key: "address", type: "text", label: "IP address", placeholder: "192.168.1.50", static: true },
  { key: "prefix", type: "select", label: "Subnet mask", static: true, options: [] },
  { key: "gateway", type: "text", label: "Router", placeholder: "192.168.1.1", static: true },
  { key: "dns", type: "text", label: "DNS servers", placeholder: "the router", static: true,
    help: "Up to 3, separated by spaces, e.g. 1.1.1.1 9.9.9.9" },
  { group: "Wi-Fi" },
  { key: "wifi", type: "bool", label: "Wi-Fi", help: "Off keeps the radio quiet. Ethernet is best for audio." },
  { key: "ssid", type: "text", label: "Network name", wifi: true },
  { key: "password", type: "password", label: "Password", wifi: true },
  { key: "country", type: "select", label: "Country", wifi: true, options: [["", "Choose…"]],
    help: "Sets the channels Wi-Fi may use." },
];
let net = null;   // last /api/network answer

function maskOf(prefix) {
  const m = prefix ? (0xffffffff << (32 - prefix)) >>> 0 : 0;
  return [24, 16, 8, 0].map((s) => (m >>> s) & 255).join(".");
}

function buildNetwork(panel) {
  const form = panel.querySelector("#network-form");
  const fields = panel.querySelector("#net-fields");
  for (const s of NET_FIELDS) {
    if (s.group) { fields.append(el("h3", { className: "group", textContent: s.group })); continue; }
    if (s.key === "prefix") s.options = Array.from({ length: 23 }, (_, i) => 30 - i)
      .map((p) => [String(p), `${maskOf(p)}  (/${p})`]);
    let node;
    if (s.type === "password") {
      const input = el("input", { type: "password", name: s.key, autocomplete: "new-password", maxLength: 64 });
      node = el("label", { className: "field" }, el("span", { className: "field-label", textContent: s.label }), input,
        el("small", { className: "pw-help" }));
    } else {
      node = field(s);
    }
    if (s.wide) node.classList.add("wide");
    if (s.static) node.dataset.static = "1";
    if (s.wifi) node.dataset.wifi = "1";
    fields.append(node);
  }
  fields.append(el("p", { className: "field-warn", id: "net-warn", hidden: true }));
  form.elements.hostname.maxLength = 63;
  form.addEventListener("input", netEdited);
  form.addEventListener("change", netEdited);
  form.addEventListener("submit", (ev) => { ev.preventDefault(); saveNetwork(); });
  $("net-revert").addEventListener("click", () => { setNetValues(net.settings); netEdited(); $("net-msg").textContent = ""; });
}

function netValues() {
  const f = $("network-form").elements;
  const out = {};
  for (const s of NET_FIELDS) {
    if (!s.key) continue;
    out[s.key] = s.type === "bool" ? f[s.key].checked : f[s.key].value.trim();
  }
  out.prefix = Number(out.prefix);
  if (!out.password) delete out.password;
  return out;
}

function setNetValues(v) {
  const f = $("network-form").elements;
  for (const s of NET_FIELDS) {
    if (!s.key || s.key === "password") continue;
    if (s.type === "bool") f[s.key].checked = !!v[s.key];
    else f[s.key].value = String(v[s.key] ?? "");
  }
  f.password.value = "";
  $("network-form").dataset.saved = JSON.stringify(netValues());
}

function netEdited() {
  const form = $("network-form");
  const v = netValues();
  for (const n of form.querySelectorAll("[data-static]")) n.hidden = v.eth_mode !== "static";
  for (const n of form.querySelectorAll("[data-wifi]")) n.hidden = !v.wifi;
  const keySet = net && net.settings.wifi_key && v.ssid === net.settings.ssid;
  form.querySelector(".pw-help").textContent = keySet
    ? "Saved. Leave empty to keep it." : "8 to 63 characters. Empty for an open network.";
  form.elements.password.placeholder = keySet ? "••••••••  (unchanged)" : "";
  // say what saving will do to this page's connection
  const old = net ? net.settings : {};
  const warn = [];
  if (v.hostname && v.hostname !== old.hostname) warn.push(`This panel moves to http://${v.hostname}.local/.`);
  if (v.eth_mode !== old.eth_mode || (v.eth_mode === "static" && v.address !== old.address))
    warn.push(v.eth_mode === "static"
      ? `Ethernet moves to ${v.address || "the new address"}; check it is free on your network first.`
      : "Ethernet will ask the router for an address again; it may change.");
  $("net-warn").textContent = warn.join(" ");
  $("net-warn").hidden = !warn.length;
  const dirty = form.dataset.saved !== JSON.stringify(v);
  $("net-save").disabled = !dirty;
  $("net-revert").disabled = !dirty;
  panels.get("system").tab.classList.toggle("dirty", dirty);
}

function renderNetStatus(st) {
  const cards = st.ports.map((p) => {
    const rows = [
      ["Address", p.ipv4 || (p.link ? "waiting for one…" : "—")],
      p.kind === "wifi" ? ["Signal", p.signal ? `${p.signal} dBm` : (p.state === "up" ? "connected" : "not connected")]
        : ["Link", p.link ? (p.speed ? `${p.speed >= 1000 ? p.speed / 1000 + " Gb/s" : p.speed + " Mb/s"}` : "connected") : "no cable"],
      ["MAC", p.mac || "—"],
    ];
    return el("div", { className: "netcard" + (p.ipv4 ? " up" : "") },
      el("h4", {}, el("span", { className: "dot" }),
        `${p.kind === "wifi" ? "Wi-Fi" : "Ethernet"} (${p.name})`),
      ...rows.flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })]));
  });
  $("net-ports").replaceChildren(...(cards.length ? cards : [el("p", { className: "muted", textContent: "No network ports found." })]));
  const route = [];
  if (st.gateway) route.push(`Router ${st.gateway}${st.gatewayPort ? " via " + st.gatewayPort : ""}`);
  if (st.dns.length) route.push(`DNS ${st.dns.join(", ")}`);
  $("net-route").textContent = route.join(" · ");
}

async function loadNetwork() {
  try {
    const data = await api("/api/network");
    const first = !net;
    net = data;
    if (first) {
      const sel = $("network-form").elements.country;
      for (const [code, name] of data.countries) sel.append(el("option", { value: code, textContent: name }));
    }
    renderNetStatus(data.status);
    // don't overwrite what the user is typing
    if (first || (!netSaving && $("network-form").dataset.saved === JSON.stringify(netValues()))) setNetValues(data.settings);
    netEdited();
  } catch (e) {
    if (e.status === 401) return showLogin();
    $("net-route").textContent = `Could not read the network: ${e.message}`;
  }
}

let netSaving = false;
async function saveNetwork() {
  netSaving = true;
  const v = netValues();
  const old = net.settings;
  $("net-save").disabled = true;
  $("net-msg").textContent = "Saving…";
  try {
    const data = await api("/api/network", v);
    net = data;
    setNetValues(data.settings);
    netEdited();
    const c = data.changed || {};
    const moves = [];
    if (c.hostname && location.hostname.endsWith(".local")) moves.push(`${data.settings.hostname}.local`);
    else if (c.ethernet && v.eth_mode === "static" && location.hostname === old.address) moves.push(v.address);
    if (!(c.hostname || c.ethernet || c.wifi)) {
      $("net-msg").textContent = "Saved. Nothing to change.";
    } else if (moves.length) {
      $("net-msg").textContent = `Saved. Moving to http://${moves[0]}/ in a few seconds…`;
      setTimeout(() => { location.href = `${location.protocol}//${moves[0]}${location.port ? ":" + location.port : ""}/#system`; }, 8000);
    } else {
      $("net-msg").textContent = "Saved. The network restarts in a moment; this page may pause.";
      setTimeout(loadNetwork, 8000);
    }
  } catch (e) {
    $("net-msg").textContent = e.message;
    $("net-save").disabled = false;
    if (e.status === 401) showLogin();
  } finally {
    netSaving = false;
  }
}

// ------------------------------------------------------------------ actions
async function refresh() {
  try {
    const data = await api("/api/endpoints");
    render(data.endpoints);
    // only the tab that's open is re-read
    if (current === "system") loadNetwork();
    else if (current === "performance") loadPerformance();
    else if (panels.get(current)?.built) loadSettings(current);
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
    applySettings(updated);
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
    entry.ep = { ...entry.ep, ...updated };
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

// ---- HTTPS: over plain HTTP, move to HTTPS if this device trusts the Pi's certificate.
// A no-cors request only succeeds when the TLS handshake does, i.e. the CA is trusted.
async function upgradeToHttps(port) {
  if (location.protocol !== "http:" || !port) return false;
  const host = location.hostname.includes(":") ? `[${location.hostname}]` : location.hostname;
  const origin = `https://${host}${port === 443 ? "" : `:${port}`}`;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 2500);
  try {
    await fetch(`${origin}/api/tls-ping`, { mode: "no-cors", cache: "no-store", signal: ctl.signal });
    location.replace(origin + location.pathname + location.search + location.hash);
    return true;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

async function loadTls() {
  try {
    const t = await api("/api/tls");
    // the address in the browser if the certificate covers it, else the Pi's .local name
    const names = t.names || [];
    const host = names.includes(location.hostname) ? location.hostname : (names[0] || location.hostname);
    const url = `https://${host}${t.port && t.port !== 443 ? `:${t.port}` : ""}/`;
    $("tls-url").textContent = url;
    for (const n of document.querySelectorAll(".tls-url2")) n.textContent = url;
    $("tls-fp").textContent = t.ready ? t.fingerprint : "not made yet";
    for (const n of document.querySelectorAll(".tls-ca")) n.textContent = t.ca || "ODE local CA";
    $("tls-download").hidden = !t.ready;
    const state = $("tls-state");
    state.textContent = t.https ? "on: this page is encrypted" : t.port ? "not yet on this device" : "off";
    state.className = `tls-state ${t.https ? "on" : "off"}`;
    return t;
  } catch {
    return null;
  }
}

async function start() {
  try {
    const tls = await fetch("/api/tls", { headers: { "X-Requested-With": "rpi-audio-web" } })
      .then((r) => r.ok ? r.json() : null).catch(() => null);
    if (tls && await upgradeToHttps(tls.port)) return;
    $("login-tls").hidden = !tls || !tls.ready || location.protocol === "https:";
    const s = await api("/api/session");
    applyTheme(s.theme);
    // the Pi's own name, unless it's still the default "ode", which the header already says
    const named = s.hostname && s.hostname.toLowerCase() !== "ode";
    $("host").textContent = named ? s.hostname : "";
    $("host").hidden = !named;
    document.title = named ? `${s.hostname} · ODE` : "ODE";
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

window.addEventListener("pagehide", closeAllTerminals);
window.addEventListener("beforeunload", (ev) => {
  for (const { tab } of panels.values()) if (tab.classList.contains("dirty")) ev.preventDefault();
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("app").hidden) refresh();
});

start();
