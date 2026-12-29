"""ODE updates: check for a new release, and install one safely.

A release publishes, per board, a manifest (ode-<board>-update.json) signed with the
project's Ed25519 key (.sig), and the files it lists with their size and SHA-256:
root.sqfs (the system) and boot.tar (firmware, kernel, initramfs, device trees).

Checking (the panel, unprivileged): download the manifest and its signature, verify
the signature against the key built into this system, and compare versions. Nothing
is trusted before the signature checks out.

Betas (vX.Y.Z-beta.N) are pre-releases, signed the same way, which GitHub's "latest" leaves
out. A Pi with the beta switch on (System → Updates; on by itself while it runs a beta) also
reads the beta channel, a release that only holds the newest beta's manifest, and takes
whichever is newer: vX.Y.Z comes after all its betas. docs/RELEASES.md

Installing (svcctl, root): check again, then write the new version into the slot that
is not running (ODE_SYSTEM/<slot>/root.sqfs, BOOT/<slot>/), verifying every file's
size and checksum as it is written. Then:
  Pi 4 and 5: restart once into the new slot (the firmware's tryboot). The new system
    makes it the default only once it is up (finish()); if it doesn't come up, the next
    restart or power cycle is back on the old one.
  Pi 3 (no tryboot): switch config.txt to the new slot and restart. The old slot stays
    on the card; GUIDE.md says how to switch back by hand.
The running system and its slot are never touched, so a failed download or a power cut
during an update leaves the Pi as it was.

Kernel choices (System → Kernel, Pi 4 and 5): a release also lists, in the same signed
manifest, one package per kernel (ode-<board>-kernel-<name>.tar: the boot slot's kernel,
device trees, overlays and initramfs, plus modules.sqfs for the non-standard ones). Choosing
one writes this same system with that kernel into the free slot and restarts into it with
tryboot, exactly like an update, so a kernel that doesn't start leaves the Pi on the one it
had. Updates keep the chosen kernel when the new release has it.
"""
import ctypes
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

SHARE = Path(os.environ.get("ODE_SHARE", "/usr/share/rpi-audio"))
KEY = SHARE / "update-key.pem"
SETTINGS = Path(os.environ.get("ODE_UPDATE_SETTINGS", "/etc/rpi-audio/updates.json"))
PENDING = Path("/etc/rpi-audio/update-pending.json")     # saved with the settings
RESULT = Path("/etc/rpi-audio/update-result.json")       # what the last update did
RUN = Path(os.environ.get("ODE_UPDATE_RUN", "/run/ode-update"))
STATUS = RUN / "status.json"                             # progress, for the panel
KERNEL = Path("/etc/rpi-audio/kernel.json")             # the chosen kernel, saved with the settings
RAM = Path("/mnt/rpi-ram")
PERSIST = "/usr/sbin/rpi-persist"
TRYBOOT_BOARDS = ("rpi4", "rpi5")
MAX_MANIFEST = 64 * 1024
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?$")
BETA_CHANNEL = "/download/beta-channel"       # the release holding the newest beta's signed manifest
KERNEL_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
USER_AGENT = "ODE-updater"


# A whole update in one file, from ETA Player: ETA's receiver stores it here (update_file in
# rootfs/usr/lib/rpi-audio/eta-config) and starts `svcctl update-file`. After ETA's own header
# comes a tar with the same signed manifest and files a release has. The receiver isn't trusted:
# all of it is checked here again, exactly like a download.
FILE = RAM / "eta-update" / "new"
FILE_HEADER = 180
FILE_PARTS = ("update.json", "update.json.sig", "boot.tar", "root.sqfs")


class UpdateError(Exception):
    def __init__(self, message: str, code: int = 12):
        super().__init__(message)
        self.code = code        # ETA's reason for it (UPDATE_RESULT, eta-protocol/docs/SPEC.md 7.5)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def current() -> dict:
    return {"version": _read(SHARE / "version") or "unknown",
            "board": _read(SHARE / "board-id"),
            "url": _read(SHARE / "update-url")}


# ------------------------------------------------------------------ settings
def read_settings() -> dict:
    s = _json(SETTINGS)
    s = s if isinstance(s, dict) else {}
    beta = is_beta(current()["version"])     # a Pi set up with a beta gets the next one too
    return {"check": s.get("check", True) is not False, "beta": bool(s.get("beta", beta))}


