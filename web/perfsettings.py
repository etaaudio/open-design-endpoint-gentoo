"""Performance settings and the live monitor for rpi-audio-web.

Settings (kept in /etc/rpi-audio/performance.json, applied by svcctl as root):

  governor      CPU frequency governor, applied now and at every boot; "" = automatic (coreplan.py)
  cores         cores in use (core parking): maxcpus= on the kernel command line
  isolated      cores reserved for audio: isolcpus= nohz_full= rcu_nocbs=
  irq_core      the core that takes the network's and USB's interrupts
  usb_bundle    USB DACs: several ms of sound and feedback per interrupt (snd_usb_audio.bundle_ms,
                ODE's kernel patch); "" = automatic: on, but not on a Pi 3
  affinity      per endpoint: the cores its processes may run on

Kernel command line changes take effect after a restart of the Pi; the rest is
applied at once and again at boot (the rpi-tune service). Affinity is set on every
process and thread in the service's cgroup, the supervisor included, so a
respawned player keeps it.

The monitor reads /proc and /sys without privileges. Paths are overridable for
tests (AUDIO_WEB_NETROOT for /etc and /boot, AUDIO_WEB_SYS, AUDIO_WEB_PROC).
"""
import json
import os
import re
import threading
import time
from pathlib import Path

import host

ROOT = Path(os.environ.get("AUDIO_WEB_NETROOT", "/"))
SYS = Path(os.environ.get("AUDIO_WEB_SYS", "/sys"))
PROC = Path(os.environ.get("AUDIO_WEB_PROC", "/proc"))
SETTINGS = ROOT / "etc/rpi-audio/performance.json"
CMDLINE = ROOT / host.BOOT / "cmdline.txt"
RAM_ROOT = Path(os.environ.get("AUDIO_WEB_RAMROOT", "/mnt/rpi-ram"))

NCORES = 4   # Raspberry Pi 4 and 5
# ETA's receiver pins its own polling thread (poll_cpu in its config): never touch it
SELF_PINNED = {"eta"}
CMDLINE_KEYS = ("maxcpus", "isolcpus", "nohz_full", "rcu_nocbs")
GOVERNORS = [["", "Automatic: full speed while ETA has its own core"], ["performance", "Performance: full speed always"],
             ["ondemand", "On demand: speeds up under load"], ["schedutil", "Scheduler-guided"],
             ["powersave", "Power save: lowest speed"]]
CORE_SETS = ["", "0", "1", "2", "3", "0-1", "2-3", "1-3", "0-2"]
ISOLATED = [["", "None"], ["3", "Core 3"], ["2-3", "Cores 2 and 3"]]

USB_BUNDLE = [["", "Automatic (bundled)"], ["on", "Bundled: 4 ms at a time"], ["off", "One by one, as in standard Linux"]]

DEFAULTS = {"governor": "", "cores": 4, "isolated": "", "irq_core": "", "usb_bundle": "", "affinity": {}}


class PerfError(ValueError):
    pass


def cpus(spec: str) -> set[int]:
    """'1-3' or '0,2' -> {cores}"""
    out = set()
    for part in filter(None, spec.split(",")):
        a, _, b = part.partition("-")
        out.update(range(int(a), int(b or a) + 1))
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


# ------------------------------------------------------------------ settings
def read_settings() -> dict:
    values = json.loads(json.dumps(DEFAULTS))
    try:
        stored = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            values.update({k: stored[k] for k in DEFAULTS if k in stored})
    except (OSError, ValueError):
        pass
    return values


def validate(data: dict, endpoint_ids) -> dict:
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise PerfError(f"unknown setting: {', '.join(sorted(unknown))}")
    clean = read_settings()
    clean.update(data)
    if clean["governor"] not in {g for g, _ in GOVERNORS}:
        raise PerfError("CPU governor: not one of the choices")
    if isinstance(clean["cores"], str) and clean["cores"].isdigit():
        clean["cores"] = int(clean["cores"])
    if isinstance(clean["cores"], bool) or clean["cores"] not in (1, 2, 3, 4):
        raise PerfError("Cores in use: 1 to 4")
    online = set(range(clean["cores"]))
    if clean["isolated"] not in {v for v, _ in ISOLATED}:
        raise PerfError("Reserved cores: not one of the choices")
    iso = cpus(clean["isolated"])
    if iso and (not iso <= online or online - iso == set()):
        raise PerfError("Reserved cores: they must be in use, and leave at least one core for the system")
    if clean["irq_core"] not in ("", "0", "1", "2", "3") or (clean["irq_core"] and int(clean["irq_core"]) not in online):
        raise PerfError("Interrupts: a core that is in use")
    if clean["usb_bundle"] not in {v for v, _ in USB_BUNDLE}:
        raise PerfError("USB DAC interrupts: not one of the choices")
    aff = clean["affinity"]
    if not isinstance(aff, dict) or not set(aff) <= set(endpoint_ids) - SELF_PINNED:
        raise PerfError("Affinity: unknown endpoint")
    for eid, spec in aff.items():
        if spec not in CORE_SETS or not cpus(spec) <= online:
            raise PerfError(f"Affinity for {eid}: pick cores that are in use")
    clean["affinity"] = {k: v for k, v in aff.items() if v}
    return clean


