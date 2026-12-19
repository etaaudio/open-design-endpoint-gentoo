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
    render(await api("/api/endpoints"));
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
