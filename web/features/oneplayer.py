"""One player at a time (System → Players), on by default: switching a player on switches off
the others that use the same DAC, as only one can hold it. Off: they share it as they can."""
import json
import os
import subprocess
import sys
from http import HTTPStatus
from pathlib import Path

import audiosettings
import host

SETTINGS = Path(os.environ.get("ODE_PLAYERS", "/etc/rpi-audio/players.json"))


def read() -> dict:
    try:
        s = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    return {"one": s.get("one", True) is not False} if isinstance(s, dict) else {"one": True}


def dac(e) -> str:
    """The card a player is set to; '' when it is chosen elsewhere (Roon, HQPlayer)."""
    if not any(s["key"] == "device" for s in e.get("settings", [])):
        return ""
    value = audiosettings.read_values(e)["device"]
    if not value:                           # the default: card 0 (docs/GUIDE.md)
        cards = audiosettings.output_devices()
        value = cards[0]["value"] if cards else ""
    return value.partition("CARD=")[2].partition(",")[0] or value


def rivals(endpoint, endpoints) -> list:
    """The other players that are on and use, or may use, this one's DAC."""
    mine, out = dac(endpoint), []
    for e in endpoints:
        if e["id"] == endpoint["id"] or not all(host.installed(s) for s in e["services"]):
            continue
        state = host.service_state(e["services"][0])
        if (state["enabled"] or state["state"] not in ("inactive", "failed")) and (not mine or dac(e) in ("", mine)):
            out.append(e)
    return out


def switch_off(e) -> None:
    for svc in e["services"]:
        host.stop(svc)
        host.disable(svc)


def before_enable(endpoint, endpoints) -> list:
    """svcctl, before it starts a player: the players switched off for it."""
    off = rivals(endpoint, endpoints) if read()["one"] else []
    for e in off:
        switch_off(e)
    return off


def _view(req, m, data):
    return req.send(HTTPStatus.OK, read())


def _set(req, m, data):
    import features
    if not isinstance(data, dict) or not isinstance(data.get("one"), bool):
        return req.error(HTTPStatus.BAD_REQUEST, 'send {"one": true|false}')
    try:
        ok, _, message = features.server.svcctl("players", stdin=json.dumps(data))
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "saving failed")
    return req.send(HTTPStatus.OK, read())


def _write(args, persist):
    data = json.loads(sys.stdin.read(1024) or "{}")
    if not isinstance(data, dict) or not isinstance(data.get("one"), bool):
        sys.exit('send {"one": true|false}')
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps({"one": data["one"]}) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, SETTINGS)
    persist()


ROUTES = [("GET", r"^/api/players$", _view), ("POST", r"^/api/players$", _set)]
COMMANDS = {"players": (_write, '{"one": true|false} on stdin: one player at a time')}
