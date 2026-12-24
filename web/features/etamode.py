"""ETA's modes (its page): what belongs together, set by one choice. Going back to Standard,
or to the other mode, first puts back what was there.

  smooth   the fewest interrupts; the other players stay as they are
             ETA         at least 300 ms of buffer, as eta-tui's Smooth, which also sends every 4 ms
  pure     the Pi plays ETA and nothing else
             ETA         keeps the DAC (hog mode) and drives it straight over USB (usb_direct);
                         its core fetches the network's packets itself once
                         Hi-Fi has closed the page (net_collect, hifi.py)
             programs    every other one on core 1, which leaves 0 to the USB controller's
                         interrupts (they can't move on a Pi 4)
             players     off until the mode is: they couldn't get the DAC anyway
  both     cores 2 and 3 reserved (the network on 2, ETA alone on 3), full speed; with a buffer
           from 40 ms, the Pi 4's network chip hands over 4 packets at a time (or what came in
           4 ms); and after 5 minutes everything the music doesn't need stops (hifi.py)

What a mode changed is kept in /etc/rpi-audio/pure.json. Named to load before oneplayer.py: its
before_enable refuses another player before that one switches ETA off for it."""
import ctypes
import fcntl
import json
import os
import socket
import struct
import subprocess
import sys
from http import HTTPStatus
from pathlib import Path

import audiosettings
import host
import perfsettings

SETTINGS = Path(os.environ.get("ODE_PURE", "/etc/rpi-audio/pure.json"))
RUN = Path(os.environ.get("ODE_ETA_MODE_RUN", "/run/ode-eta-mode"))
SYSTEM_CORE, RESERVED = 1, "2-3"
ETA = {"smooth": {"buffer": "300", "mode": "", "poll_cpu": "", "irq_cpu": ""},      # "": ETA's own choice
       "pure": {"hog": "on", "usb": "on", "net_collect": "later", "mode": "", "poll_cpu": "", "irq_cpu": ""}}
PERF = {"governor": "", "cores": 4, "isolated": RESERVED, "irq_core": "", "usb_bundle": ""}         # governor "": full speed with ETA's own core


PACKETS, WAIT_US, ROOM = 4, 4000, 40        # packets per network interrupt, the longest wait for them, and the buffer (ms) that takes
NAMES = {"smooth": "Smooth mode", "pure": "Pure mode"}


def read() -> dict:
    try:
        s = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    mode = s.get("mode", "pure" if s.get("on") is True else "")      # v0.3.0-beta.5 wrote {"on": true}
    return {**s, "mode": mode} if mode in NAMES else {"mode": ""}


def _write_state(s: dict) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, SETTINGS)


def _eta(endpoints):
    return next((e for e in endpoints if e["id"] == "eta"), None)


# ------------------------------------------------------------------ the network chip
def coalesce(ifname: str, want=None):
    """(us, packets) the chip waits before it interrupts, after setting them if want is given;
    None: it has no such setting, or not these values (Pi 3 and 5)."""
    get, put, siocethtool = 0x0e, 0x0f, 0x8946
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            buf = ctypes.create_string_buffer(struct.pack("23I", get, *[0] * 22), 92)
            req = struct.pack("16sP", ifname.encode()[:15], ctypes.addressof(buf)).ljust(40, b"\0")
            fcntl.ioctl(sk, siocethtool, req)
            v = list(struct.unpack("23I", buf.raw))
            if want:
                v[0], v[1], v[2], v[10] = put, want[0], want[1], 0      # v[10]: no adapting by itself
                buf.raw = struct.pack("23I", *v)
                fcntl.ioctl(sk, siocethtool, req)
            return v[1], v[2]
    except (OSError, AttributeError):
        return None


def bundled(now) -> bool:      # the chip counts in steps of about 8 us
    return bool(now) and now[1] == PACKETS and abs(now[0] - WAIT_US) < 20


def _wired() -> str:
    net = perfsettings.SYS / "class/net"
    return next((n for n in ("end0", "eth0") if (net / n).exists()), "")


