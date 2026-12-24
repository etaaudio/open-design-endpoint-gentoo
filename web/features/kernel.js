// System → Kernel (Pi 4 and 5): web/features/kernel.py; installs like an update.
(() => {
  const { $, api, MB, UPD_STATE } = ODE;
  const KERNELS = {
    standard: "ODE's standard kernel: real-time (PREEMPT_RT), with a slow 100 Hz clock on the Pi 4, so the cores that look after everything else are interrupted less. Cores you reserve for audio on the Performance tab get no timer interrupts at all.",
    bore: "The standard kernel plus the BORE scheduler, which favours short bursts of work, such as a player's audio thread, over long-running jobs.",
    hz1000: "The standard kernel with a 1000 Hz clock, as it was up to ODE 0.3.1-beta.3: go back to it if the slower one gives you trouble.",
    quiet: "The standard kernel with a slower clock, 100 Hz.",
    clto: "Experimental: the standard kernel built with Clang and link-time optimisation, which optimises the whole kernel as one piece.",
  };

  function build(box) {
    const sec = document.createElement("section");
    sec.id = "kern-section";
    sec.hidden = true;                 // shown once this release offers another kernel
    sec.className = "netnow updsec";
    sec.setAttribute("aria-label", "Kernel");
    sec.innerHTML = `
      <h3 class="group">Kernel <span class="tls-state" id="kern-state"></span></h3>
      <p class="muted">This Pi runs <code id="kern-running">…</code>. ODE's standard kernel is real-time
        (PREEMPT_RT). Each ODE version also comes with a few others to try, signed and checked
        like an update.</p>
      <p class="status upd-result" id="kern-result" hidden></p>
      <div class="upd-avail" id="kern-pick" hidden>
        <label class="field"><span>Kernel</span> <select id="kern-choice"></select></label>
        <p class="muted" id="kern-about"></p>
        <button type="button" id="kern-install">Install and restart</button>
        <small class="muted">The new kernel only runs after a restart, which this does for you: audio stops
          for about a minute. If the Pi doesn't come back, unplug it and plug it in again: it starts with the
          kernel it has now.</small>
      </div>
      <p class="muted" id="kern-msg"></p>`;
    box.append(sec);
    $("kern-install").addEventListener("click", install);
    $("kern-choice").addEventListener("change", (ev) => { $("kern-about").textContent = KERNELS[ev.target.value] || ""; });
  }

  function render(k) {
    $("kern-running").textContent = k.running;
    const res = k.result && k.result.kind === "kernel" ? k.result : null;
    const r = $("kern-result");
    r.hidden = !res;
    if (res) {
      r.className = `status upd-result ${res.ok ? "" : "bad"}`;
      r.textContent = res.ok ? `Now running the ${res.kernel} kernel.` : res.message || "The last kernel change didn't finish.";
    }
    const prog = k.progress;
    const running = prog && prog.state in UPD_STATE && Date.now() / 1000 - prog.time < 600;
    const names = Object.keys(k.available || {});
    // Only when this release offers a kernel besides the standard one (or this Pi already
    // runs another, so it can go back): the first releases ship the standard kernel only
    $("kern-section").hidden = !(names.some((n) => n !== "standard")
      || (k.choice && k.choice !== "standard") || res || running);
    $("kern-pick").hidden = !names.length || running;
    $("kern-msg").textContent = !k.supported ? "Other kernels need a Raspberry Pi 4 or 5."
      : prog && prog.state === "failed" ? `Kernel change failed: ${prog.message}`
      : k.error || "";
    if (!running) $("kern-state").textContent = "";
    const sel = $("kern-choice");
    sel.replaceChildren(...names.map((n) => {
      const o = document.createElement("option");
      o.value = n;
      o.textContent = `${n}${n === k.choice ? " (running)" : ""} · ${MB(k.available[n])}`;
      o.selected = n === k.choice;
      return o;
    }));
    $("kern-about").textContent = KERNELS[sel.value] || "";
    if (running) ODE.loadUpdates();                 // follows the progress, and the restart
  }

  async function load() {
    try { render(await api("/api/kernel")); } catch (e) { $("kern-msg").textContent = e.message; }
  }

  async function install() {
    const btn = $("kern-install"), name = $("kern-choice").value;
    if (btn.dataset.armed !== "1") {       // a second click confirms, no dialog
      btn.dataset.armed = "1";
      btn.textContent = `Click again to install ${name} and restart`;
      setTimeout(() => { btn.dataset.armed = ""; btn.textContent = "Install and restart"; }, 5000);
      return;
    }
    btn.dataset.armed = ""; btn.textContent = "Install and restart";
    $("kern-msg").textContent = "Starting…";
    try { render(await api("/api/kernel", { kernel: name })); ODE.loadUpdates(); }
    catch (e) { $("kern-msg").textContent = e.message; }
  }

  ODE.on("system-build", build);
  ODE.on("system-open", load);
  // a kernel change's progress shows here too (it runs through the updater)
  ODE.on("updates", (u, running) => {
    if (!running || !$("kern-state")) return;
    let text = UPD_STATE[u.progress.state];
    if (u.progress.state === "downloading" && u.progress.total) text += ` ${Math.floor(100 * u.progress.done / u.progress.total)} %`;
    $("kern-state").textContent = text; $("kern-state").className = "tls-state on";
  });
})();
