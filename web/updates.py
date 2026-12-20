"""ODE updates: check for a new release, and install one safely.

A release publishes, per board, a manifest (ode-<board>-update.json) signed with the
project's Ed25519 key (.sig), and the files it lists with their size and SHA-256:
root.sqfs (the system) and boot.tar (firmware, kernel, initramfs, device trees).

Checking (the panel, unprivileged): download the manifest and its signature, verify
the signature against the key built into this system, and compare versions. Nothing
is trusted before the signature checks out.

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
"""
import ctypes
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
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
RAM = Path("/mnt/rpi-ram")
PERSIST = "/usr/sbin/rpi-persist"
TRYBOOT_BOARDS = ("rpi4", "rpi5")
MAX_MANIFEST = 64 * 1024
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
USER_AGENT = "ODE-updater"


class UpdateError(Exception):
    pass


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
    return {"check": s.get("check", True) if isinstance(s, dict) else True}


def write_settings(data) -> dict:
    """Root (svcctl). Only known keys, only booleans."""
    if not isinstance(data, dict) or not isinstance(data.get("check"), bool):
        raise UpdateError('send {"check": true|false}')
    clean = {"check": data["check"]}
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean) + "\n", encoding="utf-8")
    os.replace(tmp, SETTINGS)
    return clean


# ------------------------------------------------------------------ checking
def parse_version(v: str):
    m = VERSION_RE.match(v or "")
    return tuple(int(x) for x in m.groups()) if m else None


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


def fetch_manifest() -> dict:
    """The newest release's manifest for this board, only if its signature is good."""
    me = current()
    if not me["url"] or not me["board"]:
        raise UpdateError("this system doesn't know where updates come from")
    base = f"{me['url'].rstrip('/')}/ode-{me['board']}-update.json"
    try:
        data = _fetch(base, MAX_MANIFEST)
        sig = _fetch(base + ".sig", 1024)
    except OSError as e:   # URLError, HTTPError, timeouts
        raise UpdateError(f"couldn't reach the update server ({getattr(e, 'reason', e)})") from e
    if not verify_signature(data, sig):
        raise UpdateError("the update's signature is not valid: not installing it")
    try:
        m = json.loads(data)
    except ValueError as e:
        raise UpdateError("the update manifest is unreadable") from e
    if not isinstance(m, dict) or m.get("format") != 1 or m.get("board") != me["board"]:
        raise UpdateError("the update is for a different board")
    files = m.get("files")
    if not isinstance(files, dict) or set(files) != {"root.sqfs", "boot.tar"}:
        raise UpdateError("the update manifest lists unexpected files")
    for f in files.values():
        if not (isinstance(f, dict) and isinstance(f.get("size"), int) and f["size"] > 0
                and re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", "")))
                and str(f.get("url", "")).startswith("https://")):
            raise UpdateError("the update manifest is incomplete")
    if parse_version(m.get("version", "")) is None:
        raise UpdateError("the update has no version number")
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