def bundle_network(on: bool) -> None:
    """What the chip did before is kept until the next start of the Pi, and put back."""
    port, before = _wired(), RUN / "network-before"
    if not port:
        return
    if on:
        now = coalesce(port)
        if now and not bundled(now):
            if coalesce(port, (WAIT_US, PACKETS)) and not before.exists():
                RUN.mkdir(parents=True, exist_ok=True)
                before.write_text(f"{now[0]} {now[1]}", encoding="utf-8")
    elif before.exists():
        us, packets = (int(x) for x in before.read_text(encoding="utf-8").split())
        coalesce(port, (us, packets))
        before.unlink()


# ------------------------------------------------------------------ what the page shows
def checks(mode: str, endpoints, status: dict) -> list:
    """[{"ok", "text"}]: what the mode is made of, as it is on this Pi now."""
    s, p = perfsettings.read_settings(), perfsettings
    reserved = perfsettings.cpus(p._read(p.SYS / "devices/system/cpu/isolated"))
    gov = p._read(p.SYS / "devices/system/cpu/cpu0/cpufreq/scaling_governor")
    want = perfsettings.cpus(RESERVED)
    out = []

    def add(ok, text):
        out.append({"ok": bool(ok), "text": text})
    if reserved >= want:
        add(True, "Cores: ETA on 3, the network on 2, " + ("everything else on 1, USB on 0." if mode == "pure" else "everything else on 0 and 1."))
    elif perfsettings.cpus(s["isolated"]) >= want:
        add(False, "Cores 2 and 3 are set aside from the next restart on: restart the Pi.")
    else:
        add(False, "Cores 2 and 3 are no longer reserved (Performance: Reserved cores).")
    if not status:
        add(False, "ETA isn't running.")
    else:
        if status.get("realtime") is not True:
            add(False, "ETA isn't in its busy mode yet" + ("." if reserved >= want else ": it is after the restart."))
        output = (status.get("dac") or {}).get("output")
        if mode == "pure":
            add(output == "usb", "ETA drives the DAC straight over USB." if output == "usb" else
                "ETA plays through Linux's sound system: the direct way needs its busy mode." if status.get("realtime") is not True else
                "ETA plays through Linux's sound system: this DAC can't be driven directly (it needs USB Audio 2 "
                "with its own clock feedback), or it is switched off.")
    add(gov == "performance", "The processor runs at full speed, so nothing has to decide its speed all the time." if gov == "performance" else
        f"The processor isn't at full speed (governor {gov or 'unknown'}): it is once ETA has its own core.")
    bms = status.get("buffer_ms")
    bundling = bundled(coalesce(_wired() or "-"))
    cycle = status["stream"].get("cycle_us") if isinstance(status.get("stream"), dict) else None
    slow = isinstance(cycle, int) and cycle >= 4000
    if status.get("realtime") is True and isinstance(status.get("net_collect"), bool):      # not there: an older receiver
        if status["net_collect"]:
            add(True, "ETA's core fetches the network's packets itself.")
        elif os.path.basename(os.path.realpath(p.SYS / "class/net" / (_wired() or "-") / "device/driver")) != "bcmgenet":
            pass                     # only the Pi 4's port, as in eta-config
        elif audiosettings.read_values(_eta(endpoints)).get("net_collect"):
            from features import hifi
            h = hifi.view()
            if h["enabled"] and not h["held"]:
                add(True, "ETA's core fetches the network's packets itself once Hi-Fi has closed this page.")
            else:
                out.append({"ok": False, "tip": True, "text": "ETA's core fetches the network's packets itself only once Hi-Fi has closed this page: "
                            + ("everything stays on until the next restart." if h["held"] else "Hi-Fi is off.")})
        elif mode == "pure":
            out.append({"ok": False, "tip": True, "text": "ETA's core can fetch the network's packets itself in Hi-Fi: Network packets, below."})
    if bundling and isinstance(bms, (int, float)) and bms < ROOM:
        add(False, f"The network hands over {PACKETS} packets at a time, which needs {ROOM} ms of buffer; it is {bms} ms. Set it here and save.")
    if slow:
        add(True, "Network: the sender sends every 4 ms.")
    elif isinstance(cycle, int) and (mode == "pure" or bundling):       # Pure on a Pi 4 with the quiet kernel: 3,600 interrupts/s at 0.5 ms, 1,610 at 4
        out.append({"ok": False, "tip": True, "text": "Even fewer interrupts: choose Smooth in eta-tui on your computer (key d). It sends every 4 ms; the sound is 0.3 s behind."})
    if "-hz1000" in os.uname().release:
        out.append({"ok": False, "tip": True, "text": "Even fewer interrupts: the standard kernel has a slower clock (System: Kernel)."})
    if mode == "smooth":
        if isinstance(bms, (int, float)):
            add(bms >= 40, f"Buffer: {bms} ms, so the DAC gets big pieces." if bms >= 40 else
                f"The buffer is {bms} ms (set on a sender?): from 40 ms up, the DAC needs far fewer interrupts.")
        f = p.SYS / "module/snd_usb_audio/parameters/bundle_ms"
        if f.exists():
            add(p._read(f) != "0", "USB: 4 ms at a time." if p._read(f) != "0" else "USB interrupts come one by one (Performance: USB DAC interrupts).")
        if bundling:
            add(True, f"Network: {PACKETS} packets at a time.")
        elif not slow:
            add(False, "This Pi's network chip can't bundle packets. Set ETA's send cycle to 4 ms on your computer instead (eta-tui, key c).")
    else:
        if bundling:
            add(True, f"Network: {PACKETS} packets at a time.")
        on = [e["name"] for e in endpoints if e["id"] != "eta" and all(host.installed(x) for x in e["services"])
              and host.service_state(e["services"][0])["enabled"]]
        add(not on, "The other players are off." if not on else f"Still on: {', '.join(on)}.")
    return out


