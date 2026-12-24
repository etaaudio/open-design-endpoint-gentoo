// The Hi-Fi step of Smooth and Pure, under ETA's mode (web/features/hifi.py).
(() => {
  const { $, el, api } = ODE;
  let end = 0, timer = 0, state = null;

  ODE.on("endpoint-build", (entry, ep) => {
    const modes = ep.id === "eta" && entry.panel.querySelector(".modes");
    if (!modes) return;
    const input = el("input", { type: "checkbox", id: "hifi-on" });
    input.addEventListener("change", () => send({ enabled: input.checked }));
    const hold = el("button", { type: "button", className: "secondary", id: "hifi-hold", textContent: "Keep everything on until the next restart" });
    hold.addEventListener("click", () => send({ hold: !state.held }));
    modes.append(el("div", { id: "hifi", hidden: true },
      el("label", { className: "field check" },
        el("span", { className: "switch" }, input, el("span")),
        el("span", { className: "check-text" }, el("span", { textContent: "Hi-Fi: stop everything else after 5 minutes" }),
          el("small", { textContent: "This page, updates, SSH, clock sync and the log stop; ETA keeps playing, and you can still control it from your "
            + "computer. In Smooth, players that are on keep running. Restarting the Pi brings everything back for 5 minutes." }))),
      el("p", { id: "hifi-left", role: "status" }), hold, el("p", { className: "muted", id: "hifi-last" })));
    load();
  });

  function tick() {
    const s = Math.round((end - Date.now()) / 1000);
    $("hifi-left").textContent = s > 0 ? `Everything else stops in ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}, this page too.`
      : "Hi-Fi is starting: this page stops now, and ETA keeps playing. Restart the Pi (unplug it and plug it in again) to get the page back for 5 minutes.";
    if (s <= 0) { clearInterval(timer); timer = 0; }
  }
  function show(h) {
    state = h;
    $("hifi").hidden = !h.mode;
    $("hifi-on").checked = h.enabled;
    $("hifi-hold").hidden = !h.enabled || (h.left === null && !h.held);
    $("hifi-hold").textContent = h.held ? "Start the 5 minutes again" : "Keep everything on until the next restart";
    clearInterval(timer);
    timer = 0;
    if (h.left !== null) { end = Date.now() + h.left * 1000; tick(); timer = setInterval(tick, 1000); }
    else $("hifi-left").textContent = h.held ? "Everything stays on until the next restart." : "";
    const l = h.last;
    $("hifi-last").textContent = l && l.total ? `Last time it was quiet${l.playing ? ", with music" : ", without music"}: `
      + `${l.total.toLocaleString()} interrupts a second, ${l.processes} programs running${l.collecting ? ", ETA's core fetching the network's packets" : ""}.` : "";
  }
  async function load() { if ($("hifi")) try { show(await api("/api/hifi")); } catch { /* the next visit tries again */ } }
  async function send(what) {
    try { show(await api("/api/hifi", what)); } catch (e) { $("hifi-left").textContent = e.message; if (state) $("hifi-on").checked = state.enabled; }
  }
  ODE.on("eta-mode", load);
})();
