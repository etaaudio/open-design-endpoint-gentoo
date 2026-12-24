// Standard, Smooth or Pure: ETA's mode, at the top of its page (web/features/etamode.py).
(() => {
  const { $, el, api, refresh } = ODE;
  const MODES = [
    ["", "Standard", "ETA and your other players share the Pi, with your own settings."],
    ["smooth", "Smooth", "The fewest interrupts, with your other players still there: ETA has a core of its own, and the network and the DAC "
      + "hand over more at a time. The buffer is at least 300 ms, so play and pause answer 0.3 s later. Not for several rooms playing in sync."],
    ["pure", "Pure", "Only ETA plays, with the least in between: it drives a USB DAC directly, without Linux's sound system, and has the "
      + "Pi to itself. The other players stay off meanwhile. The direct part is experimental and needs ETA's busy mode: without it, and with DACs it can't drive, ETA plays as before."],
  ];
  let busy = false;

  ODE.on("endpoint-build", (entry, ep) => {
    if (ep.id !== "eta") return;
    const restart = el("button", { type: "button", id: "mode-restart", textContent: "Restart the Pi", hidden: true });
    restart.addEventListener("click", reboot);
    const choice = ([value, name, about]) => {
      const input = el("input", { type: "radio", name: "eta-mode", value });
      input.addEventListener("change", save);
      return el("label", { className: "mode" }, input, el("span", {}, el("strong", { textContent: name }), el("small", { textContent: about })));
    };
    entry.panel.querySelector(".options").before(el("section", { className: "netnow modes", "aria-label": "Mode" },
      el("h3", { className: "group", textContent: "Mode" }),
      el("div", { role: "radiogroup", "aria-label": "Mode" }, ...MODES.map(choice)),
      el("ul", { className: "mode-list", id: "mode-list", hidden: true }),
      el("p", { className: "muted", id: "mode-msg", role: "status" }),
      restart));
    load();
  });

  const radios = () => [...document.querySelectorAll('input[name="eta-mode"]')];
  const pick = (mode) => { for (const r of radios()) r.checked = r.value === mode; };
  let shown = "";
  function show(p) {
    shown = p.mode;
    pick(p.mode);
    $("mode-list").hidden = !p.mode;
    $("mode-list").replaceChildren(...p.checks.map((c) => el("li", { className: c.ok ? "ok" : c.tip ? "tip" : "todo", textContent: c.text })));
    $("mode-restart").hidden = !p.restart;
    if (p.paused.length && p.mode === "pure") $("mode-list").lastChild.textContent += ` They come back in Standard or Smooth: ${p.paused.join(", ")}.`;
  }
  async function load() {
    if (busy || !$("mode-list")) return;
    try { const p = await api("/api/eta-mode"); if (!busy) show(p); } catch { /* the next refresh tries again */ }
  }
  async function save(ev) {
    const mode = ev.target.value;
    busy = true;
    for (const r of radios()) r.disabled = true;
    $("mode-msg").textContent = "Switching over: the music stops for a few seconds…";
    try {
      const p = await api("/api/eta-mode", { mode });
      show(p);
      ODE.emit("eta-mode", mode);
      $("mode-msg").textContent = p.restart ? "Saved. The cores change with the next restart of the Pi." : "Done. Press play on the sender if the music doesn't come back.";
    } catch (e) {
      pick(shown);
      $("mode-msg").textContent = e.message;
    }
    for (const r of radios()) r.disabled = false;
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
      $("mode-msg").textContent = "Restarting… this page reconnects when the Pi is back (about a minute).";
      setTimeout(function wait() { fetch("/api/session").then(() => location.reload(), () => setTimeout(wait, 3000)); }, 20000);
    } catch (e) { $("mode-msg").textContent = e.message; b.disabled = false; }
  }
  let last = 0;
  ODE.on("endpoint-update", (entry, ep) => {
    if (ep.id === "eta" && Date.now() - last > 10000) { last = Date.now(); load(); }
  });
})();
