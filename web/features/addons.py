"""Add-on players: every player but ETA installs from its panel tab as a signed module
(web/addons.py does the work; docs/ADDONS.md)."""
import json
import os
import subprocess
import sys
from http import HTTPStatus

import addons


def _srv():
    import features
    return features.server


# ------------------------------------------------------------------ the page's view
def installed(e) -> bool:
    """An add-on removed since this boot is gone, though its files leave at the restart."""
    return e["id"] not in addons.removed_ids()


def endpoint_view(e, item):
    if e["id"] not in addons.BUILTIN:
        item["addon"] = True
        item["job"] = addons.get_status(e["id"])


# ------------------------------------------------------------------ install / remove
def _job(req, m, data):
    """Install or remove an add-on: svcctl starts it in the background; the page follows
    its progress in the endpoint's "job"."""
    srv = _srv()
    eid, job = m.group(1), m.group(2)
    endpoint = next((e for e in req.endpoints if e["id"] == eid), None)
    if endpoint is None:
        return req.error(HTTPStatus.NOT_FOUND, "no such endpoint")
    if eid in addons.BUILTIN:
        return req.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is part of ODE")
    current = addons.get_status(eid)
    if current and current.get("state") in addons.RUNNING:
        return req.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is busy: {current['state']}")
    if job == "install" and srv.is_installed(endpoint):
        return req.error(HTTPStatus.CONFLICT, f"{endpoint['name']} is already installed")
    if job == "remove" and not srv.is_installed(endpoint):
        return req.error(HTTPStatus.CONFLICT, f"{endpoint['name']} isn't installed on this Pi")
    try:
        ok, _, message = srv.svcctl(f"addon-{job}", eid)
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or f"couldn't start: {job}")
    return req.send(HTTPStatus.OK, srv.endpoint_view([endpoint])[0])


ROUTES = [("POST", r"^/api/endpoints/([a-z0-9-]+)/(install|remove)$", _job)]


# ------------------------------------------------------------------ svcctl (root)
def _start(job):
    def start(args, persist):
        if len(args) != 1 or args[0] not in addons.known_ids():
            sys.exit("not an add-on")
        addons.set_status(args[0], "starting", job=job)
        svcctl = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "svcctl")
        subprocess.Popen([sys.executable, "-I", svcctl, "addon-run", job, args[0]],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    return start


def _run(args, persist):
    if len(args) != 2 or args[0] not in ("install", "remove") or args[1] not in addons.known_ids():
        sys.exit("not an add-on")
    (addons.install if args[0] == "install" else addons.remove)(args[1], persist=persist)
    if args[0] == "remove":
        import __main__ as svcctl     # it runs this command
        import features
        with open(svcctl.ENDPOINTS, encoding="utf-8") as f:
            features.call("players_changed", json.load(f), svcctl.prepare)


def _refresh(args, persist):
    addons.refresh(persist=persist)


COMMANDS = {
    "addon-install": (_start("install"), "<id>  download, verify and install an add-on player "
                                         "(in the background; progress in /run/ode-addons)"),
    "addon-remove": (_start("remove"), "<id>  remove an add-on player (in the background)"),
    "addon-run": (_run, "install|remove <id>  the background part of the two above"),
    "addon-refresh": (_refresh, "at boot: fetch add-ons for this version after an update"),
}


def before_restart(version):
    """updates.py, before restarting into a new version: its add-ons, so its first boot
    has them (best effort: the new system fetches what's missing by itself)."""
    addons.prefetch(version)
