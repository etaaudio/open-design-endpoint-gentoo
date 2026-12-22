"""What the control panel needs from the system it runs on: services, the boot command
line and applying network changes. This one is for ODE's Gentoo image (OpenRC, dhcpcd).

Everything that differs between systems is here, so another image can run the same panel
by installing its own host.py in place of this one. eta-pi-image does (Debian: systemd,
NetworkManager), with this repo's panel at a pinned commit: keep the names below stable.
A host may also define, for netsettings.py:

  network_now() -> dict                    settings in use before the panel saved any
  write_network(clean, password, changed)  in place of the dhcpcd/wpa_supplicant files

Reading needs no privileges; anything that changes the system is called by svcctl (root).
Paths are overridable for tests.
"""
import os
import re
import subprocess
from pathlib import Path

INITD = Path(os.environ.get("AUDIO_WEB_INITD", "/etc/init.d"))
RUNLEVEL = "default"
RUNLEVEL_DIR = Path(os.environ.get("AUDIO_WEB_RUNLEVEL", "/etc/runlevels/default"))
RC_STATE = Path(os.environ.get("AUDIO_WEB_RCSTATE", "/run/openrc"))
RC_SERVICE = os.environ.get("AUDIO_WEB_RCSERVICE", "rc-service").split()
CGROUP = Path(os.environ.get("AUDIO_WEB_SYS", "/sys")) / "fs/cgroup"

BOOT = "boot"                     # the boot partition's mount point, under /
CMDLINE_MARK = "ode.system="      # in every cmdline.txt of ours: without it, leave the file alone


def _run(*cmd) -> int:
    return subprocess.run(cmd).returncode


# ------------------------------------------------------------------ services
def installed(svc: str) -> bool:
    return (INITD / svc).exists()


def service_state(svc: str) -> dict:
    """OpenRC state of one service, read without privileges.

    installed: /etc/init.d/<svc> exists; enabled: it is in the default runlevel;
    state: from OpenRC's state dirs under /run/openrc, plus `rc-service status`
    for started services, which exits 32 when supervise-daemon gave up (crashed).
    """
    if not installed(svc):
        return {"installed": False, "enabled": False, "state": "missing"}
    enabled = (RUNLEVEL_DIR / svc).exists()
    if (RC_STATE / "starting" / svc).exists():
        state = "activating"
    elif (RC_STATE / "stopping" / svc).exists():
        state = "deactivating"
    elif (RC_STATE / "started" / svc).exists():
        status = subprocess.run([*RC_SERVICE, svc, "status"], capture_output=True, timeout=10)
        state = "failed" if status.returncode == 32 else "active"
    elif (RC_STATE / "failed" / svc).exists():
        state = "failed"
    else:
        state = "inactive"
    return {"installed": True, "enabled": enabled, "state": state}


def started(svc: str) -> bool:
    return subprocess.run(["rc-service", svc, "status"], capture_output=True).returncode == 0


def start(svc: str) -> int:
    return _run("rc-service", svc, "start")


def stop(svc: str) -> int:
    return _run("rc-service", svc, "stop")


def restart(svc: str) -> int:
    return _run("rc-service", svc, "restart")


def enable(svc: str) -> int:
    return _run("rc-update", "add", svc, RUNLEVEL)


def disable(svc: str) -> int:
    return _run("rc-update", "del", svc, RUNLEVEL)


def service_pids(svc: str) -> set[int]:
    """Every process OpenRC started for a service (its cgroup), in any cgroup layout."""
    pids = set()
    for f in (CGROUP / f"openrc.{svc}" / "cgroup.procs", CGROUP / "unified" / f"openrc.{svc}" / "cgroup.procs",
              CGROUP / "openrc" / svc / "cgroup.procs", CGROUP / "openrc" / svc / "tasks"):
        try:
            pids.update(int(n) for n in f.read_text().split() if n.isdigit())
        except OSError:
            pass
    return pids


def service_of(cgroup: str) -> str:
    """The service a process belongs to, from its /proc/<pid>/cgroup."""
    m = re.search(r"openrc[./]([\w.-]+)", cgroup)
    return m.group(1) if m else ""


# ------------------------------------------------------------------ network
def apply_hostname(name: str) -> None:
    _run("hostname", name)


def apply_network(parts, settings: dict) -> None:
    """Make the network match the files just written. parts: which changed."""
    if "wifi" in parts:
        if settings["wifi"]:
            enable("rpi-wifi")
            restart("rpi-wifi")
        else:
            stop("rpi-wifi")
            disable("rpi-wifi")
    if "ethernet" in parts or "wifi" in parts:
        restart("dhcpcd")
