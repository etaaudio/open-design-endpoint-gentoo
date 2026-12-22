// eta-tui on the ETA page: ETA's own live view of the receiver, in a browser terminal.
(() => {
  const { el } = ODE;
  ODE.on("endpoint-build", (entry, ep) => {
    if (ep.id !== "eta" || !ep.terminal) return;
    const tabs = el("div", { className: "term-tabs", role: "tablist", "aria-label": "Open terminals" });
    const screens = el("div", { className: "term-screens" });
    const box = el("div", { className: "term-box", hidden: true }, tabs, screens);
    const open = el("button", { type: "button", className: "secondary", textContent: "Open eta-tui" });
    open.addEventListener("click", () => ODE.openTerminal("eta-tui", "eta-tui", { box, tabs, screens }));
    const live = el("section", { className: "netnow", "aria-label": "Live view" },
      el("h3", { className: "group" }, "Live view ",
        el("span", { className: "muted live-note", textContent: "in your browser, running on the Pi; closing its tab ends it" })),
      el("div", { className: "term-app" }, open,
        el("small", { className: "muted", textContent: "What the receiver is doing: the stream, clock, buffer and dropouts, and its DACs. Its keys are listed at the bottom." })),
      box);
    entry.panel.dataset.page = "eta";   // (its classes follow the state)
    entry.panel.querySelector(".options").before(live);
  });
})();
