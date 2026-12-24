"""Hi-Fi: in Smooth and Pure mode (etamode.py), 5 minutes after the start everything the music
doesn't need stops: this panel, updates, SSH, clock sync and the log. A restart of the Pi brings
it all back for another 5 minutes, so nobody is locked out.

Nothing is taken out of the runlevel: the services are only stopped. What stays: ETA, the network
(dhcpcd), being found and controlled from a sender (avahi, dbus), saving the settings at shutdown,
and in Smooth the players that are on. With the page gone, ETA's core may fetch the network's
packets itself (net_collect = later). It waits for an update or an add-on being installed. A
minute after stopping, it counts the interrupts for a minute and saves the result: the panel
shows it after the next restart, as nobody can look while it is quiet."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from http import HTTPStatus
from pathlib import Path

import addons
import host
import perfsettings
import updates
from features import etamode

SETTINGS = Path(os.environ.get("ODE_HIFI", "/etc/rpi-audio/hifi.json"))
LAST = Path(os.environ.get("ODE_HIFI_LAST", "/etc/rpi-audio/hifi-last.json"))
RUN = Path(os.environ.get("ODE_HIFI_RUN", "/run/ode-hifi"))
WAIT = 300                       # seconds from the start of the Pi, or from choosing the mode
# in this order; the panel last but one, so its page can still say what happens
STOP = ("chronyd", "sshd", "rpi-audio-web", "sysklogd")


def _json(path: Path) -> dict:
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, v: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(v) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def enabled() -> bool:
    return _json(SETTINGS).get("enabled", True) is not False


def uptime() -> float:
    try:
        return float(perfsettings._read(perfsettings.PROC / "uptime").split()[0])
    except (IndexError, ValueError):
        return 0.0


def _alive(pid) -> bool:
    return isinstance(pid, int) and pid > 1 and "hifi-run" in perfsettings._read(perfsettings.PROC / str(pid) / "cmdline")


# ------------------------------------------------------------------ the page
def view() -> dict:
    t = _json(RUN / "timer.json")
    mode = etamode.read()["mode"]
    left = None
    if mode and enabled() and not t.get("held") and _alive(t.get("pid")):
        left = max(0, round(t["at"] - uptime()))
    return {"enabled": enabled(), "mode": mode, "held": bool(t.get("held")), "left": left, "last": _json(LAST) or None}


def _view(req, m, data):
    return req.send(HTTPStatus.OK, view())


def _set(req, m, data):
    import features
    if not isinstance(data, dict) or set(data) not in ({"enabled"}, {"hold"}) or not all(isinstance(v, bool) for v in data.values()):
        return req.error(HTTPStatus.BAD_REQUEST, 'send {"enabled": true|false} or {"hold": true|false}')
    try:
        ok, _, message = features.server.svcctl("hifi", stdin=json.dumps(data))
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "that didn't work")
    return req.send(HTTPStatus.OK, view())


ROUTES = [("GET", r"^/api/hifi$", _view), ("POST", r"^/api/hifi$", _set)]


# ------------------------------------------------------------------ svcctl (root)
def cancel() -> None:
    pid = _json(RUN / "timer.json").get("pid")
    if _alive(pid) and pid != os.getpid():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    (RUN / "timer.json").unlink(missing_ok=True)


def tuned(endpoints) -> None:
    """At boot, and after a change of the mode or the performance settings: start the countdown
    if it should run and doesn't, stop it if it shouldn't."""
    t = _json(RUN / "timer.json")
    if not etamode.read()["mode"] or not enabled():
        cancel()
        return
    if t.get("held") or t.get("stopped") or (_alive(t.get("pid")) and t.get("mode") == etamode.read()["mode"]):
        return
    cancel()                     # another mode: 5 minutes from now
    svcctl = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "svcctl")
    p = subprocess.Popen([sys.executable, "-I", svcctl, "hifi-run"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    _save(RUN / "timer.json", {"pid": p.pid, "at": uptime() + WAIT, "mode": etamode.read()["mode"]})


def busy() -> bool:
    """An update or an add-on is on its way: not now. (An update isn't kept until the panel has
    answered after its first start: update-finish.)"""
    s = updates.status()
    if s.get("pending") or (s.get("progress") or {}).get("state") not in (None, "failed", "done", "idle"):
        return True
    return any((addons.get_status(i) or {}).get("state") in addons.RUNNING for i in addons.known_ids())


def interrupts() -> list:
    """Interrupts so far, per core."""
    lines = perfsettings._read(perfsettings.PROC / "interrupts").splitlines()
    n = len(lines[0].split()) if lines else 0
    total = [0] * n
    for line in lines[1:]:
        f = line.split()[1:n + 1]
        if len(f) == n and all(x.isdigit() for x in f):
            total = [a + int(b) for a, b in zip(total, f)]
    return total


def measure(seconds: int = 60) -> dict:
    a, t0 = interrupts(), time.monotonic()
    time.sleep(seconds)
    dt = time.monotonic() - t0
    cores = [round((y - x) / dt, 1) for x, y in zip(a, interrupts())]
    from features import eta
    st = eta.status()
    s = st.get("stream") if isinstance(st.get("stream"), dict) else {}
    return {"cores": cores, "total": round(sum(cores)), "playing": st.get("state") == "STREAMING", "collecting": st.get("net_collect") is True, "mode": etamode.read()["mode"],
            "kernel": os.uname().release if hasattr(os, "uname") else "", "gaps": s.get("gaps"),
            "processes": sum(1 for d in perfsettings.PROC.glob("[0-9]*") if perfsettings._read(d / "cmdline"))}


def quiet() -> list:
    """Stop what isn't needed; what was stopped."""
    done = []
    for svc in STOP:
        if host.installed(svc) and host.started(svc) and host._run("rc-service", "--nodeps", svc, "stop") == 0:
            done.append(svc)
    return done