def cmdline_tokens(clean: dict) -> list[str]:
    toks = []
    if clean["cores"] < NCORES:
        toks.append(f"maxcpus={clean['cores']}")
    if clean["isolated"]:
        toks += [f"{k}={clean['isolated']}" for k in ("isolcpus", "nohz_full", "rcu_nocbs")]
    return toks


def running_slot() -> str:
    """The boot slot this system started from (a or b), as the initramfs recorded it."""
    slot = _read(RAM_ROOT / "slot").strip()
    if slot not in ("a", "b"):
        slot = next((w.split("=", 1)[1] for w in _read(PROC / "cmdline").split()
                     if w.startswith("ode.slot=")), "")
    return slot if slot in ("a", "b") else ""


def cmdline_path() -> Path:
    """The running slot's cmdline.txt (boot/<slot>/), or boot/cmdline.txt on an image
    without slots. Call with the boot partition mounted."""
    slot = running_slot()
    if slot and (ROOT / "boot" / slot / "cmdline.txt").exists():
        return ROOT / "boot" / slot / "cmdline.txt"
    return CMDLINE


def new_cmdline(text: str, clean: dict) -> str:
    """The boot command line with only our keys replaced; everything else kept as is."""
    words = [w for w in text.split() if w.split("=", 1)[0] not in CMDLINE_KEYS]
    return " ".join(words + cmdline_tokens(clean)) + "\n"


def reboot_needed() -> bool:
    """True when the kernel runs with other core settings than the panel chose."""
    want = set(cmdline_tokens(read_settings()))
    have = {w for w in _read(PROC / "cmdline").split() if w.split("=", 1)[0] in CMDLINE_KEYS}
    return want != have