def _download(f: dict, dest: Path, label: str, done_before: int, total: int):
    """Stream one file to dest, checking its size and SHA-256 on the way."""
    part = dest.with_name(dest.name + ".part")
    h, n, last = hashlib.sha256(), 0, 0.0
    req = urllib.request.Request(f["url"], headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as out:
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
        raise UpdateError(f"{label}: checksum does not match the signed manifest; nothing was changed")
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


def _persist():
    if os.path.exists(PERSIST):
        subprocess.run([PERSIST, "save"], capture_output=True, timeout=120)


def install():
    """Root, run detached by svcctl. Progress goes to STATUS."""
    RUN.mkdir(parents=True, exist_ok=True)
    lock = open(RUN / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return   # one is already running
    try:
        _install()
    except Exception as e:   # noqa: BLE001  whatever it was, say so on the page
        _status("failed", message=str(e) if isinstance(e, UpdateError) else f"{type(e).__name__}: {e}")


def _install():
    _status("checking")
    me = current()
    m = fetch_manifest()
    if not is_newer(m["version"], me["version"]):
        raise UpdateError(f"{me['version']} is already the newest version")
    files = m["files"]
    total = files["root.sqfs"]["size"] + files["boot.tar"]["size"]
    old, new = running_slot(), "b" if running_slot() == "a" else "a"

    # 1. the boot files into RAM first (small), checked
    stage = RUN / "boot"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    _download(files["boot.tar"], RUN / "boot.tar", "boot files", 0, total)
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
        if free < files["root.sqfs"]["size"] + (16 << 20):
            raise UpdateError(f"not enough room on the card's system partition "
                              f"({free >> 20} MB free, {files['root.sqfs']['size'] >> 20} MB needed)")
        _download(files["root.sqfs"], slot_dir / "root.sqfs", "system", files["boot.tar"]["size"], total)
        (slot_dir / "root.sqfs.sha256").write_text(f"{files['root.sqfs']['sha256']}  root.sqfs\n")
        os.sync()

    # 3. the boot files into the free slot on BOOT; the running slot is left alone
    _status("writing")
    import perfsettings   # noqa: PLC0415  (next to this file) keep the core settings
    with Mounted("BOOT", None, RUN / "bootpart") as boot:
        target = boot / new
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(stage / "a", target)
        cmdline = (target / "cmdline.txt").read_text(encoding="utf-8")
        cmdline = re.sub(r"\bode\.slot=\S+", f"ode.slot={new}", cmdline)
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

    # 3b. the add-ons installed here, made for the new version, so its first boot has them
    #     (addons.py; best effort: the new system fetches what's missing by itself)
    try:
        import addons   # noqa: PLC0415
        addons.prefetch(m["version"])
    except Exception:   # noqa: BLE001
        pass

    # 4. remember what we're doing (saved with the settings), then restart into it
    PENDING.write_text(json.dumps({"version": m["version"], "from": me["version"], "slot": new,
                                   "old_slot": old, "tryboot": tryboot, "time": int(time.time())}),
                       encoding="utf-8")
    RESULT.unlink(missing_ok=True)
    _persist()
    _status("restarting", version=m["version"])
    time.sleep(2)
    if tryboot:
        (RUN / "tryboot").write_text("1")   # ode-update-commit's stop() restarts with it
    subprocess.Popen(["reboot"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def reboot_tryboot():
    """The very end of shutdown: restart once into tryboot.txt. The Raspberry Pi
    firmware driver sets the tryboot flag when the restart command contains 'tryboot'."""
    os.sync()
    libc = ctypes.CDLL(None, use_errno=True)
    # reboot(LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART2, arg); aarch64 nr 142
    libc.syscall(142, 0xfee1dead, 672274793, 0xA1B2C3D4, ctypes.c_char_p(b"0 tryboot"))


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
    ok = me["version"] == p.get("version") and slot == p.get("slot")
    result = {"version": p.get("version"), "from": p.get("from"), "time": int(time.time())}
    try:
        if ok and p.get("tryboot"):
            # make the new slot the default, but only once the system is really up
            if not _panel_up():
                RESULT.write_text(json.dumps({**result, "ok": False, "message":
                                  f"{p.get('version')} started but its control panel didn't; "
                                  f"going back to {p.get('from')}."}), encoding="utf-8")
                PENDING.unlink(missing_ok=True)
                _persist()
                subprocess.run(["reboot"])      # config.txt still names the old slot
                return
            with Mounted("BOOT", None, RUN / "bootpart") as boot:
                _write_atomic(boot / "config.txt", _with_slot((boot / "config.txt").read_text(encoding="utf-8"), slot))
                (boot / "tryboot.txt").unlink(missing_ok=True)
        if ok:
            RESULT.write_text(json.dumps({**result, "ok": True}), encoding="utf-8")
        else:
            RESULT.write_text(json.dumps({**result, "ok": False, "message":
                              f"{p.get('version')} did not start, so the Pi went back to "
                              f"{me['version']}. Nothing was lost; you can try again."}), encoding="utf-8")
            if p.get("tryboot"):
                try:
                    with Mounted("BOOT", None, RUN / "bootpart") as boot:
                        (boot / "tryboot.txt").unlink(missing_ok=True)
                except UpdateError:
                    pass
    finally:
        PENDING.unlink(missing_ok=True)
        _persist()
