// System → Players: one player at a time (web/features/oneplayer.py).
(() => {
  const { $, el, api, refresh, panels } = ODE;
  let one = true;
  let on = null;                     // the players that were on at the last refresh

  ODE.on("system-build", (box) => {
    const input = el("input", { type: "checkbox", id: "players-one", checked: true });
    input.addEventListener("change", save);
    box.append(el("section", { className: "netnow updsec", "aria-label": "Players" },
      el("h3", { className: "group", textContent: "Players" }),
      el("label", { className: "field check" },
        el("span", { className: "switch" }, input, el("span")),
        el("span", { className: "check-text" }, el("span", { textContent: "One player at a time" }),
          el("small", { textContent: "Switching a player on switches off the others that use the same DAC, so none is left silent. "
            + "Off: several can stay on, and the DAC goes to whichever plays first; most let go of it a few seconds after they stop. "
            + "Roon and HQPlayer choose their DAC themselves, so they count as using this one." }))),
      el("p", { className: "muted", id: "players-msg" })));
  });

  async function load() {
    try { one = (await api("/api/players")).one; $("players-one").checked = one; } catch { /* the next visit tries again */ }
  }
  async function save(ev) {
    try {
      one = (await api("/api/players", { one: ev.target.checked })).one;
      $("players-msg").textContent = one ? "Saved. It applies the next time you switch a player on." : "Saved.";
    } catch (e) { $("players-msg").textContent = e.message; }
    ev.target.checked = one;
  }
  ODE.on("system-open", load);

  // a player just came on: show what went off for it, and say so
  const names = () => new Map([...panels].filter(([, p]) => p.ep?.enabled).map(([id, p]) => [id, p.ep.name]));
  ODE.on("render", () => { on = names(); });
  ODE.on("endpoint-switched", async (id) => {
    const before = on;
    await refresh();
    const now = names();
    const off = [...(before || [])].filter(([k]) => k !== id && !now.has(k)).map(([, n]) => n);
    const note = panels.get(id).panel.querySelector(".note");
    if (off.length) {
      note.textContent = `Switched ${off.join(" and ")} off: one player at a time uses the DAC. System → Players changes this.`;
      setTimeout(() => { note.textContent = panels.get(id).ep.note || ""; }, 20000);
    }
  });
})();