def write_settings(data) -> dict:
    """Root (svcctl). Only known keys, only booleans."""
    if not isinstance(data, dict) or not data or not set(data) <= {"check", "beta"} \
            or not all(isinstance(v, bool) for v in data.values()):
        raise UpdateError('send {"check": true|false} or {"beta": true|false}')
    clean = {**read_settings(), **data}
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean) + "\n", encoding="utf-8")
    os.replace(tmp, SETTINGS)
    return clean


# ------------------------------------------------------------------ checking
def parse_version(v: str):
    """A comparable version, or None. A release sorts after its own betas."""
    m = VERSION_RE.match(v or "")
    if not m:
        return None
    major, minor, patch, beta = m.groups()
    return (int(major), int(minor), int(patch), 1 if beta is None else 0, int(beta or 0))


def is_beta(v: str) -> bool:
    p = parse_version(v)
    return p is not None and p[3] == 0


def is_newer(latest: str, running: str) -> bool:
    new, old = parse_version(latest), parse_version(running)
    if new is None:
        return False
    return old is None or new > old        # a development build takes any release


def _fetch(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError(f"{url.rsplit('/', 1)[-1]} is larger than expected")
    return data


def verify_signature(data: bytes, sig: bytes) -> bool:
    """Ed25519 signature check with the key built into this system (openssl)."""
    if not KEY.exists():
        raise UpdateError("this system has no update key")
    with tempfile.TemporaryDirectory() as d:
        m, s = Path(d, "m"), Path(d, "s")
        m.write_bytes(data)
        s.write_bytes(sig)
        r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(KEY),
                            "-rawin", "-in", str(m), "-sigfile", str(s)],
                           capture_output=True, timeout=30)
    return r.returncode == 0


def fetch_manifest(this_version: bool = False) -> dict:
    """The newest release's manifest for this board (or, this_version, the manifest of the
    release this system is), only if its signature is good. With betas on, the newer of the
    newest release's and the newest beta's; one of the two may be missing."""
    if this_version or not read_settings()["beta"]:
        return _manifest(this_version)
    found, error = [], None
    for channel in ("", BETA_CHANNEL):
        try:
            found.append(_manifest(channel=channel))
        except UpdateError as e:
            error = error or e
    if not found:
        raise error
    return max(found, key=lambda m: parse_version(m["version"]))


def _manifest(this_version: bool = False, channel: str = "") -> dict:
    me = current()
    if not me["url"] or not me["board"]:
        raise UpdateError("this system doesn't know where updates come from")
    url = me["url"].rstrip("/")
    if this_version:
        if parse_version(me["version"]) is None:
            raise UpdateError("kernel choices come with ODE's releases; this is a development build")
        url = re.sub(r"/latest/download$", f"/download/{me['version']}", url)
    if channel:
        url = re.sub(r"/latest/download$", channel, url)
    base = f"{url}/ode-{me['board']}-update.json"
    try:
        data = _fetch(base, MAX_MANIFEST)
        sig = _fetch(base + ".sig", 1024)
    except OSError as e:   # URLError, HTTPError, timeouts
        raise UpdateError(f"couldn't reach the update server ({getattr(e, 'reason', e)})") from e
    m = _checked(data, sig)
    if this_version and m["version"] != me["version"]:
        raise UpdateError(f"the release's manifest is for {m['version']}, not {me['version']}")
    return m


def _checked(data: bytes, sig: bytes) -> dict:
    """The manifest in data, once its signature and everything in it is right."""
    me = current()
    if not verify_signature(data, sig):
        raise UpdateError("the update's signature is not valid: not installing it", 3)
    try:
        m = json.loads(data)
    except ValueError as e:
        raise UpdateError("the update manifest is unreadable") from e
    if not isinstance(m, dict) or m.get("format") != 1 or m.get("board") != me["board"]:
        raise UpdateError("the update is for a different board", 5)
    files = m.get("files")
    if not isinstance(files, dict) or set(files) != {"root.sqfs", "boot.tar"}:
        raise UpdateError("the update manifest lists unexpected files")
    kernels = m.get("kernels", {})
    if not isinstance(kernels, dict) or not all(KERNEL_NAME_RE.match(str(k)) for k in kernels):
        raise UpdateError("the update manifest lists unexpected kernels")
    for f in [*files.values(), *kernels.values()]:
        if not (isinstance(f, dict) and isinstance(f.get("size"), int) and f["size"] > 0
                and re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", "")))
                and str(f.get("url", "")).startswith("https://")):
            raise UpdateError("the update manifest is incomplete")
    if parse_version(m.get("version", "")) is None:
        raise UpdateError("the update has no version number")
    return m