def view(endpoints) -> dict:
    from features import eta
    s = read()
    names = {e["id"]: e["name"] for e in endpoints}
    out = {"mode": s["mode"], "restart": False, "checks": [], "paused": [names.get(i, i) for i in s.get("paused", [])]}
    if s["mode"]:
        out["checks"] = checks(s["mode"], endpoints, eta.status())
        out["restart"] = perfsettings.reboot_needed()
    return out


def _view(req, m, data):
    return req.send(HTTPStatus.OK, view(req.endpoints))


def _set(req, m, data):
    import features
    if not isinstance(data, dict) or data.get("mode") not in ("", *NAMES):
        return req.error(HTTPStatus.BAD_REQUEST, 'send {"mode": ""|"smooth"|"pure"}')
    try:
        ok, _, message = features.server.svcctl("eta-mode", stdin=json.dumps(data))
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "that didn't work")
    return req.send(HTTPStatus.OK, view(req.endpoints))


ROUTES = [("GET", r"^/api/eta-mode$", _view), ("POST", r"^/api/eta-mode$", _set)]


# ------------------------------------------------------------------ svcctl (root)
def before_enable(endpoint, endpoints) -> list:
    if read()["mode"] == "pure" and endpoint["id"] != "eta":
        sys.exit(f"Pure mode is on: only ETA plays. Choose Standard or Smooth on ETA's page to use {endpoint['name']}.")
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
    mode = read()["mode"]
    bundle_network(bool(mode) and buffer_ms(audiosettings.read_values(_eta(endpoints))) >= ROOM)
    if mode == "pure" and perfsettings.cpus(perfsettings._read(perfsettings.SYS / "devices/system/cpu/isolated")) >= perfsettings.cpus(RESERVED):
        confine({SYSTEM_CORE})


def buffer_ms(values: dict) -> float:
    """The panel's, which ETA starts with; else the one in use (eta-tui); else ETA's 50."""
    now = features_eta().get("buffer_ms")
    return float(values.get("buffer") or (now if isinstance(now, (int, float)) else 50))      # 1.5: under 10 ms (ETA 0.5)


def features_eta() -> dict:
    from features import eta
    return eta.status()


def _main():
    import __main__ as svcctl     # it runs this command: its helpers for the boot settings and ETA's start
    return svcctl


