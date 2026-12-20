// Add-on players: every player but ETA installs from its tab (features/addons.py,
// docs/ADDONS.md). Install downloads its signed module for this version and board;
// progress comes back in the endpoint's "job".
(() => {
  const { $, el, api, MB, panels, showError, showLogin } = ODE;
  const JOB_TEXT = { starting: "Starting…", checking: "Checking the signature…", downloading: "Downloading",
    installing: "Installing…", removing: "Removing…" };
  const jobRunning = (ep) => !!(ep.job && ep.job.state in JOB_TEXT);
  let jobTimer = null;

  // the install prompt gets a working button, progress, and a Remove section below
  ODE.on("endpoint-build", (entry, ep) => {
    if (!ep.addon) return;
    const { panel, row } = entry;
    const prompt = panel.querySelector(".install-prompt");
    // Install lives in the side menu, where the on/off switch is once it's installed
    const panelBtn = prompt.querySelector(".install-btn");
    panelBtn.hidden = true;
    panelBtn.after(el("p", { className: "install-progress", hidden: true }));
    prompt.querySelector(".install-note").textContent = `Install ${ep.name} with its button in the side menu. `
      + "It's downloaded from ODE's releases for this exact version and board, signed and checksummed "
      + "like ODE's updates, and kept on the card. No restart needed.";
    const side = el("button", { type: "button", className: "side-install", textContent: "Install" });
    side.setAttribute("aria-label", `Install ${ep.name}`);
    side.addEventListener("click", (ev) => { ev.stopPropagation(); job(ep.id, "install"); });
    row.append(side);
    const remove = el("button", { type: "button", className: "secondary remove-btn", textContent: `Remove ${ep.name}` });
    remove.addEventListener("click", () => removeAddon(ep.id, remove));
    const manage = el("section", { className: "addon-manage", hidden: true },
      el("p", { className: "muted", textContent: "An add-on: installed from this panel, kept on the card across restarts and updates." }),
      remove, el("span", { className: "remove-msg muted" }));
    panel.append(manage);
  });

  ODE.on("endpoint-update", (entry, ep) => {
    if (!ep.addon) return;
    const { panel, tab, row } = entry;
    const running = jobRunning(ep);
    const prog = panel.querySelector(".install-progress");
    const side = row.querySelector(".side-install");
    side.hidden = ep.installed && !running;
    side.disabled = running;
    side.textContent = !running ? "Install"
      : ep.job.state === "downloading" && ep.job.total ? `${Math.floor(100 * (ep.job.done || 0) / ep.job.total)} %`
      : "…";
    side.classList.toggle("working", running);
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
    if (running) tab.querySelector(".tab-state").textContent = ep.job.state === "removing" ? "Removing…" : "Installing…";
    panel.querySelector(".addon-manage").hidden = !ep.installed;
    panel.querySelector(".remove-btn").disabled = running;
    const rmsg = panel.querySelector(".remove-msg");
    rmsg.textContent = running && ep.job.state === "removing" ? "Removing…"
      : ep.job && ep.job.state === "failed" && ep.installed ? ep.job.message || "" : "";
    rmsg.classList.toggle("bad", !!ep.job && ep.job.state === "failed");
  });

  async function job(id, what) {
    const entry = panels.get(id);
    try {
      ODE.updateEndpoint(await api(`/api/endpoints/${id}/${what}`, {}));
      showError("");
    } catch (e) {
      if (e.status === 401) return showLogin();
      showError(`${entry.ep.name}: ${e.message}`);
    }
    follow();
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
    job(id, "remove");
  }

  // while an add-on installs, read the endpoints more often than the usual 5 s
  function follow() {
    if (jobTimer) return;
    if ([...panels.values()].some((p) => p.ep && jobRunning(p.ep))) jobTimer = setTimeout(() => { jobTimer = null; ODE.refresh(); }, 1500);
  }

  // the sidebar follows the server's order (ETA, installed, then "Not installed"): an
  // endpoint moves between the groups when it's installed or removed
  function regroup(endpoints) {
    const tabs = $("tabs");
    const anchor = tabs.querySelector(".tab-row.system");
    let header = tabs.querySelector(".tab-group");
    if (!header) header = el("p", { className: "tab-group", textContent: "Not installed" });
    let placed = false;
    for (const ep of endpoints) {
      const entry = panels.get(ep.id);
      if (!entry) continue;
      if (!ep.installed && !placed) { tabs.insertBefore(header, anchor); placed = true; }
      tabs.insertBefore(entry.row, anchor);
    }
    header.hidden = !placed;
    if (!placed) tabs.insertBefore(header, anchor);
  }

  ODE.on("render", (endpoints) => { regroup(endpoints); follow(); });
})();