def write(clean: dict) -> None:
    def atomic(path: Path, text: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    atomic(SETTINGS, json.dumps(clean, indent=1) + "\n")


# ------------------------------------------------------------------ applying (root)
def apply_governor(gov: str) -> list[str]:
    errors = []
    if not gov:
        return errors
    for f in sorted(SYS.glob("devices/system/cpu/cpu[0-9]*/cpufreq/scaling_governor")):
        try:
            f.write_text(gov)
        except OSError as e:
            errors.append(f"{f.parent.parent.name}: {e.strerror}")
    # On demand looks at the load up to 490 times a second, with an interrupt each time: 50 will do (ETA's buffer is 20 ms).
    for f in SYS.glob("devices/system/cpu/cpufreq/**/ondemand/sampling_rate"):
        try:
            f.write_text("20000")   # microseconds
        except OSError as e:
            errors.append(f"sampling rate: {e.strerror}")
    return errors


def apply_irqs(core: str) -> list[str]:
    """Network (end0, eth0) and USB (xhci) interrupts onto one core. Some can't move: the
    Pi 4's USB sits behind the PCIe bridge; those are reported, not fatal."""
    errors = []
    if not core:
        return errors
    for line in _read(PROC / "interrupts").splitlines():
        m = re.match(r"^\s*(\d+):", line)
        if m and re.search(r"\b(eth|end)\d|xhci|bcmgenet", line):
            try:
                (PROC / "irq" / m.group(1) / "smp_affinity_list").write_text(core)
            except OSError:
                errors.append(f"irq {m.group(1)} can't move")
    return errors


def apply_usb_bundle(choice: str) -> list[str]:
    """From the next time a player opens the DAC. Kernels without the patch have no such setting."""
    f = SYS / "module/snd_usb_audio/parameters/bundle_ms"
    pi3 = "Raspberry Pi 3" in _read(PROC / "device-tree/model")
    if not f.exists():
        return []
    try:
        f.write_text("0" if choice == "off" or (not choice and pi3) else "4")
    except OSError as e:
        return [f"USB DAC interrupts: {e.strerror}"]
    return []


def apply_affinity(services, spec: str) -> int:
    """Pin every thread of the services' processes; '' means all cores in use."""
    want = cpus(spec) if spec else set(range(os.cpu_count() or NCORES))
    done = 0
    for svc in services:
        for pid in host.service_pids(svc):
            for task in (PROC / str(pid) / "task").glob("*"):
                try:
                    os.sched_setaffinity(int(task.name), want)
                    done += 1
                except (OSError, ValueError, AttributeError):
                    pass
    return done


def apply_all(endpoints: list, auto_governor: str = "") -> list[str]:
    s = read_settings()
    errors = apply_governor(s["governor"] or auto_governor) + apply_irqs(s["irq_core"]) + apply_usb_bundle(s["usb_bundle"])
    for e in endpoints:
        if e["id"] in SELF_PINNED:
            continue
        # unpinned: every core in use except the reserved ones
        spec = s["affinity"].get(e["id"]) or ",".join(
            str(c) for c in sorted(set(range(s["cores"])) - cpus(s["isolated"])))
        apply_affinity(e["services"], spec)
    return errors


# ------------------------------------------------------------------ monitor
_lock = threading.Lock()
_prev = {"t": 0.0, "cpu": {}, "procs": {}}
CLK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def _cpu_times():
    out = {}
    for line in _read(PROC / "stat").splitlines():
        if line.startswith("cpu"):
            f = line.split()
            vals = [int(x) for x in f[1:9]]
            idle = vals[3] + vals[4]
            out[f[0]] = (sum(vals), idle)
    return out


def _service_of(pid: str) -> str:
    return host.service_of(_read(PROC / pid / "cgroup"))


def _busy_core(pid: str, default: int) -> int:
    """The core of the process's busiest thread: its main thread may be idle on another
    (ETA polls on the reserved core from a thread of its own)."""
    best = (-1, default)
    for st in (_read(p) for p in (PROC / pid / "task").glob("*/stat")):
        f = st[st.rfind(")") + 2:].split()
        try:
            best = max(best, (int(f[11]) + int(f[12]), int(f[36])))
        except (IndexError, ValueError):
            continue
    return best[1]


def monitor() -> dict:
    now = time.monotonic()
    cpu = _cpu_times()
    procs = {}
    for d in PROC.glob("[0-9]*"):
        st = _read(d / "stat")
        if not st:
            continue
        name = st[st.find("(") + 1:st.rfind(")")]
        f = st[st.rfind(")") + 2:].split()
        try:
            procs[d.name] = (name, int(f[11]) + int(f[12]), int(f[21]) * 4096, int(f[36]))
        except (IndexError, ValueError):
            continue
    with _lock:
        dt = now - _prev["t"] if _prev["t"] else 0
        usage = {}
        for k, (tot, idle) in cpu.items():
            p = _prev["cpu"].get(k)
            if p and tot > p[0]:
                usage[k] = round(100 * (1 - (idle - p[1]) / (tot - p[0])), 1)
        top = []
        if dt > 0:
            for pid, (name, ticks, rss, last_cpu) in procs.items():
                p = _prev["procs"].get(pid)
                if p and ticks > p[1]:
                    top.append({"pid": int(pid), "name": name, "cpu": round(100 * (ticks - p[1]) / CLK / dt, 1),
                                "rss": rss, "core": last_cpu})
        _prev.update(t=now, cpu=cpu, procs=procs)
    top.sort(key=lambda p: -p["cpu"])
    top = top[:8]
    for p in top:
        p["service"] = _service_of(str(p["pid"]))
        p["core"] = _busy_core(str(p["pid"]), p["core"])
    cores = []
    for c in range(NCORES):
        d = SYS / f"devices/system/cpu/cpu{c}"
        online = c == 0 or _read(d / "online") != "0"
        freq = _read(d / "cpufreq/scaling_cur_freq")
        cores.append({"core": c, "online": online and f"cpu{c}" in cpu,
                      "usage": usage.get(f"cpu{c}"), "mhz": int(freq) // 1000 if freq.isdigit() else None,
                      "governor": _read(d / "cpufreq/scaling_governor")})
    mem = {}
    for line in _read(PROC / "meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) * 1024
    try:
        st = os.statvfs(RAM_ROOT)
        ram_root = {"used": (st.f_blocks - st.f_bfree) * st.f_frsize, "size": st.f_blocks * st.f_frsize}
    except (OSError, AttributeError):
        ram_root = None
    temp = _read(SYS / "class/thermal/thermal_zone0/temp")
    throttled = _read(SYS / "devices/platform/soc/soc:firmware/get_throttled")
    up = _read(PROC / "uptime").split()
    return {
        "cores": cores, "total": usage.get("cpu"),
        "temp": round(int(temp) / 1000, 1) if temp.lstrip("-").isdigit() else None,
        "throttled": int(throttled, 16) if re.fullmatch(r"[0-9a-fA-F]+", throttled or "") else None,
        "memTotal": mem.get("MemTotal"), "memAvailable": mem.get("MemAvailable"), "ramRoot": ram_root,
        "load": _read(PROC / "loadavg").split()[:3],
        "uptime": int(float(up[0])) if up else None,
        "isolated": _read(SYS / "devices/system/cpu/isolated"),
        "top": top,
    }
