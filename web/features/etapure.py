"""Pure mode (ETA's page): the Pi plays ETA and nothing else. One switch sets what belongs
together, and switching it off puts back what was there:

  ETA           keeps the DAC (hog mode) and drives it straight over USB (usb_direct)
  cores         2 and 3 reserved: the network on 2, ETA alone on 3. Every other program on 1,
                which leaves 0 to the USB controller's interrupts (they can't move on a Pi 4)
  processor     full speed
  players       the others are off until Pure mode is: they couldn't get the DAC anyway

What it changed is kept in /etc/rpi-audio/pure.json. Named to load before oneplayer.py: its
before_enable refuses another player before that one switches ETA off for it."""
import json
import os
import subprocess
import sys
from http import HTTPStatus
from pathlib import Path

import audiosettings
import host
import perfsettings

SETTINGS = Path(os.environ.get("ODE_PURE", "/etc/rpi-audio/pure.json"))
SYSTEM_CORE, RESERVED = 1, "2-3"
ETA = {"hog": "on", "usb": "on", "mode": "", "poll_cpu": "", "irq_cpu": ""}      # "": ETA's own choice
PERF = {"governor": "", "cores": 4, "isolated": RESERVED, "irq_core": ""}         # governor "": full speed with ETA's own core


def read() -> dict:
    try:
        s = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    return s if isinstance(s, dict) and s.get("on") is True else {"on": False}


def _write_state(s: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, SETTINGS)


def _eta(endpoints):
    return next((e for e in endpoints if e["id"] == "eta"), None)


# ------------------------------------------------------------------ what the page shows
def checks(endpoints, status: dict) -> list:
    """[{"ok", "text"}]: what Pure mode is made of, as it is on this Pi now."""
    s, p = perfsettings.read_settings(), perfsettings
    reserved = perfsettings.cpus(p._read(p.SYS / "devices/system/cpu/isolated"))
    gov = p._read(p.SYS / "devices/system/cpu/cpu0/cpufreq/scaling_governor")
    want = perfsettings.cpus(RESERVED)
    out = []
    if reserved >= want:
        out.append({"ok": True, "text": "Cores: ETA on 3, the network on 2, everything else on 1, USB on 0."})
    elif perfsettings.cpus(s["isolated"]) >= want:
        out.append({"ok": False, "text": "Cores 2 and 3 are set aside from the next restart on: restart the Pi."})
    else:
        out.append({"ok": False, "text": "Cores 2 and 3 are no longer reserved (Performance: Reserved cores)."})
    if status:
        if status.get("realtime") is not True:
            out.append({"ok": False, "text": "ETA isn't in its busy mode yet" + ("." if reserved >= want else ": it is after the restart.")})
        output = (status.get("dac") or {}).get("output")
        out.append({"ok": True, "text": "ETA drives the DAC straight over USB."} if output == "usb" else
                   {"ok": False, "text": "ETA plays through Linux's sound system: this DAC can't be driven directly (it needs USB Audio 2 "
                                         "with its own clock feedback), or it is switched off."})
    else:
        out.append({"ok": False, "text": "ETA isn't running."})
    out.append({"ok": gov == "performance", "text": "The processor runs at full speed." if gov == "performance" else
                f"The processor isn't at full speed (governor {gov or 'unknown'}): it is once ETA has its own core."})
    on = [e["name"] for e in endpoints if e["id"] != "eta" and all(host.installed(x) for x in e["services"])
          and host.service_state(e["services"][0])["enabled"]]
    out.append({"ok": not on, "text": "The other players are off." if not on else f"Still on: {', '.join(on)}."})
    return out


def view(endpoints) -> dict:
    from features import eta
    s = read()
    names = {e["id"]: e["name"] for e in endpoints}
    out = {"on": s["on"], "restart": False, "checks": [], "paused": [names.get(i, i) for i in s.get("paused", [])]}
    if s["on"]:
        out["checks"] = checks(endpoints, eta.status())
        out["restart"] = perfsettings.reboot_needed()
    return out


def _view(req, m, data):
    return req.send(HTTPStatus.OK, view(req.endpoints))


def _set(req, m, data):
    import features
    if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
        return req.error(HTTPStatus.BAD_REQUEST, 'send {"on": true|false}')
    try:
        ok, _, message = features.server.svcctl("pure", stdin=json.dumps(data))
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "that didn't work")
    return req.send(HTTPStatus.OK, view(req.endpoints))


ROUTES = [("GET", r"^/api/pure$", _view), ("POST", r"^/api/pure$", _set)]


# ------------------------------------------------------------------ svcctl (root)
def before_enable(endpoint, endpoints) -> list:
    if read()["on"] and endpoint["id"] != "eta":
        sys.exit(f"Pure mode is on: only ETA plays. Switch Pure mode off on ETA's page to use {endpoint['name']}.")
    return []


