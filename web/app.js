"use strict";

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
const busy = new Set();
let devices = [];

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
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

// One form field per setting in the endpoint's schema (endpoints.json)
function field(s) {
  let input;
  if (s.type === "bool") {
    input = el("input", { type: "checkbox", name: s.key });
    return el("label", { className: "check" }, input, el("span", { textContent: s.label }),
      s.help ? el("small", { textContent: s.help }) : null);
  }
  if (s.type === "select" || s.type === "device") {
    input = el("select", { name: s.key });
    for (const [value, text] of s.options || []) input.append(el("option", { value, textContent: text }));
  } else {
    input = el("input", {
      name: s.key, type: s.type === "number" ? "number" : "text",
      placeholder: s.placeholder || "", autocomplete: "off",
    });
    if (s.type === "number") Object.assign(input, { min: s.min ?? 0, max: s.max ?? 999999, step: 1 });
    else input.maxLength = 40;
  }
  input.dataset.type = s.type;
  return el("label", {}, s.label, input, s.help ? el("small", { textContent: s.help }) : null);
}

function fillDeviceOptions(select, current) {
  const keep = current ?? select.value;
  select.replaceChildren(el("option", { value: "", textContent: "System default (card 0)" }));
  for (const d of devices) select.append(el("option", { value: d.value, textContent: d.label, title: d.value }));
  if (keep && !devices.some((d) => d.value === keep)) {
    select.append(el("option", { value: keep, textContent: `${keep} (not connected)` }));
  }
  select.value = keep;
}

function setValues(form, settings) {
  for (const s of settings) {
    const input = form.elements[s.key];
    if (s.type === "bool") input.checked = s.value === "1";
    else if (s.type === "device") fillDeviceOptions(input, s.value);
    else input.value = s.value;
  }
  form.dataset.saved = JSON.stringify(formValues(form, settings));
}

function formValues(form, settings) {
  const out = {};
  for (const s of settings) {
    const input = form.elements[s.key];
    out[s.key] = s.type === "bool" ? input.checked : input.value.trim();
  }
  return out;
}

function buildOptions(card, ep) {
  const box = card.querySelector(".opts");
  if (!ep.settings.length && !ep.info) { box.remove(); return; }
  const body = box.querySelector(".opts-body");
  if (ep.info) body.append(el("p", { className: "info", textContent: ep.info }));
  if (!ep.settings.length) { box.querySelector("summary").textContent = "Where to set it up"; return; }
  const form = el("form", { className: "opts-form" });
  for (const s of ep.settings) form.append(field(s));
  const msg = el("span", { className: "muted saved-msg" });
  const save = el("button", { type: "submit", textContent: "Save" });
  form.append(el("div", { className: "row" }, save, msg));
  form.addEventListener("input", () => {
    msg.textContent = form.dataset.saved === JSON.stringify(formValues(form, ep.settings)) ? "" : "Not saved yet";
  });
  form.addEventListener("submit", (ev) => { ev.preventDefault(); saveSettings(ep, card, form, msg, save); });
  body.append(form);
  setValues(form, ep.settings);
}

async function saveSettings(ep, card, form, msg, button) {
  button.disabled = true;
  msg.textContent = "Saving…";
  try {
    const updated = await api(`/api/endpoints/${ep.id}/settings`, formValues(form, ep.settings));
    ep.settings = updated.settings;
    setValues(form, updated.settings);
    msg.textContent = updated.state === "active" ? "Saved and restarted." : "Saved. Used next time it starts.";
    render([updated]);
  } catch (e) {
    msg.textContent = "";
    showError(`${ep.name}: ${e.message}`);
    if (e.status === 401) showLogin();
  } finally {
    button.disabled = false;
  }
}

function render(endpoints) {
  const grid = $("grid");
  const tpl = $("card");
  for (const ep of endpoints) {
    let card = grid.querySelector(`[data-id="${ep.id}"]`);
    if (!card) {
      card = tpl.content.firstElementChild.cloneNode(true);
      card.dataset.id = ep.id;
      card.querySelector(".name").textContent = ep.name;
      card.querySelector(".desc").textContent = ep.desc;
      card.querySelector(".note").textContent = ep.note || "";
      const box = card.querySelector("input");
      box.setAttribute("aria-label", `${ep.name}: on at boot`);
      box.addEventListener("change", () => toggle(ep.id, box));
      grid.appendChild(card);
      buildOptions(card, ep);
    }
    // keep the device lists current (a DAC plugged in later), without touching unsaved edits
    const form = card.querySelector(".opts-form");
    if (form && form.dataset.saved === JSON.stringify(formValues(form, ep.settings))
        && !form.contains(document.activeElement)) {
      setValues(form, ep.settings);
    }
    if (busy.has(ep.id)) continue;
    const box = card.querySelector("input");
    box.checked = ep.enabled;
    box.disabled = !ep.installed;
    card.className = `card state-${ep.state}` + (ep.installed ? "" : " missing");
    let text = STATE_TEXT[ep.state] || ep.state;
    if (ep.state === "active" && !ep.enabled) text += " (off at next boot)";
    if (ep.state === "inactive" && ep.enabled) text = "On at boot, not running";
    card.querySelector(".state").textContent = text;
  }
}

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

async function toggle(id, box) {
  const card = box.closest(".card");
  const want = box.checked;
  busy.add(id);
  box.disabled = true;
  card.classList.add("busy");
  card.querySelector(".state").textContent = want ? "Starting…" : "Stopping…";
  try {
    const ep = await api(`/api/endpoints/${id}`, { enabled: want });
    busy.delete(id);
    render([ep]);
    showError("");
  } catch (e) {
    busy.delete(id);
    box.checked = !want;
    showError(`${card.querySelector(".name").textContent}: ${e.message}`);
    if (e.status === 401) return showLogin();
    refresh();
  } finally {
    box.disabled = false;
    card.classList.remove("busy");
  }
}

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
    document.title = `${s.hostname} · Audio endpoints`;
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

$("settings").addEventListener("submit", async (ev) => {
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
});

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !$("app").hidden) refresh();
});

start();
