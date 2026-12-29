"""ODE beside βETA OS on one card (System → βETA OS). βETA OS put it there, as part 3, and starts it once. Once ODE is
up, with a network, it asks the Pi's firmware to start it from now on: autoboot.txt on the card's first part, βETA OS's.
Without that file the Pi starts βETA OS, so a system that never gets here is gone after switching the Pi off and on."""
import os
import subprocess
import sys
import time
from http import HTTPStatus
from pathlib import Path

import updates

LABEL = "BETA-OS"
SYS = Path(os.environ.get("AUDIO_WEB_SYS", "/sys")) / "class"
STATE = updates.RUN / "betaos"          # beside βETA OS: "once" or "stays", for the page, which can't read the card
TEXT = "[all]\nboot_partition={}\n"


def _part(label: str) -> tuple:
    """(disk, number) of the part with that label, or None."""
    p = subprocess.run(["findfs", f"LABEL={label}"], capture_output=True, text=True)
    name = os.path.basename(os.path.realpath(p.stdout.strip())) if p.returncode == 0 else ""
    number = updates._read(SYS / "block" / name / "partition") if name else ""
    return (os.path.basename(os.path.dirname(os.path.realpath(SYS / "block" / name))), int(number)) if number.isdigit() else None


def beside() -> int:
    """The number of our part if βETA OS is the first one of this card, else 0."""
    first, mine = _part(LABEL), _part("BOOT")
    return mine[1] if first and mine and first == (mine[0], 1) and mine[1] > 1 else 0


def _online() -> bool:
    return any(updates._read(p / "operstate") == "up" for p in (SYS / "net").glob("*") if p.name != "lo")


def _set(stays: bool, number: int):
    with updates.Mounted(LABEL, None, updates.RUN / "betaospart") as card:
        if stays:
            if updates._read(card / "autoboot.txt") != TEXT.format(number).strip():
                updates._write_atomic(card / "autoboot.txt", TEXT.format(number))
        else:
            (card / "autoboot.txt").unlink(missing_ok=True)
    STATE.write_text("stays" if stays else "once", encoding="utf-8")


def tuned(endpoints) -> None:
    """At boot (svcctl tune): is this such a card? Then stay, in the background."""
    if STATE.exists():
        return
    updates.RUN.mkdir(parents=True, exist_ok=True)
    number = beside()
    STATE.write_text("once" if number else "", encoding="utf-8")
    if not number:
        return
    (updates.RUN / "part").write_text(str(number), encoding="utf-8")      # updates.reboot_tryboot
    svcctl = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "svcctl")
    subprocess.Popen([sys.executable, "-I", svcctl, "betaos-stay"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _stay(args, persist):
    number = beside()
    end = time.monotonic() + 900                                           # a cable plugged in late
    while number and time.monotonic() < end:
        if _online() and updates._panel_up():
            return _set(True, number)
        time.sleep(3)


def _back(args, persist):
    if not beside():
        sys.exit("βETA OS isn't on this card")
    _set(False, 0)
    subprocess.Popen(["reboot"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


COMMANDS = {
    "betaos-stay": (_stay, "on a card with βETA OS: start ODE from now on, once it is up"),
    "betaos-back": (_back, "on a card with βETA OS: restart into βETA OS, and stay there"),
}


def _view(req, m, data):
    return req.send(HTTPStatus.OK, {"state": updates._read(STATE)})


def _go(req, m, data):
    import features
    try:
        ok, _, message = features.server.svcctl("betaos-back")
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "couldn't go back to βETA OS")
    return req.send(HTTPStatus.OK, {"ok": True})


ROUTES = [("GET", r"^/api/betaos$", _view), ("POST", r"^/api/betaos$", _go)]