def collect() -> None:
    """net_collect = later: eta-rx starts once these two files are its own, the second being the sign.
    Only with the panel gone: its traffic would pass through ETA's core. eta-tune takes them back."""
    from features import eta
    conf = dict(re.findall(r"^\s*(interface|net_collect)\s*=\s*([\w.-]+)", perfsettings._read(eta.CONF), re.M))
    if conf.get("net_collect") != "later" or not conf.get("interface") or host.started("rpi-audio-web"):
        return
    try:
        for f in ("napi_defer_hard_irqs", "gro_flush_timeout"):
            shutil.chown(perfsettings.SYS / "class/net" / conf["interface"] / f, "eta")
    except (OSError, LookupError):
        pass                     # it stays as it was: Linux fetches them


def _run(args, persist):
    """The countdown, in the background. SIGTERM ends it (cancel)."""
    time.sleep(1)                # tuned() writes timer.json first
    while True:
        t = _json(RUN / "timer.json")
        if t.get("pid") != os.getpid() or t.get("held"):
            return
        left = t["at"] - uptime()
        if left <= 0 and not busy():
            break
        time.sleep(min(max(left, 1), 30) if left > 0 else 15)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)    # stopping the panel must not end this half way
    _save(RUN / "timer.json", {**t, "stopped": quiet()})
    collect()
    time.sleep(60)
    _save(LAST, measure())
    persist()


def _hifi(args, persist):
    data = json.loads(sys.stdin.read(1024) or "{}")
    if isinstance(data, dict) and isinstance(data.get("hold"), bool):
        cancel()
        if data["hold"]:                                   # until the next restart
            _save(RUN / "timer.json", {"held": True})
    elif isinstance(data, dict) and isinstance(data.get("enabled"), bool):
        _save(SETTINGS, {"enabled": data["enabled"]})
        cancel()
        persist()
    else:
        sys.exit('send {"enabled": true|false} or {"hold": true|false}')
    tuned([])


COMMANDS = {"hifi": (_hifi, '{"enabled": true|false} or {"hold": true|false} on stdin: the Hi-Fi step of Smooth and Pure'),
            "hifi-run": (_run, " the background part of it")}
