// System → βETA OS: only on a card that has it too (web/features/betaos.py).
(() => {
  const { $, api } = ODE;

  function build(box) {
    const sec = document.createElement("section");
    sec.id = "betaos-section";
    sec.hidden = true;
    sec.className = "netnow updsec";
    sec.setAttribute("aria-label", "βETA OS");
    sec.innerHTML = `
      <h3 class="group">βETA OS</h3>
      <p class="muted">This card has βETA OS too. <span id="betaos-state"></span></p>
      <button type="button" class="secondary" id="betaos-back">Go back to βETA OS</button>
      <p class="muted" id="betaos-msg"></p>`;
    box.append(sec);
    $("betaos-back").addEventListener("click", back);
  }

  async function load() {
    try {
      const { state } = await api("/api/betaos");
      $("betaos-section").hidden = !state;
      $("betaos-state").textContent = state === "stays" ? "The Pi starts ODE from now on."
        : "ODE isn't the usual system yet: after a restart, βETA OS is back.";
    } catch (e) { $("betaos-msg").textContent = e.message; }
  }

  async function back() {
    const btn = $("betaos-back");
    if (btn.dataset.armed !== "1") {       // a second click confirms, no dialog
      btn.dataset.armed = "1";
      btn.textContent = "Click again to restart into βETA OS";
      setTimeout(() => { btn.dataset.armed = ""; btn.textContent = "Go back to βETA OS"; }, 5000);
      return;
    }
    try {
      await api("/api/betaos", {});
      $("betaos-msg").textContent = "Restarting. βETA OS has no page like this one: look for it in ETA Player. ODE stays on the card, with its settings.";
    } catch (e) { $("betaos-msg").textContent = e.message; }
  }

  ODE.on("system-build", build);
  ODE.on("system-open", load);
})();
