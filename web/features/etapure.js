// Pure mode, at the top of ETA's page (web/features/etapure.py).
(() => {
  const { $, el, api, refresh } = ODE;
  let busy = false;

  ODE.on("endpoint-build", (entry, ep) => {
    if (ep.id !== "eta") return;
    const input = el("input", { type: "checkbox", id: "pure-on" });
    input.addEventListener("change", save);
    const restart = el("button", { type: "button", id: "pure-restart", textContent: "Restart the Pi", hidden: true });
    restart.addEventListener("click", reboot);
    entry.panel.querySelector(".options").before(el("section", { className: "netnow pure", "aria-label": "Pure mode" },
      el("h3", { className: "group", textContent: "Pure mode" }),
      el("label", { className: "field check" },
        el("span", { className: "switch" }, input, el("span")),
        el("span", { className: "check-text" }, el("span", { textContent: "Only ETA plays" }),
          el("small", { textContent: "Gives ETA the whole Pi: it drives a USB DAC directly, without Linux's sound system, on a core of its own at full "
            + "speed. The other players stay off until you switch this off, and your earlier settings come back then. "
            + "The direct part is experimental: DACs it can't drive play as before. The sound is bit-perfect either way." }))),
      el("ul", { className: "pure-list", id: "pure-list", hidden: true }),
      el("p", { className: "muted", id: "pure-msg", role: "status" }),
      restart));
    load();
  });

  function show(p) {
    $("pure-on").checked = p.on;
    $("pure-list").hidden = !p.on;
    $("pure-list").replaceChildren(...p.checks.map((c) => el("li", { className: c.ok ? "ok" : "todo", textContent: c.text })));
    $("pure-restart").hidden = !p.restart;
    if (p.paused.length && p.on) $("pure-list").lastChild.textContent += ` They come back with Pure mode off: ${p.paused.join(", ")}.`;
  }
  async function load() {
    if (busy || !$("pure-on")) return;
    try { const p = await api("/api/pure"); if (!busy) show(p); } catch { /* the next refresh tries again */ }
  }
  async function save(ev) {
    const on = ev.target.checked;
    busy = true;
    ev.target.disabled = true;
    $("pure-msg").textContent = on ? "Switching over: the music stops for a few seconds…" : "Putting everything back…";
    try {
      const p = await api("/api/pure", { on });
      show(p);
      $("pure-msg").textContent = p.restart ? "Saved. The cores change with the next restart of the Pi." : on ? "Pure mode is on. Press play on the sender." : "Pure mode is off.";
    } catch (e) {
      ev.target.checked = !on;
      $("pure-msg").textContent = e.message;
    }
    ev.target.disabled = false;
    busy = false;
    await refresh();
    setTimeout(load, 4000);       // ETA needs a moment to take the DAC
  }
  async function reboot(ev) {
    const b = ev.target;
    if (b.dataset.armed !== "1") {       // a second click confirms, as on the Performance page
      b.dataset.armed = "1";
      b.textContent = "Click again to restart now";
      setTimeout(() => { b.dataset.armed = ""; b.textContent = "Restart the Pi"; }, 5000);
      return;
    }
    b.disabled = true;
    try {
      await api("/api/reboot", {});
      $("pure-msg").textContent = "Restarting… this page reconnects when the Pi is back (about a minute).";
      setTimeout(function wait() { fetch("/api/session").then(() => location.reload(), () => setTimeout(wait, 3000)); }, 20000);
    } catch (e) { $("pure-msg").textContent = e.message; b.disabled = false; }
  }
  let last = 0;
  ODE.on("endpoint-update", (entry, ep) => {
    if (ep.id === "eta" && Date.now() - last > 10000) { last = Date.now(); load(); }
  });
})();