def switch(mode: str, endpoints: list, persist) -> list:
    """Returns what went wrong but doesn't stop it (the boot partition, a player that won't start)."""
    m, eta, old, errors = _main(), _eta(endpoints), read(), []
    if mode == old["mode"]:
        return errors
    by_id, svc = {e["id"]: e for e in endpoints}, eta["services"][0]
    values, perf = audiosettings.read_values(eta), perfsettings.read_settings()
    if mode:
        if not all(host.installed(x) for x in eta["services"]):
            sys.exit("ETA isn't installed on this Pi")
        if str(values.get("interface") or "").startswith("wlan"):
            sys.exit(f"{NAMES[mode]} needs Ethernet: ETA is set to Wi-Fi (Network port, below).")
    # first back to what was there, but only where the old mode's own value is still in place
    eta_on, paused = host.service_state(svc)["enabled"], []
    if old["mode"]:
        own = old.get("own") or {**ETA[old["mode"]], **({"buffer": "50"} if old["mode"] == "smooth" else {})}      # up to 0.3.1-beta.3: 50 ms
        values.update({k: v for k, v in old.get("eta", {}).items() if k in own and values.get(k, "") == own[k]})
        perf.update({k: v for k, v in old.get("perf", {}).items() if k in PERF and perf[k] == PERF[k]})
        perf["affinity"] = {**old.get("affinity", {}), **perf["affinity"]}      # with the pins it took away
        eta_on, paused = old.get("eta_on", True), [by_id[i] for i in old.get("paused", []) if i in by_id]
    back, state = [], {"mode": ""}
    if mode == "pure":
        on = [e for e in endpoints if e["id"] != "eta" and all(host.installed(x) for x in e["services"])
              and (host.service_state(e["services"][0])["enabled"] or host.started(e["services"][0]))]
        for e in on:
            for x in e["services"]:
                host.stop(x)
                host.disable(x)
        paused = paused + [e for e in on if e not in paused]
    else:
        back, paused = paused, []
    if mode:
        state = {"mode": mode, "paused": [e["id"] for e in paused], "eta": {k: values.get(k, "") for k in ETA[mode]},
                 "perf": {k: perf[k] for k in PERF}, "affinity": perf["affinity"], "eta_on": eta_on}
        new = dict(ETA[mode])
        if mode == "smooth":      # a bigger buffer stays; one chosen in eta-tui counts, and gives way to a panel's
            now = features_eta().get("buffer_ms")
            if (now if isinstance(now, (int, float)) else int(values.get("buffer") or 50)) >= int(new["buffer"]):
                new["buffer"] = values.get("buffer", "")
        state["own"] = new
        values.update(new)
        perf.update(PERF if perf["governor"] != "performance" else {**PERF, "governor": "performance"})
        reserved = perfsettings.cpus(RESERVED)
        perf["affinity"] = {} if mode == "pure" else {k: v for k, v in perf["affinity"].items() if not perfsettings.cpus(v) & reserved}
    try:
        clean = perfsettings.validate(perf, by_id)
    except perfsettings.PerfError:      # the saved ones don't fit any more: leave the cores as they are
        clean = perfsettings.read_settings()
    _write_state(state)
    audiosettings.write(eta, values)
    perfsettings.write(clean)
    try:
        m.edit_cmdline(clean)
    except OSError as e:
        errors.append(f"boot settings: {e}")
    errors += perfsettings.apply_all(endpoints, m.auto_governor(by_id, values))
    if mode and not host.service_state(svc)["enabled"]:
        host.enable(svc)
    if mode or host.started(svc):       # before the other players: it lets go of the DAC
        m.prepare(svc)
        if (host.restart(svc) if host.started(svc) else host.start(svc)):
            errors.append("ETA didn't start")
    if not mode and not eta_on:
        host.stop(svc)
        host.disable(svc)
    if old["mode"] == "pure":
        confine(set(range(clean["cores"])) - perfsettings.cpus(perfsettings._read(perfsettings.SYS / "devices/system/cpu/isolated")) or {0})
    import features
    for e in back:
        if not all(host.installed(x) for x in e["services"]):
            continue
        for x in e["services"]:
            host.enable(x)
        features.call("players_changed", endpoints, m.prepare)
        for x in reversed(e["services"]):
            m.prepare(x)
            if host.start(x):
                errors.append(f"{e['name']} didn't start")
        m.pin(e)
    features.call("tuned", endpoints)       # this file's, and the Hi-Fi countdown
    persist()
    return errors


def _mode(args, persist):
    data = json.loads(sys.stdin.read(1024) or "{}")
    if not isinstance(data, dict) or data.get("mode") not in ("", *NAMES):
        sys.exit('send {"mode": ""|"smooth"|"pure"}')
    with open(_main().ENDPOINTS, encoding="utf-8") as f:
        endpoints = json.load(f)
    print(json.dumps({"errors": switch(data["mode"], endpoints, persist)}))


COMMANDS = {"eta-mode": (_mode, '{"mode": ""|"smooth"|"pure"} on stdin: ETA\'s mode')}
