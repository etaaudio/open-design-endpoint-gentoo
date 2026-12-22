"""Which core settings work together: ETA's (its page) and the Pi's (the Performance page).

ETA's busy mode polls the network on a core of its own at a real-time priority above nearly
everything else. Whatever else is put on that core never runs, so svcctl refuses to save a
combination that would do that, from either page, and says what to change. (The kernel's own
threads on that core are raised above ETA before it starts: rpi-audio/eta-config.)
"""
from perfsettings import cpus

POLL, IRQ = "3", "2"     # ETA's defaults (eta-rx.conf)


def _cores(cores) -> str:
    c = sorted(cores)
    return f"core {c[0]}" if len(c) == 1 else "cores " + " and ".join(str(x) for x in c)


def own_core(eta: dict, reserved_now: str) -> bool:
    """Whether ETA polls on a core of its own now (busy mode), as far as the settings tell."""
    return eta.get("mode") != "sleep" and not str(eta.get("interface") or "").startswith("wlan") \
        and int(eta.get("poll_cpu") or POLL) in cpus((reserved_now or "").strip())


def auto_governor(eta: dict, reserved_now: str) -> str:
    """What the CPU governor's "Automatic" means: full speed while ETA has a core of its own.
    On demand asks how busy the cores are about 490 times a second, with an interrupt each time:
    on a Pi 4 those were all that still reached ETA's core (156 in 4 minutes; none at full speed)."""
    return "performance" if own_core(eta, reserved_now) else "ondemand"


def problem(perf: dict, eta: dict, reserved_now: str = None, names: dict = None) -> str:
    """Why these settings can't work together, or ''. perf: performance.json's settings, eta:
    the ETA page's; reserved_now: the cores this running kernel keeps free (None: not known)."""
    poll, irq = int(eta.get("poll_cpu") or POLL), int(eta.get("irq_cpu") or IRQ)
    busy = eta.get("mode") == "busy"
    wifi = str(eta.get("interface") or "").startswith("wlan")
    reserved, in_use = cpus(perf["isolated"]), set(range(int(perf["cores"])))
    if busy and wifi:
        return "ETA's Busy timing mode doesn't work over Wi-Fi: choose Ethernet, or Auto or Sleep as the timing mode."
    if busy and poll not in reserved:
        return (f"ETA's timing mode is Busy, which needs core {poll} to itself. Reserve core {poll} under "
                f"Performance: Reserved cores, or choose Auto or Sleep as ETA's timing mode first.")
    if busy and reserved_now is not None and poll not in cpus(reserved_now.strip()):
        return (f"Core {poll} is reserved from the next restart on. Restart the Pi first, then choose Busy "
                f"(or choose Auto: ETA then switches to busy mode by itself after the restart).")
    if wifi or eta.get("mode") == "sleep" or poll not in reserved:
        return ""       # ETA sleeps between packets: it shares cores like any other program
    if irq == poll:
        return (f"Core {poll} is ETA's polling core: network interrupts there would never be handled. "
                f"Choose another network interrupts core on ETA's page.")
    if irq not in in_use:
        return (f"ETA's network interrupts core is core {irq}, which is switched off (Performance: Cores in use). "
                f"Choose a core that is in use.")
    if perf["irq_core"] and int(perf["irq_core"]) == poll:
        return (f"Core {poll} is ETA's polling core: interrupts there would never be handled. Choose another "
                f"core for interrupts on the Performance page, or another polling core on ETA's.")
    on_it = [(names or {}).get(e, e) for e, spec in sorted(perf["affinity"].items()) if poll in cpus(spec)]
    if on_it:
        return (f"Core {poll} is ETA's polling core: {' and '.join(on_it)} would stop working there. Pin "
                f"{'it' if len(on_it) == 1 else 'them'} to other cores ({_cores(in_use - reserved)}) on the Performance page.")
    return ""