def confine(cores: set) -> int:
    """Every program but ETA onto these cores; what they start later stays there too. Kernel
    threads stay where they are, and ETA pins its polling thread itself."""
    eta, done = host.service_pids("eta-rx"), 0
    for d in perfsettings.PROC.glob("[0-9]*"):
        if int(d.name) in eta or not perfsettings._read(d / "cmdline"):     # no command line: a kernel thread
            continue
        for task in (d / "task").glob("*"):
            try:
                os.sched_setaffinity(int(task.name), cores)
                done += 1
            except (OSError, ValueError, AttributeError):
                pass
    return done


def tuned(endpoints) -> None:
    """At boot and after each change of the performance settings (svcctl)."""
    if read()["on"] and perfsettings.cpus(perfsettings._read(perfsettings.SYS / "devices/system/cpu/isolated")) >= perfsettings.cpus(RESERVED):
        confine({SYSTEM_CORE})


def _main():
    import __main__ as svcctl     # it runs this command: its helpers for the boot settings and ETA's start
    return svcctl


def switch(on: bool, endpoints: list, persist) -> list:
    """Returns what went wrong but doesn't stop it (the boot partition, a player that won't start)."""
    m, eta, old, errors = _main(), _eta(endpoints), read(), []
    if on == old["on"]:
        return errors
    values, perf = audiosettings.read_values(eta), perfsettings.read_settings()
    if on:
        if not all(host.installed(x) for x in eta["services"]):
            sys.exit("ETA isn't installed on this Pi")
        if str(values.get("interface") or "").startswith("wlan"):
            sys.exit("Pure mode needs Ethernet: ETA is set to Wi-Fi (Network port, below).")
        paused = [e for e in endpoints if e["id"] != "eta" and all(host.installed(x) for x in e["services"])
                  and (host.service_state(e["services"][0])["enabled"] or host.started(e["services"][0]))]
        state = {"on": True, "paused": [e["id"] for e in paused], "eta": {k: values.get(k, "") for k in ETA},
                 "perf": {k: perf[k] for k in PERF}, "affinity": perf["affinity"],
                 "eta_on": host.service_state(eta["services"][0])["enabled"]}
        new_eta, new_perf, affinity = dict(ETA), dict(PERF), {}
        if perf["governor"] == "performance":
            new_perf["governor"] = "performance"
        for e in paused:
            for x in e["services"]:
                host.stop(x)
                host.disable(x)
    else:
        # back to what was there, but only where Pure mode's own value is still in place
        new_eta = {k: v for k, v in old.get("eta", {}).items() if k in ETA and values.get(k, "") == ETA[k]}
        new_perf = {k: v for k, v in old.get("perf", {}).items() if k in PERF and perf[k] == PERF[k]}
        affinity = old.get("affinity", {}) if not perf["affinity"] else perf["affinity"]
        state = {"on": False}
    values.update(new_eta)
    try:
        clean = perfsettings.validate({**new_perf, "affinity": affinity}, [e["id"] for e in endpoints])
    except perfsettings.PerfError:      # the saved ones don't fit any more: leave the cores as they are
        clean = perf
    _write_state(state)
    audiosettings.write(eta, values)
    perfsettings.write(clean)
    try:
        m.edit_cmdline(clean)
    except OSError as e:
        errors.append(f"boot settings: {e}")
    by_id = {e["id"]: e for e in endpoints}
    errors += perfsettings.apply_all(endpoints, m.auto_governor(by_id, values))
    svc = eta["services"][0]
    if on:
        if not state["eta_on"]:
            host.enable(svc)
        m.prepare(svc)
        if (host.restart(svc) if host.started(svc) else host.start(svc)):
            errors.append("ETA didn't start")
        tuned(endpoints)
    else:
        confine(set(range(clean["cores"])) - perfsettings.cpus(perfsettings._read(perfsettings.SYS / "devices/system/cpu/isolated")) or {0})
        if host.started(svc) or old.get("eta_on"):       # ETA first: it lets go of the DAC
            m.prepare(svc)
            host.restart(svc) if host.started(svc) else host.start(svc)
        if old.get("eta_on") is False:
            host.stop(svc)
            host.disable(svc)
        for e in (by_id[i] for i in old.get("paused", []) if i in by_id):
            if not all(host.installed(x) for x in e["services"]):
                continue
            for x in e["services"]:
                host.enable(x)
            for x in reversed(e["services"]):
                m.prepare(x)
                if host.start(x):
                    errors.append(f"{e['name']} didn't start")
            m.pin(e)
    persist()
    return errors


def _pure(args, persist):
    data = json.loads(sys.stdin.read(1024) or "{}")
    if not isinstance(data, dict) or not isinstance(data.get("on"), bool):
        sys.exit('send {"on": true|false}')
    with open(_main().ENDPOINTS, encoding="utf-8") as f:
        endpoints = json.load(f)
    print(json.dumps({"errors": switch(data["on"], endpoints, persist)}))


COMMANDS = {"pure": (_pure, '{"on": true|false} on stdin: Pure mode, only ETA plays')}
