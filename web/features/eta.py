"""ETA's page: eta-tui, its own live view, in a browser terminal (webterm.py), and which timing
mode the receiver is really in, from its status socket (the panel's user is in group eta)."""
import json
import os
import socket

import webterm

APP = "eta-tui"
SOCK = os.environ.get("ODE_ETA_SOCK", "/run/eta-rx/eta-rx.sock")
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
    if st["realtime"]:
        direct = (st.get("dac") or {}).get("output") == "usb"
        return "Busy mode: ETA polls the network on a core of its own" + (", and drives the DAC directly over USB." if direct else ".")
    if st.get("mode") == "sleep":
        return "Sleep mode, as chosen below."
    why = st.get("realtime_reason") or ""
    return "Sleep mode" + (f": {WHY.get(why, why)}." if why else ".")


def endpoint_view(e, item):
    if e["id"] == "eta":
        item["terminal"] = APP in webterm.available()
        item["timing"] = timing(status()) if item.get("state") == "active" else ""
