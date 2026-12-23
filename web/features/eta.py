"""ETA's page: eta-tui, its own live view, in a browser terminal (webterm.py), and which timing
mode and output the receiver is really in, from its status socket (the panel's user is in group
eta). And direct USB gives way to ALSA while another player is on (with eta-config)."""
import json
import os
import re
import socket
from pathlib import Path

import audiosettings
import host
import webterm

APP = "eta-tui"
SOCK = os.environ.get("ODE_ETA_SOCK", "/run/eta-rx/eta-rx.sock")
CONF = Path(os.environ.get("ODE_ETA_CONF", "/etc/eta-rx.conf"))      # what eta-config made of the settings
OUTPUT = {"usb": " It drives the DAC directly over USB.", "alsa": " It plays through Linux's sound system (ALSA)."}
# eta-rx's realtime_reason (its first failed check), in words
WHY = {
    "poll_cpu not isolated": "its core isn't reserved. Reserve it under Performance → Reserved cores and restart the Pi",
    "kernel threads": "the kernel's own threads on its core couldn't be put first",
    "not PREEMPT_RT": "this kernel isn't a real-time one",
}


def status() -> dict:
    """eta-rx's status, or {} when it isn't running or doesn't answer at once."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            s.connect(SOCK)
            s.sendall(b"status\n")
            buf = b""
            while not buf.endswith(b"\n") and len(buf) < 65536:
                part = s.recv(65536)
                if not part:
                    break
                buf += part
        st = json.loads(buf)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError, AttributeError):   # AttributeError: no AF_UNIX (tests on Windows)
        return {}


def timing(st: dict) -> str:
    if not isinstance(st.get("realtime"), bool):
        return ""
    out = OUTPUT.get((st.get("dac") or {}).get("output"), "")
    if st["realtime"]:
        return "Busy mode: ETA polls the network on a core of its own." + out
    if st.get("mode") == "sleep":
        return "Sleep mode, as chosen below." + out
    why = st.get("realtime_reason") or ""
    return "Sleep mode" + (f": {WHY.get(why, why)}." if why else ".") + out


def players_changed(endpoints, prepare) -> None:
    """svcctl: ETA starts again if direct USB has to give way to ALSA now, or may come back."""
    eta = next((e for e in endpoints if e["id"] == "eta"), None)
    values = audiosettings.read_values(eta) if eta else {}
    if values.get("usb") != "on" or values.get("hog") != "on" or not host.started(eta["services"][0]):
        return
    try:
        used = re.findall(r"^\s*usb_direct\s*=\s*(\w+)", CONF.read_text(encoding="utf-8"), re.M)[-1:] == ["on"]
    except OSError:
        return
    others = any(host.service_state(e["services"][0])["enabled"] for e in endpoints if e["id"] != "eta")
    if used == others:
        prepare(eta["services"][0])
        host.restart(eta["services"][0])


def endpoint_view(e, item):
    if e["id"] == "eta":
        item["terminal"] = APP in webterm.available()
        item["timing"] = timing(status()) if item.get("state") == "active" else ""
