"""ODE add-ons: audio players installed from the panel, as signed squashfs modules.

The base image ships ETA only. Every other player (AirPlay, Roon, Lyrion...) is an
add-on: one squashfs per player and board, built by the release from the same binary
packages as the system (scripts/build-addons.sh), and listed with its size and SHA-256
in ode-<board>-addons.json, signed with the update key. docs/ADDONS.md has the design.

On the Pi (svcctl, root):
  install  check the signed list for *this* version, then stream the module onto ODE_DATA
           (addons/<id>-<version>.sqfs), hashing it on the way; only a module whose size
           and SHA-256 match the signed list is kept and recorded in addons/installed.
           Then it's loop-mounted from the card (read-only, no RAM copy) and linked into
           the running system, so the player can be switched on without a restart.
  boot     the initramfs checks every recorded module's SHA-256 again and stacks the ones
           made for the running version as extra read-only lower layers of the root
           overlay (initramfs/addons.sh).
  update   updates.py fetches the new version's modules before it restarts (prefetch);
           at boot, refresh() fetches any that are still missing, and drops modules
           made for versions no longer on the card.
  remove   stop and switch off the player's services, delete its module and record. A
           module stacked at boot stays in the running system until the next restart;
           the panel shows it as removed straight away.

The panel (unprivileged) only reads: progress in RUN/<id>.json, and RUN/removed.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
import urllib.request
from pathlib import Path

try:
    import fcntl
except ImportError:          # Windows, where the tests run
    fcntl = None

import updates

RAM = Path(os.environ.get("ODE_RAM", "/mnt/rpi-ram"))
DATA = RAM / "data"                  # ODE_DATA, read-only while modules are mounted from it
STORE_NAME = "addons"                # addons/<id>-<version>.sqfs and addons/installed on ODE_DATA
MOUNTS = RAM / "addons"              # <id>/: each module's mount; stacked: what the initramfs mounted
RUN = Path(os.environ.get("ODE_ADDONS_RUN", "/run/ode-addons"))
ROOT = Path(os.environ.get("ODE_ADDONS_ROOT", "/"))   # where live installs link the module in
ENDPOINTS = Path(os.environ.get("ODE_ENDPOINTS", "/usr/share/rpi-audio-web/endpoints.json"))
BUILTIN = frozenset({"eta"})         # in every image, never an add-on
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MANIFEST = 64 * 1024
MAX_MODULE = 2 << 30
ACCOUNTS = ("passwd", "group", "shadow", "gshadow")
# a live install copies what is under these (they are saved with the settings and must stay
# real files); everything else (usr, opt...) is linked into the read-only module
COPIED = ("etc", "var", "home", "root")
RUNNING = ("starting", "checking", "downloading", "installing", "removing")


class AddonError(Exception):
    pass


# ------------------------------------------------------------------ small helpers
def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_atomic(path: Path, text: str, mode: int = 0o644):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise AddonError(f"{cmd[0]}: {(r.stderr or r.stdout).strip()[:200]}")


def known_ids() -> list:
    """Add-on ids: every endpoint in endpoints.json but the built-in ones."""
    try:
        eps = json.loads(ENDPOINTS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e["id"] for e in eps if e["id"] not in BUILTIN]


def endpoint(addon_id: str) -> dict:
    eps = json.loads(ENDPOINTS.read_text(encoding="utf-8"))
    return next(e for e in eps if e["id"] == addon_id)


# ------------------------------------------------------------------ progress (read by the panel)
def set_status(addon_id: str, state: str, **extra):
    RUN.mkdir(parents=True, exist_ok=True)
    os.chmod(RUN, 0o755)
    _write_atomic(RUN / f"{addon_id}.json",
                  json.dumps({"state": state, "time": int(time.time()), **extra}))


def get_status(addon_id: str):
    """What the panel shows for one add-on: progress while it runs (or stalled for 10
    minutes: then it's over), and how the last install or removal ended."""
    s = _json(RUN / f"{addon_id}.json")
    if not isinstance(s, dict):
        return None
    if s.get("state") in RUNNING and time.time() - s.get("time", 0) > 600:
        return {**s, "state": "failed", "message": "it stopped without finishing"}
    return s


def removed_ids() -> set:
    """Add-ons removed since this boot whose files are still in the running system."""
    try:
        return set((RUN / "removed").read_text(encoding="utf-8").split())
    except OSError:
        return set()


def _mark_removed(addon_id: str, on: bool):
    ids = removed_ids()
    ids = ids | {addon_id} if on else ids - {addon_id}
    RUN.mkdir(parents=True, exist_ok=True)
    _write_atomic(RUN / "removed", "".join(f"{i}\n" for i in sorted(ids)))


# ------------------------------------------------------------------ the signed list
def catalog_url(version: str) -> str:
    """The add-on list of one release. Modules must match the system they go on, so this
    is the running version's release, not the latest one."""
    me = updates.current()
    override = os.environ.get("ODE_ADDONS_URL")
    if override:
        return f"{override.rstrip('/')}/ode-{me['board']}-addons.json"
    url = (me["url"] or "").rstrip("/")
    if not url or not me["board"]:
        raise AddonError("this system doesn't know where add-ons come from")
    if url.endswith("/latest/download"):
        url = f"{url[:-len('/latest/download')]}/download/{version}"
    return f"{url}/ode-{me['board']}-addons.json"


def parse_catalog(data: bytes, sig: bytes, version: str, board: str) -> dict:
    """Signature first, then the contents: for this board, made for this version."""
    if not updates.verify_signature(data, sig):
        raise AddonError("the add-on list's signature is not valid: not installing anything")
    try:
        m = json.loads(data)
    except ValueError as e:
        raise AddonError("the add-on list is unreadable") from e
    if not isinstance(m, dict) or m.get("format") != 1:
        raise AddonError("the add-on list has an unknown format")
    if m.get("board") != board:
        raise AddonError("the add-on list is for a different board")
    if m.get("base") != version:
        raise AddonError(f"the add-on list is for ODE {m.get('base')}, this is {version}")
    addons = m.get("addons")
    if not isinstance(addons, dict):
        raise AddonError("the add-on list is incomplete")
    for aid, a in addons.items():
        if not (ID_RE.match(aid) and isinstance(a, dict) and isinstance(a.get("size"), int)
                and 0 < a["size"] <= MAX_MODULE and SHA_RE.match(str(a.get("sha256", "")))
                and str(a.get("url", "")).startswith("https://")):
            raise AddonError(f"the add-on list's entry for {aid!r} is incomplete")
    return m


def fetch_catalog(version: str = None) -> dict:
    me = updates.current()
    version = version or me["version"]
    url = catalog_url(version)
    try:
        data = updates._fetch(url, MAX_MANIFEST)
        sig = updates._fetch(url + ".sig", 1024)
    except OSError as e:
        code = getattr(e, "code", None)
        if code == 404:
            raise AddonError(f"no add-ons are published for ODE {version}") from e
        raise AddonError(f"couldn't reach the add-on server ({getattr(e, 'reason', e)})") from e
    except updates.UpdateError as e:
        raise AddonError(str(e)) from e
    return parse_catalog(data, sig, version, me["board"])


# ------------------------------------------------------------------ records on ODE_DATA
# addons/installed, one module per line:  <id> <base version> <sha256> <size> <file>
# (plain words, because the initramfs reads it with the shell)
def read_records(store: Path) -> list:
    out = []
    try:
        lines = (store / "installed").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        w = line.split()
        if len(w) == 5 and ID_RE.match(w[0]) and SHA_RE.match(w[2]) and w[3].isdigit() \
                and "/" not in w[4] and not w[4].startswith("."):
            out.append({"id": w[0], "base": w[1], "sha256": w[2], "size": int(w[3]), "file": w[4]})
    return out


def write_records(store: Path, records: list):
    store.mkdir(parents=True, exist_ok=True)
    text = "".join(f"{r['id']} {r['base']} {r['sha256']} {r['size']} {r['file']}\n" for r in records)
    _write_atomic(store / "installed", text)


def module_name(addon_id: str, version: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._+-]", "_", version)
    return f"{addon_id}-{safe}.sqfs"


class DataRW:
    """ODE_DATA mounted read-write for a moment, then read-only again (it stays mounted
    while modules are loop-mounted from it). Holds rpi-persist's lock, so a settings save
    never remounts it under us."""
    def __init__(self, mp: Path = None):
        self.mp, self.lock, self.was = mp or DATA, None, False

    def __enter__(self) -> Path:
        RAM.mkdir(parents=True, exist_ok=True)
        self.lock = open(RAM / "persist.lock", "a")
        if fcntl:
            fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.was = os.path.ismount(self.mp)
        if self.was:
            _run("mount", "-o", "remount,rw", str(self.mp))
        else:
            self.mp.mkdir(parents=True, exist_ok=True)
            _run("mount", "-t", "ext4", "-o", "rw,noatime", "LABEL=ODE_DATA", str(self.mp))
        return self.mp

    def __exit__(self, *exc):
        try:
            os.sync()
            subprocess.run(["mount", "-o", "remount,ro", str(self.mp)], capture_output=True)
            if not self.was and not _live_mounts():
                subprocess.run(["umount", str(self.mp)], capture_output=True)
        finally:
            self.lock.close()


def _live_mounts() -> list:
    try:
        return [p for p in MOUNTS.iterdir() if p.is_dir() and os.path.ismount(p)]
    except OSError:
        return []


def stacked() -> dict:
    """What the initramfs stacked under the root at this boot: {id: sha256}."""
    out = {}
    try:
        for line in (MOUNTS / "stacked").read_text(encoding="utf-8").splitlines():
            w = line.split()
            if len(w) >= 3:
                out[w[0]] = w[2]
    except OSError:
        pass
    return out


# ------------------------------------------------------------------ download
def download(entry: dict, dest: Path, progress=None):
    """Stream one module to dest.part, checking size and SHA-256 on the way; only a
    matching file becomes dest. A failed or wrong download leaves nothing behind."""
    part = dest.with_name(dest.name + ".part")
    h, n, last = hashlib.sha256(), 0, 0.0
    req = urllib.request.Request(entry["url"], headers={"User-Agent": updates.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as out:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                n += len(chunk)
                if n > entry["size"]:
                    raise AddonError("the module is larger than the signed list says")
                h.update(chunk)
                out.write(chunk)
                if progress and time.monotonic() - last > 1:
                    progress(n, entry["size"])
                    last = time.monotonic()
            out.flush()
            os.fsync(out.fileno())
    except OSError as e:
        part.unlink(missing_ok=True)
        raise AddonError(f"download failed ({getattr(e, 'reason', e)})") from e
    except AddonError:
        part.unlink(missing_ok=True)
        raise
    if n != entry["size"] or h.hexdigest() != entry["sha256"]:
        part.unlink(missing_ok=True)
        raise AddonError("the module's checksum does not match the signed list; nothing was installed")
    os.replace(part, dest)


def file_ok(path: Path, rec: dict) -> bool:
    """A module already on the card, checked again before it's used."""
    try:
        if path.stat().st_size != rec["size"]:
            return False
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest() == rec["sha256"]
    except OSError:
        return False


def fetch_module(addon_id: str, entry: dict, version: str, store: Path, progress=None) -> dict:
    """Download into the store (ODE_DATA mounted rw) and record it. Returns the record."""
    store.mkdir(parents=True, exist_ok=True)
    name = module_name(addon_id, version)
    have = shutil.disk_usage(store).free
    if have < entry["size"] + (16 << 20):
        raise AddonError(f"not enough room on the card ({have >> 20} MB free, "
                         f"{entry['size'] >> 20} MB needed)")
    download(entry, store / name, progress)
    rec = {"id": addon_id, "base": version, "sha256": entry["sha256"], "size": entry["size"], "file": name}
    records = [r for r in read_records(store) if not (r["id"] == addon_id and r["base"] == version)]
    write_records(store, records + [rec])
    return rec


# ------------------------------------------------------------------ live install: link it in
def _merge_accounts(have: str, new: str, members_field: int) -> str:
    """The initramfs's merge (init: the passwd loop), for files already in use: add the
    entries only `new` has, and, for groups, the members only `new` has."""
    lines, order = {}, []
    for line in have.splitlines():
        if line:
            name = line.split(":", 1)[0]
            if name not in lines:
                order.append(name)
            lines[name] = line
    for line in new.splitlines():
        if not line:
            continue
        f = line.split(":")
        if f[0] not in lines:
            lines[f[0]] = line
            order.append(f[0])
        elif members_field and len(f) > members_field and f[members_field]:
            cur = lines[f[0]].split(":")
            if len(cur) <= members_field:
                continue
            mem = [m for m in cur[members_field].split(",") if m]
            mem += [m for m in f[members_field].split(",") if m and m not in mem]
            cur[members_field] = ",".join(mem)
            lines[f[0]] = ":".join(cur)
    return "".join(lines[n] + "\n" for n in order)


def merge_accounts(module: Path, root: Path) -> bool:
    changed = False
    for name in ACCOUNTS:
        src, dst = module / "etc" / name, root / "etc" / name
        if not src.is_file() or not dst.is_file():
            continue
        old = dst.read_text(encoding="utf-8")
        new = _merge_accounts(old, src.read_text(encoding="utf-8"),
                              3 if name in ("group", "gshadow") else 0)
        if new != old:
            st = dst.stat()
            tmp = dst.with_name(dst.name + "+")
            tmp.write_text(new, encoding="utf-8")
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            if hasattr(os, "chown"):
                os.chown(tmp, st.st_uid, st.st_gid)
            os.replace(tmp, dst)
            changed = True
    return changed


def _copy_meta(src: Path, dst: Path):
    st = os.lstat(src)
    if hasattr(os, "lchown"):
        try:
            os.lchown(dst, st.st_uid, st.st_gid)
        except OSError:
            pass
    if not stat.S_ISLNK(st.st_mode):
        os.chmod(dst, stat.S_IMODE(st.st_mode))


def _link(target, path: Path, is_dir: bool = False):
    os.symlink(target, path, target_is_directory=is_dir)


def _unlink(path: Path):
    if path.is_symlink():
        path.unlink()


def activate(module: Path, root: Path = None) -> list:
    """Make a mounted module's files appear in the running system, without a restart.

    Paths the system already has are left alone. Under etc, var, home and root (kept with
    the settings) new files are copied and new directories made; anywhere else a path the
    system lacks becomes a symlink into the module, a whole directory at a time where it
    can. Returns what was made as [kind, path] ("dir", "copy", "link"), in order, for
    deactivate(). At the next boot the module is a lower layer of the root instead: the
    links (outside the saved paths) vanish with the RAM, and the initramfs drops copies
    that are the same as the module's files."""
    root = root or ROOT
    made = []
    accounts = {f"etc/{a}" for a in ACCOUNTS}

    def walk(rel: str):
        for entry in sorted(os.scandir(module / rel if rel else module), key=lambda e: e.name):
            r = f"{rel}/{entry.name}" if rel else entry.name
            s, d = module / r, root / r
            if r in accounts:
                continue                                     # merged, not copied
            is_dir = entry.is_dir(follow_symlinks=False)
            if os.path.lexists(d):
                if is_dir and d.is_dir():
                    walk(r)                                  # both have it: look inside
                continue                                     # the system's own file wins
            if r.split("/", 1)[0] in COPIED:
                if is_dir:
                    d.mkdir()
                    _copy_meta(s, d)
                    made.append(["dir", r])
                    walk(r)
                elif entry.is_symlink():
                    _link(os.readlink(s), d)
                    made.append(["link", r])
                elif entry.is_file(follow_symlinks=False):
                    shutil.copy2(s, d, follow_symlinks=False)
                    _copy_meta(s, d)
                    made.append(["copy", r])
            elif entry.is_symlink():
                _link(os.readlink(s), d)                     # the same link, the same target
                made.append(["link", r])
            else:
                _link(str(s), d, is_dir)                     # into the module
                made.append(["link", r])

    walk("")
    return made


def deactivate(made: list, module: Path, root: Path = None):
    """Undo activate(): links and copies go, unless a copy was changed since (a setting the
    user edited stays); directories go once empty."""
    root = root or ROOT
    for kind, rel in reversed(made):
        d, s = root / rel, module / rel
        try:
            if kind == "link":
                _unlink(d)
            elif kind == "dir":
                d.rmdir()
            elif kind == "copy" and d.is_file() and not d.is_symlink():
                if s.is_file() and s.read_bytes() == d.read_bytes():
                    d.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ the root-side jobs
class Services:
    """OpenRC, through svcctl's functions (passed in, so tests can fake them)."""
    def __init__(self, stop=None, disable=None, ldconfig=None):
        self.stop = stop or (lambda svc: subprocess.run(["rc-service", svc, "stop"], capture_output=True))
        self.disable = disable or (lambda svc: subprocess.run(["rc-update", "del", svc, "default"],
                                                              capture_output=True))
        self.ldconfig = ldconfig or (lambda: subprocess.run(["ldconfig"], capture_output=True))


def _lock(name: str):
    RUN.mkdir(parents=True, exist_ok=True)
    f = open(RUN / f"{name}.lock", "w")
    if fcntl:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return None
    return f


def _mount(file: Path, mp: Path):
    mp.mkdir(parents=True, exist_ok=True)
    if not os.path.ismount(mp):
        _run("mount", "-t", "squashfs", "-o", "loop,ro,nodev", str(file), str(mp))


def _bring_in(addon_id: str, rec: dict, services: Services):
    """A recorded module into the running system: stacked at boot already, or mounted
    from the card and linked in."""
    if addon_id in stacked() and addon_id not in removed_ids():
        return
    mp = MOUNTS / addon_id
    live = MOUNTS / f"{addon_id}.live"
    if os.path.ismount(mp):                    # an older live install: out with it first
        made = _json(live) or []
        deactivate(made, mp)
        subprocess.run(["umount", str(mp)], capture_output=True)
    if addon_id in stacked():
        # removed earlier in this boot, back now: its files never left the system
        _mark_removed(addon_id, False)
        return
    _mount(DATA / STORE_NAME / rec["file"], mp)
    made = activate(mp)
    _write_atomic(live, json.dumps(made))
    merge_accounts(mp, ROOT)
    services.ldconfig()


def install(addon_id: str, services: Services = None, persist=None):
    """Root, detached (svcctl addon-run). Progress in RUN/<id>.json."""
    services = services or Services()
    lock = _lock("job")
    if lock is None:
        set_status(addon_id, "failed", message="another add-on is being installed or removed; try again in a moment")
        return
    try:
        _install(addon_id, services)
        if persist:
            persist()
    except Exception as e:   # noqa: BLE001  whatever it was, say so on the page
        set_status(addon_id, "failed", message=str(e) if isinstance(e, AddonError) else f"{type(e).__name__}: {e}")
    finally:
        lock.close()


def _install(addon_id: str, services: Services):
    if addon_id not in known_ids():
        raise AddonError("not an add-on")
    set_status(addon_id, "checking")
    version = updates.current()["version"]
    catalog = fetch_catalog(version)
    entry = catalog["addons"].get(addon_id)
    if entry is None:
        raise AddonError(f"this add-on isn't published for ODE {version} on this board")
    with DataRW() as data:
        store = data / STORE_NAME
        rec = next((r for r in read_records(store) if r["id"] == addon_id and r["base"] == version
                    and r["sha256"] == entry["sha256"] and file_ok(store / r["file"], r)), None)
        if rec is None:
            set_status(addon_id, "downloading", done=0, total=entry["size"])
            rec = fetch_module(addon_id, entry, version, store,
                               lambda done, total: set_status(addon_id, "downloading", done=done, total=total))
        set_status(addon_id, "installing")
        _bring_in(addon_id, rec, services)   # mounted before ODE_DATA goes read-only again
    _mark_removed(addon_id, False)
    set_status(addon_id, "installed", version=version)


def remove(addon_id: str, services: Services = None, persist=None):
    services = services or Services()
    lock = _lock("job")
    if lock is None:
        set_status(addon_id, "failed", message="another add-on is being installed or removed; try again in a moment")
        return
    try:
        _remove(addon_id, services)
        if persist:
            persist()
    except Exception as e:   # noqa: BLE001
        set_status(addon_id, "failed", message=str(e) if isinstance(e, AddonError) else f"{type(e).__name__}: {e}")
    finally:
        lock.close()


def _remove(addon_id: str, services: Services):
    if addon_id not in known_ids():
        raise AddonError("not an add-on")
    set_status(addon_id, "removing")
    for svc in endpoint(addon_id)["services"]:
        services.stop(svc)
        services.disable(svc)
    mp, live = MOUNTS / addon_id, MOUNTS / f"{addon_id}.live"
    if os.path.ismount(mp) and addon_id not in stacked():
        deactivate(_json(live) or [], mp)
        subprocess.run(["umount", str(mp)], capture_output=True)
        live.unlink(missing_ok=True)
    with DataRW() as data:
        store = data / STORE_NAME
        records = read_records(store)
        for r in records:
            if r["id"] == addon_id:
                (store / r["file"]).unlink(missing_ok=True)
        write_records(store, [r for r in records if r["id"] != addon_id])
    if addon_id in stacked():
        _mark_removed(addon_id, True)        # gone from the panel now, from the system at restart
    set_status(addon_id, "removed")


# ------------------------------------------------------------------ across updates
def prefetch(version: str, progress=None) -> list:
    """Before restarting into `version` (updates.py): fetch that version's module for
    every add-on installed here, so they are stacked on its first boot. Best effort:
    what can't be fetched now, refresh() fetches after the restart."""
    with DataRW() as data:
        store = data / STORE_NAME
        records = read_records(store)
        want = sorted({r["id"] for r in records} - {r["id"] for r in records if r["base"] == version})
        if not want:
            return []
        catalog = fetch_catalog(version)
        got = []
        for aid in want:
            entry = catalog["addons"].get(aid)
            if entry is None:
                continue
            try:
                fetch_module(aid, entry, version, store, progress)
                got.append(aid)
            except AddonError:
                continue
        return got


def refresh(services: Services = None, persist=None, tries: int = 10, wait: int = 60):
    """At boot (ode-addons): add-ons whose module is for another version (an update came
    without them, or a check failed) are fetched for this one and brought in; modules for
    versions that are no longer on the card are deleted."""
    services = services or Services()
    version = updates.current()["version"]
    if not (MOUNTS / "stacked").exists():   # the initramfs found no add-ons on the card
        return
    try:
        with DataRW() as data:
            records = read_records(data / STORE_NAME)
    except AddonError:
        return
    on = stacked()
    need = sorted({r["id"] for r in records if r["id"] in known_ids()
                   and not any(x["id"] == r["id"] and x["base"] == version and on.get(r["id"]) == x["sha256"]
                               for x in records)})
    for attempt in range(tries):
        if not need:
            break
        try:
            catalog = fetch_catalog(version)
        except AddonError:
            time.sleep(wait)                 # the network may not be up yet
            continue
        for aid in list(need):
            entry = catalog["addons"].get(aid)
            if entry is None:
                set_status(aid, "failed", message=f"not published for ODE {version}; it stays off")
                need.remove(aid)
                continue
            lock = _lock("job")
            if lock is None:
                continue
            try:
                _install(aid, services)
                need.remove(aid)
            except Exception as e:   # noqa: BLE001
                set_status(aid, "failed", message=str(e))
            finally:
                lock.close()
        if need:
            time.sleep(wait)
    _cleanup(version)
    if persist:
        persist()


def _cleanup(version: str):
    """Delete modules made for other versions, once this version has its own (and no
    update is waiting to be settled: going back would need the old ones)."""
    if updates.PENDING.exists():
        return
    try:
        with DataRW() as data:
            store = data / STORE_NAME
            records = read_records(store)
            current_ids = {r["id"] for r in records if r["base"] == version}
            keep = [r for r in records if r["base"] == version or r["id"] not in current_ids]
            if len(keep) == len(records):
                return
            for r in records:
                if r not in keep:
                    (store / r["file"]).unlink(missing_ok=True)
            write_records(store, keep)
    except AddonError:
        pass
