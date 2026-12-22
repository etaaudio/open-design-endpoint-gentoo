"""System → Kernel (Pi 4 and 5): switch to another kernel of this release, installed and
started like an update (updates.py: kernels(), install(kernel=...))."""
import os
import subprocess
import sys
from http import HTTPStatus

import updates


def _srv():
    import features
    return features.server


def _view(req, m, data):
    return req.send(HTTPStatus.OK, updates.kernels())


def _install(req, m, data):
    name = data.get("kernel") if isinstance(data, dict) else None
    if not isinstance(name, str) or not updates.KERNEL_NAME_RE.match(name):
        return req.error(HTTPStatus.BAD_REQUEST, 'send {"kernel": "<name>"}')
    try:
        ok, _, message = _srv().svcctl("kernel-install", name)
    except (OSError, subprocess.SubprocessError) as e:
        ok, message = False, str(e)
    if not ok:
        return req.error(HTTPStatus.INTERNAL_SERVER_ERROR, message or "couldn't start the kernel change")
    return req.send(HTTPStatus.OK, updates.kernels())


ROUTES = [("GET", r"^/api/kernel$", _view), ("POST", r"^/api/kernel$", _install)]


def _kernel_install(args, persist):
    """Answer the page now; switch kernels in the background (kernel-run)."""
    if len(args) != 1 or not updates.KERNEL_NAME_RE.match(args[0]):
        sys.exit("unknown kernel")
    updates._status("starting")
    svcctl = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "svcctl")
    subprocess.Popen([sys.executable, "-I", svcctl, "kernel-run", args[0]],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _kernel_run(args, persist):
    if len(args) != 1 or not updates.KERNEL_NAME_RE.match(args[0]):
        sys.exit("unknown kernel")
    return updates.install(kernel=args[0])


COMMANDS = {
    "kernel-install": (_kernel_install, "<name>  switch to another kernel of this release "
                                        "(System → Kernel), in the background; restarts into it"),
    "kernel-run": (_kernel_run, "<name>  the background part of kernel-install"),
}