def _file_manifest(f) -> dict:
    """The manifest of an update file (FILE, open). Its files get "at": where they are in it."""
    f.seek(FILE_HEADER)
    parts = {}
    try:
        with tarfile.open(fileobj=f, mode="r:") as t:
            for name in FILE_PARTS:
                p = t.next()
                if p is None or p.name != name or not p.isreg():
                    raise UpdateError("this isn't an ODE update file", 8)
                parts[name] = p
    except tarfile.TarError as e:
        raise UpdateError("the update file is damaged", 8) from e

    def small(name: str, limit: int) -> bytes:
        if parts[name].size > limit:
            raise UpdateError("the update file is damaged", 8)
        f.seek(parts[name].offset_data)
        return f.read(parts[name].size)
    m = _checked(small("update.json", MAX_MANIFEST), small("update.json.sig", 1024))
    for name, entry in m["files"].items():
        entry["at"] = parts[name].offset_data
    return m


def check() -> dict:
    """For the panel: is there something newer? Never raises."""
    me = current()
    out = {"checked": int(time.time()), "current": me["version"]}
    try:
        m = fetch_manifest()
    except UpdateError as e:
        return {**out, "error": str(e)}
    size = sum(f["size"] for f in m["files"].values())
    return {**out, "latest": m["version"], "available": is_newer(m["version"], me["version"]),
            "size": size, "notes": m.get("notes", ""), "date": m.get("date", "")}


def kernel_choice() -> str:
    k = _json(KERNEL)
    name = k.get("kernel") if isinstance(k, dict) else None
    return name if isinstance(name, str) and KERNEL_NAME_RE.match(name) else "standard"


def kernels() -> dict:
    """For the panel: the kernel running, the one chosen, and what this release offers
    (from its signed manifest). Never raises."""
    me = current()
    out = {"running": os.uname().release, "choice": kernel_choice(),
           "supported": me["board"] in TRYBOOT_BOARDS, **status()}
    if not out["supported"]:
        return out
    try:
        m = fetch_manifest(this_version=True)
    except UpdateError as e:
        return {**out, "error": str(e)}
    return {**out, "available": {k: f["size"] for k, f in m.get("kernels", {}).items()}}


def status() -> dict:
    """What the panel shows: progress of an install, and the last result."""
    return {"progress": _json(STATUS), "result": _json(RESULT), "pending": _json(PENDING)}


# ------------------------------------------------------------------ installing (root)
def _status(state: str, **extra):
    RUN.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "time": int(time.time()), **extra}), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATUS)


def _run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise UpdateError(f"{cmd[0]}: {(r.stderr or r.stdout).strip()[:200]}")


def running_slot() -> str:
    slot = _read(RAM / "slot")
    if slot not in ("a", "b"):
        slot = next((w.split("=", 1)[1] for w in _read(Path("/proc/cmdline")).split()
                     if w.startswith("ode.slot=")), "a")
    return slot if slot in ("a", "b") else "a"


class Mounted:
    """A partition mounted read-write for the update, put back as it was afterwards."""
    def __init__(self, label: str, existing: Path, mountpoint: Path):
        self.label, self.existing, self.mp, self.how = label, existing, mountpoint, None

    def __enter__(self) -> Path:
        if self.existing and os.path.ismount(self.existing):
            _run("mount", "-o", "remount,rw", str(self.existing))
            self.how, self.mp = "remount", self.existing
        else:
            self.mp.mkdir(parents=True, exist_ok=True)
            _run("mount", "-o", "rw,noatime", f"LABEL={self.label}", str(self.mp))
            self.how = "mount"
        return self.mp

    def __exit__(self, *exc):
        os.sync()
        if self.how == "remount":
            subprocess.run(["mount", "-o", "remount,ro", str(self.mp)], capture_output=True)
        elif self.how == "mount":
            subprocess.run(["umount", str(self.mp)], capture_output=True)


class _Part:
    """One file inside the update file, read like a download."""
    def __init__(self, f, at: int, size: int):
        self.f, self.left = f, size
        f.seek(at)

    def read(self, n: int) -> bytes:
        b = self.f.read(min(n, self.left))
        self.left -= len(b)
        return b

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def _download(f: dict, dest: Path, label: str, done_before: int, total: int, file=None):
    """Stream one file to dest, checking its size and SHA-256 on the way. From its url, or
    (file) out of an open update file."""
    part = dest.with_name(dest.name + ".part")
    h, n, last = hashlib.sha256(), 0, 0.0
    req = urllib.request.Request(f["url"], headers={"User-Agent": USER_AGENT})
    try:
        with (_Part(file, f["at"], f["size"]) if file else urllib.request.urlopen(req, timeout=60)) as r, open(part, "wb") as out:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                n += len(chunk)
                if n > f["size"]:
                    raise UpdateError(f"{label} is larger than the manifest says")
                h.update(chunk)
                out.write(chunk)
                if time.monotonic() - last > 1:
                    _status("downloading", file=label, done=done_before + n, total=total)
                    last = time.monotonic()
            out.flush()
            os.fsync(out.fileno())
    except OSError as e:
        part.unlink(missing_ok=True)
        raise UpdateError(f"download of {label} failed ({getattr(e, 'reason', e)})") from e
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    if n != f["size"] or h.hexdigest() != f["sha256"]:
        part.unlink(missing_ok=True)
        raise UpdateError(f"{label}: checksum does not match the signed manifest; nothing was changed", 8)
    os.replace(part, dest)


def _write_atomic(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    os.sync()


def _with_slot(config: str, slot: str) -> str:
    if not re.search(r"(?m)^os_prefix=", config):
        raise UpdateError("config.txt has no os_prefix line: this card's layout is too old to update")
    return re.sub(r"(?m)^os_prefix=.*$", f"os_prefix={slot}/", config)


def _persist() -> bool:
    """Save the settings to the card. False when that failed."""
    if not os.path.exists(PERSIST):
        return True
    try:
        return subprocess.run([PERSIST, "save"], capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _slots() -> tuple:
    """The running slot and the free one, which the caller erases. Never the one config.txt
    names: the Pi starts from it."""
    old = running_slot()
    new = "b" if old == "a" else "a"
    with Mounted("BOOT", None, RUN / "bootpart") as boot:
        if _with_slot((boot / "config.txt").read_text(encoding="utf-8"), new) == (boot / "config.txt").read_text(encoding="utf-8"):
            raise UpdateError("this version hasn't been made the one the Pi starts with; restart the Pi, then try again")
    return old, new


def install(kernel: str = "", from_file: bool = False) -> int:
    """Root, run detached by svcctl: install the newest release, or (kernel) switch this
    release to another kernel, or (from_file) install FILE. Progress goes to STATUS. 0, or
    why it wasn't installed (UpdateError.code)."""
    RUN.mkdir(parents=True, exist_ok=True)
    lock = open(RUN / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 10   # one is already running
    try:
        if kernel:
            _install_kernel(kernel)
        elif from_file:
            with open(os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:   # its folder isn't root's
                _install(f)
        else:
            _install()
    except Exception as e:   # noqa: BLE001  whatever it was, say so on the page
        _status("failed", message=str(e) if isinstance(e, UpdateError) else f"{type(e).__name__}: {e}")
        return getattr(e, "code", 12)
    return 0


def _fetch_kernel(f: dict, done_before: int = 0, total: int = 0) -> Path:
    """Download one kernel package (checked against the signed manifest) and unpack it in
    RAM. Returns the directory: a/ (boot slot files), kernel.release, maybe modules.sqfs."""
    stage = RUN / "kernel"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    _download(f, RUN / "kernel.tar", "kernel", done_before, total or f["size"])
    with tarfile.open(RUN / "kernel.tar") as t:
        t.extractall(stage, filter="data")
    (RUN / "kernel.tar").unlink()
    if not (stage / "a").is_dir() or not _read(stage / "kernel.release"):
        raise UpdateError("the kernel package is incomplete")
    return stage


def _put_kernel(kstage: Path, boot_slot: Path, system_slot: Path):
    """Lay a kernel package over a new slot: its boot files, and its modules (or none)."""
    shutil.copytree(kstage / "a", boot_slot, dirs_exist_ok=True)
    mods = system_slot / "modules.sqfs"
    mods.unlink(missing_ok=True)
    if (kstage / "modules.sqfs").exists():
        shutil.copyfile(kstage / "modules.sqfs", mods)


def _panic_reboot(cmdline: str) -> str:
    """A kernel that panics restarts after 10 s, and tryboot then starts the old slot."""
    return cmdline if re.search(r"\bpanic=", cmdline) else cmdline.rstrip("\n") + " panic=10\n"


def _restart(pending: dict, message: dict):
    """Remember what we're doing (saved with the settings), then restart into it."""
    PENDING.write_text(json.dumps({**pending, "time": int(time.time())}), encoding="utf-8")
    if not _persist():
        # without that note the new system couldn't settle in: stay with this one
        PENDING.unlink(missing_ok=True)
        with Mounted("BOOT", None, RUN / "bootpart") as boot:
            _write_atomic(boot / "config.txt", _with_slot((boot / "config.txt").read_text(encoding="utf-8"), pending["old_slot"]))
            (boot / "tryboot.txt").unlink(missing_ok=True)
        raise UpdateError("the settings couldn't be saved to the card, so the Pi stays with the version it has")
    RESULT.unlink(missing_ok=True)
    _status("restarting", **message)
    time.sleep(2)
    if pending.get("tryboot"):
        (RUN / "tryboot").write_text("1")   # ode-update-commit's stop() restarts with it
    subprocess.Popen(["reboot"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _install_kernel(name: str):
    _status("checking")
    me = current()
    if me["board"] not in TRYBOOT_BOARDS:
        raise UpdateError("kernel choices need a Raspberry Pi 4 or 5")
    m = fetch_manifest(this_version=True)
    f = m.get("kernels", {}).get(name)
    if not f:
        raise UpdateError(f"ODE {me['version']} has no {name} kernel")
    old, new = _slots()
    kstage = _fetch_kernel(f)
    release = _read(kstage / "kernel.release")

    # 1. this same system into the free slot, with the kernel's modules
    _status("writing")
    with Mounted("ODE_SYSTEM", RAM / "system", RUN / "system") as system:
        src = RAM / "root.sqfs" if (RAM / "root.sqfs").exists() else system / old / "root.sqfs"
        slot_dir = system / new
        shutil.rmtree(slot_dir, ignore_errors=True)
        slot_dir.mkdir()
        # everything _put_kernel lays there: its modules and its boot files
        need = src.stat().st_size + sum(x.stat().st_size for x in kstage.rglob("*") if x.is_file())
        free = shutil.disk_usage(system).free
        if free < need + (16 << 20):
            raise UpdateError(f"not enough room on the card's system partition "
                              f"({free >> 20} MB free, {need >> 20} MB needed)")
        shutil.copyfile(src, slot_dir / "root.sqfs")
        if (system / old / "root.sqfs.sha256").exists():
            shutil.copyfile(system / old / "root.sqfs.sha256", slot_dir / "root.sqfs.sha256")
        _put_kernel(kstage, slot_dir, slot_dir)
        os.sync()

    # 2. the running slot's boot files into the free one, with the new kernel's over them
    with Mounted("BOOT", None, RUN / "bootpart") as boot:
        target = boot / new
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(boot / old, target)
        shutil.copytree(kstage / "a", target, dirs_exist_ok=True)
        cmdline = (target / "cmdline.txt").read_text(encoding="utf-8")
        cmdline = re.sub(r"\bode\.slot=\S+", f"ode.slot={new}", cmdline)
        _write_atomic(target / "cmdline.txt", _panic_reboot(cmdline))
        _write_atomic(boot / "tryboot.txt", _with_slot((boot / "config.txt").read_text(encoding="utf-8"), new))
    shutil.rmtree(kstage, ignore_errors=True)

    _restart({"kind": "kernel", "version": me["version"], "from": me["version"], "slot": new,
              "old_slot": old, "tryboot": True, "kernel": name, "release": release,
              "from_release": os.uname().release}, {"kernel": name})


def _install(file=None):
    _status("checking")
    me = current()
    m = _file_manifest(file) if file else fetch_manifest()
    if not is_newer(m["version"], me["version"]):
        raise UpdateError(f"{me['version']} is already the newest version", 6)
    files = m["files"]
    total = files["root.sqfs"]["size"] + files["boot.tar"]["size"]
    old, new = _slots()
    # keep the chosen kernel, if the new release has it (otherwise: its standard one)
    choice = kernel_choice() if me["board"] in TRYBOOT_BOARDS else "standard"
    kfile = m.get("kernels", {}).get(choice) if choice != "standard" else None
    if kfile:
        total += kfile["size"]

    # 1. the boot files into RAM first (small), checked
    stage = RUN / "boot"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    _download(files["boot.tar"], RUN / "boot.tar", "boot files", 0, total, file)
    with tarfile.open(RUN / "boot.tar") as t:
        t.extractall(stage, filter="data")
    (RUN / "boot.tar").unlink()
    if not (stage / "a" / "cmdline.txt").exists():
        raise UpdateError("the boot files are incomplete")

    # 2. the system into the free slot on ODE_SYSTEM, checked as it's written
    with Mounted("ODE_SYSTEM", RAM / "system", RUN / "system") as system:
        slot_dir = system / new
        shutil.rmtree(slot_dir, ignore_errors=True)
        slot_dir.mkdir()
        free = shutil.disk_usage(system).free
        need = files["root.sqfs"]["size"] + (kfile["size"] if kfile else 0)   # the kernel's modules go here too
        if free < need + (16 << 20):
            raise UpdateError(f"not enough room on the card's system partition "
                              f"({free >> 20} MB free, {need >> 20} MB needed)")
        _download(files["root.sqfs"], slot_dir / "root.sqfs", "system", files["boot.tar"]["size"], total, file)
        (slot_dir / "root.sqfs.sha256").write_text(f"{files['root.sqfs']['sha256']}  root.sqfs\n")
        kstage = None
        if kfile:
            try:
                kstage = _fetch_kernel(kfile, total - kfile["size"], total)
                _put_kernel(kstage, slot_dir, slot_dir)
            except UpdateError:
                if not file:
                    raise
                kfile = None    # the file has the standard kernel only, and there is no internet: take that one
        os.sync()

    # 3. the boot files into the free slot on BOOT; the running slot is left alone
    _status("writing")
    import perfsettings   # noqa: PLC0415  (next to this file) keep the core settings
    with Mounted("BOOT", None, RUN / "bootpart") as boot:
        target = boot / new
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(stage / "a", target)
        if kstage:
            shutil.copytree(kstage / "a", target, dirs_exist_ok=True)
        cmdline = (target / "cmdline.txt").read_text(encoding="utf-8")
        cmdline = re.sub(r"\bode\.slot=\S+", f"ode.slot={new}", cmdline)
        if kstage:
            cmdline = _panic_reboot(cmdline)
        cmdline = perfsettings.new_cmdline(cmdline, perfsettings.read_settings())
        _write_atomic(target / "cmdline.txt", cmdline)
        for f in stage.iterdir():           # firmware: only the top-level files that changed
            if f.is_file() and (not (boot / f.name).exists()
                                or (boot / f.name).read_bytes() != f.read_bytes()):
                shutil.copyfile(f, boot / (f.name + ".tmp"))
                os.replace(boot / (f.name + ".tmp"), boot / f.name)
        config = (boot / "config.txt").read_text(encoding="utf-8")
        tryboot = me["board"] in TRYBOOT_BOARDS
        if tryboot:
            _write_atomic(boot / "tryboot.txt", _with_slot(config, new))
        else:
            _write_atomic(boot / "config.txt", _with_slot(config, new))
    shutil.rmtree(stage, ignore_errors=True)
    release = _read(kstage / "kernel.release") if kstage else None
    if kstage:
        shutil.rmtree(kstage, ignore_errors=True)

    # 3b. features that keep files made for each version (add-ons) get the new version's
    #     now, so its first boot has them (best effort: web/features/)
    import features   # noqa: PLC0415
    features.call("before_restart", m["version"])

    # 4. remember what we're doing (saved with the settings), then restart into it
    _restart({"version": m["version"], "from": me["version"], "slot": new, "old_slot": old,
              "tryboot": tryboot, "kernel": choice if kfile else "standard", "release": release},
             {"version": m["version"]})


def _tryboot_arg() -> bytes:
    """0: the usual part. Beside another system it has to be named (web/features/betaos.py)."""
    part = _read(RUN / "part")
    return f"{part if part.isdigit() else 0} tryboot".encode()


def reboot_tryboot():
    """The very end of shutdown: restart once into tryboot.txt. The Raspberry Pi
    firmware driver sets the tryboot flag when the restart command contains 'tryboot'."""
    os.sync()
    libc = ctypes.CDLL(None, use_errno=True)
    # reboot(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART2, arg); aarch64 nr 142
    libc.syscall(142, 0xfee1dead, 672274793, 0xA1B2C3D4, ctypes.c_char_p(_tryboot_arg()))


def tryboot_active() -> bool:
    try:
        return int.from_bytes(Path("/proc/device-tree/chosen/bootloader/tryboot").read_bytes()[:4], "big") == 1
    except (OSError, ValueError):
        return False


def _panel_up(timeout: int = 120) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            req = urllib.request.Request("http://127.0.0.1/api/tls-ping", headers={"Host": "localhost"})
            with urllib.request.urlopen(req, timeout=5):
                return True
        except OSError:
            time.sleep(3)
    return False


def finish():
    """Root, at every boot (ode-update-commit): settle a pending update."""
    p = _json(PENDING)
    if not isinstance(p, dict):
        return
    me = current()
    slot = running_slot()
    ok = (me["version"] == p.get("version") and slot == p.get("slot")
          and p.get("release") in (None, os.uname().release))
    kernel = p.get("kind") == "kernel"
    what = f"The {p.get('kernel')} kernel" if kernel else p.get("version")
    result = {"version": p.get("version"), "from": p.get("from"), "time": int(time.time()),
              "kind": p.get("kind", "update"), "kernel": p.get("kernel")}
    try:
        if ok and p.get("tryboot"):
            # make the new slot the default, but only once the system is really up
            if not _panel_up():
                RESULT.write_text(json.dumps({**result, "ok": False, "message":
                                  f"{what} started but the control panel didn't; going back to "
                                  f"{'the kernel you had' if kernel else p.get('from')}."}), encoding="utf-8")
                PENDING.unlink(missing_ok=True)
                _persist()
                subprocess.run(["reboot"])      # config.txt still names the old slot
                return
            with Mounted("BOOT", None, RUN / "bootpart") as boot:
                _write_atomic(boot / "config.txt", _with_slot((boot / "config.txt").read_text(encoding="utf-8"), slot))
                (boot / "tryboot.txt").unlink(missing_ok=True)
        if ok:
            if p.get("kernel"):
                _write_atomic(KERNEL, json.dumps({"kernel": p["kernel"]}) + "\n")
            RESULT.write_text(json.dumps({**result, "ok": True}), encoding="utf-8")
        else:
            back = "the kernel it had" if kernel else me["version"]
            RESULT.write_text(json.dumps({**result, "ok": False, "message":
                              f"{what} did not start, so the Pi went back to {back}. "
                              f"Nothing was lost; you can try again."}), encoding="utf-8")
            if p.get("tryboot"):
                try:
                    with Mounted("BOOT", None, RUN / "bootpart") as boot:
                        (boot / "tryboot.txt").unlink(missing_ok=True)
                except UpdateError:
                    pass
    except (OSError, UpdateError) as e:
        # config.txt may still name the old slot: keep the note, the next start settles it
        print(f"ode-update-commit: {e}; trying again at the next start", file=sys.stderr)
        return
    PENDING.unlink(missing_ok=True)
    FILE.with_name(FILE.name + ".trial").unlink(missing_ok=True)   # ETA Player hears that it is kept
    _persist()
