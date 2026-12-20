#!/bin/bash
# Lean root (docs/LEAN.md): scripts/build.d/lean.sh runs it in the chroot after
# configure.sh and after the add-on modules are built, on the root that becomes root.sqfs
# (which the Pi copies whole into RAM at boot). The stage-1 snapshot is untouched.
#
# With LEAN_ROOT=1 it makes that root runtime-only:
#  - keeps the packages the base needs to run: the base set (@rpi4-audio), @ode-lean-runtime
#    (tools the panel, updates and rpi-persist call), Gentoo's @system without its
#    toolchain and package manager, every acct-user/acct-group (accounts only), the
#    owners of every service in a runlevel and of the commands below, what the add-on
#    modules need from the system (their binary packages' run-time dependencies that the
#    root has: a module only holds what the root lacked), and everything those need at
#    run time (RDEPEND/PDEPEND, as installed). Everything else goes:
#    compilers, headers, Perl, Portage and the build tools (the add-on players never
#    were in the base: packages.d/addon-sets.sh unmerges them after building them).
#  - of GCC keeps only the run-time libraries (libstdc++, libgcc_s, libatomic, libgomp);
#  - drops man/info/doc pages, headers, static libraries, translations but English,
#    Python's tests and optimised (-O/-OO) bytecode, the udev hardware database and rare
#    terminal descriptions;
#  - writes the base's package list to /usr/share/rpi-audio/base-packages;
#  - then checks that every program and library still finds its libraries, that the
#    tools below still run and that the control panel's Python modules load: anything
#    newly broken stops the build.
set -euo pipefail
source /etc/profile

log() { printf '\n\033[1;34m--> %s\033[0m\n' "$*"; }
LEAN_ROOT=${LEAN_ROOT:-1}
[ "$LEAN_ROOT" = 1 ] || { echo "LEAN_ROOT=$LEAN_ROOT: the root keeps everything"; exit 0; }
WORKDIR=/var/tmp/ode-lean
SHARE=/usr/share/rpi-audio
rm -rf "$WORKDIR"
mkdir -p "$WORKDIR" "$SHARE"

# what root.sqfs would hold (build.sh's mksquashfs leaves these out)
rootsize() {
	python3 - <<'PYEOF'
import os
skip = {"/boot", "/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/usr/src",
        "/var/cache/binpkgs", "/var/cache/distfiles"}
total = files = 0
stack = ["/"]
while stack:
    d = stack.pop()
    try:
        it = os.scandir(d)
    except OSError:
        continue
    with it:
        for e in it:
            if e.path in skip:
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                else:
                    total += e.stat(follow_symlinks=False).st_size
                    files += 1
            except OSError:
                pass
print(f"{total / 1048576:.0f} MB in {files} files")
PYEOF
}

# programs and libraries whose libraries are missing (ldd), one "file: lib" per line
missing_libs() {
	{ find /bin /sbin /usr/bin /usr/sbin /usr/libexec /usr/lib64 /lib64 /usr/lib/eta \
		/usr/lib/rpi-audio-web -xdev -type f \( -perm -u+x -o -name '*.so*' \) 2>/dev/null || true; } |
	while read -r f; do
		head -c4 "$f" 2>/dev/null | grep -q 'ELF' || continue
		{ ldd "$f" 2>/dev/null || true; } | awk -v f="$f" '/not found/ { print f ": " $1 }'
	done | sort -u
}

# tools the control panel (svcctl, updates.py, tlscerts.py), rpi-persist, eta-config, the
# init scripts and ETA's own scripts call: their packages stay, and they must still run
TOOLS="sh bash busybox openssl tar zstd xz gzip bzip2 sha256sum findfs sfdisk e2fsck resize2fs
	mount umount hostname rc-service rc-update openrc reboot sudo ip awk sed grep find stat
	cut sort head tail tr wc date sync cp mv id getent usermod useradd groupadd chpasswd
	passwd chage chrt taskset modprobe depmod udevadm aplay amixer alsactl btop htop nano
	less python3 ssh-keygen sshd dhcpcd wpa_supplicant chronyd avahi-daemon dbus-daemon
	ping eta-rx eta-setup agetty login"
TOOLS_FOUND=$(for t in $TOOLS; do if command -v "$t" >/dev/null 2>&1; then printf "%s " "$t"; fi; done)
TOOL_PATHS=$(for t in $TOOLS_FOUND; do command -v "$t"; done | sort -u)

log "Root before: $(rootsize)"
missing_libs > "$WORKDIR/missing-before"

log "Working out the base system"
TOOL_PATHS=$TOOL_PATHS WORKDIR=$WORKDIR SHARE=$SHARE python3 - <<'PYEOF'
import os, re, shutil, sys
import portage
from portage.dep import Atom, use_reduce
from portage._sets import load_default_config

root = portage.root
settings = portage.settings
vardb = portage.db[root]["vartree"].dbapi
setconfig = load_default_config(settings, portage.db[root])
WORKDIR, SHARE = os.environ["WORKDIR"], os.environ["SHARE"]

def warn(msg):
    print(f"  WARNING: {msg}", file=sys.stderr)

installed = set(vardb.cpv_all())
cp_of = {cpv: portage.cpv_getkey(cpv) for cpv in installed}

def set_atoms(name):
    try:
        return setconfig.getSetAtoms(name)
    except Exception as e:  # a missing or broken set
        warn(f"set @{name}: {e}")
        return set()

def match(atom):
    try:
        return vardb.match(Atom(str(atom), allow_repo=True))
    except Exception:
        return []

# @system's toolchain, package manager and build helpers: not roots of the base (they
# stay only if something the base runs needs them)
BUILD_ONLY = {
    "sys-devel/binutils", "dev-build/make", "sys-devel/gnuconfig", "sys-devel/patch",
    "net-misc/rsync", "net-misc/wget", "sec-keys/openpgp-keys-gentoo-release",
    "virtual/package-manager", "sys-apps/portage", "virtual/os-headers",
    "sys-kernel/linux-headers", "virtual/man", "sys-apps/man-pages", "sys-apps/man-db",
    "sys-apps/file", "sys-apps/diffutils", "app-admin/eselect",
}
# GCC: only its run-time libraries stay (C++ programs such as btop need libstdc++); its
# own dependencies (gmp, mpfr, binutils...) aren't followed
GCC = "sys-devel/gcc"
GCC_RUNTIME = re.compile(r"/lib(stdc\+\+|gcc_s|atomic|gomp)\.so(\.[0-9]+)*$")

def deps(cpv):
    rdep, pdep, use, eapi = vardb.aux_get(cpv, ["RDEPEND", "PDEPEND", "USE", "EAPI"])
    useflags = frozenset(use.split())
    trees = []
    for s in (rdep, pdep):
        if s.strip():
            try:
                trees.append(use_reduce(s, uselist=useflags, opconvert=True, eapi=eapi or None))
            except Exception as e:
                warn(f"{cpv}: can't read its dependencies ({e})")
    return trees

def resolve(node, out):
    """Add the installed packages that satisfy node to out; False if nothing does."""
    if isinstance(node, str):
        if node.startswith("!"):
            return True
        m = match(node)
        out.update(m)
        return bool(m)
    if node and node[0] == "||":
        for alt in node[1:]:   # the first alternative that is installed
            tmp = set()
            if resolve(alt, tmp):
                out.update(tmp)
                return True
        return False
    ok = True
    for n in node:
        ok = resolve(n, out) and ok
    return ok

def closure(seeds):
    seen, todo = set(), [c for c in seeds if cp_of.get(c) != GCC]
    while todo:
        cpv = todo.pop()
        if cpv in seen:
            continue
        seen.add(cpv)
        found = set()
        for t in deps(cpv):
            resolve(t, found)
        todo.extend(c for c in found if c not in seen and cp_of.get(c) != GCC)
    return seen

# ---- the base system
roots = set()
for name in ("rpi4-audio", "ode-lean-runtime"):
    for a in set_atoms(name):
        m = match(a)
        if not m:
            warn(f"base package not installed: {a}")
        roots.update(m)
system = set_atoms("system")
if not system:
    sys.exit("lean-root: Gentoo's @system is empty (no profile?): not trimming blind")
for a in system:
    if a.cp not in BUILD_ONLY and a.cp != GCC:
        roots.update(match(a))
roots.update(c for c in installed if cp_of[c].split("/")[0] in ("acct-user", "acct-group"))

# owners of what runs: services in a runlevel, /sbin/init, the tools
paths = [p for p in os.environ.get("TOOL_PATHS", "").split() if p]
paths += ["/sbin/init", "/bin/sh", "/sbin/openrc-run", "/sbin/agetty"]
for rl in ("sysinit", "boot", "default", "shutdown"):
    d = f"/etc/runlevels/{rl}"
    if os.path.isdir(d):
        paths += [f"/etc/init.d/{n}" for n in os.listdir(d)]
real = sorted({os.path.realpath(p) for p in paths if os.path.lexists(p)} | set(paths))
try:
    for dblink, _path in vardb._owners.iter_owners(real):
        roots.add(dblink.mycpv)
except Exception as e:
    warn(f"couldn't look up file owners ({e})")

# ---- what the add-ons need from the system. A module holds only what the stage-1 root
# lacked (build-addons.sh left out the root's own files), so whatever an add-on's
# packages need at run time that the root has must stay in the base. Followed through
# the add-ons' binary packages (from stage 1, in /var/cache/binpkgs).
def addon_needs():
    try:
        bt = portage.db[root]["bintree"]
        bt.populate()
        bdb = bt.dbapi
    except Exception as e:
        warn(f"no binary packages to read the add-ons' needs from ({e})")
        return set()
    names = []
    try:
        names = re.findall(r"^@(ode-addon-[a-z0-9-]+)", open("/etc/portage/sets/ode-addons").read(), re.M)
    except OSError:
        pass
    todo = [str(a) for n in names for a in set_atoms(n)]
    need, seen = set(), set()
    def ok(a):
        try:
            return bool(match(a) or bdb.match(Atom(a, allow_repo=True)))
        except Exception:
            return False
    def flat(node, out):
        if isinstance(node, str):
            if not node.startswith("!"):
                out.append(node)
            return
        if node and node[0] == "||":
            for alt in node[1:]:
                tmp = []
                flat(alt, tmp)
                if all(ok(a) for a in tmp):
                    out.extend(tmp)
                    return
            return
        for n in node:
            flat(n, out)
    while todo:
        a = todo.pop()
        m = match(a)
        if m:
            need.update(m)
            continue
        try:
            bm = bdb.match(Atom(a, allow_repo=True))
        except Exception:
            bm = []
        if not bm or bm[-1] in seen:
            continue
        seen.add(bm[-1])
        rdep, pdep, use, eapi = bdb.aux_get(bm[-1], ["RDEPEND", "PDEPEND", "USE", "EAPI"])
        for d in (rdep, pdep):
            if d.strip():
                try:
                    flat(use_reduce(d, uselist=frozenset(use.split()), opconvert=True, eapi=eapi or None), todo)
                except Exception as e:
                    warn(f"{bm[-1]}: can't read its dependencies ({e})")
    return {c for c in need if cp_of.get(c) != GCC}

for_addons = addon_needs()
base = closure(roots)
extra = sorted(for_addons - base)
base |= closure(for_addons)
if extra:
    print("  kept for the add-ons:", " ".join(extra))
gcc_pkgs = {c for c in installed if cp_of[c] == GCC}
with open(f"{SHARE}/base-packages", "w") as f:
    f.write("# ODE base system: the packages its root holds (GCC: run-time libraries only)\n")
    f.write("".join(c + "\n" for c in sorted(base | gcc_pkgs)))

# ---- file ownership, by the path's real location (merged /usr: /bin is /usr/bin)
def norm(p):
    d, b = os.path.split(p)
    return os.path.join(os.path.realpath(d), b)

def contents(cpv):
    cat, pf = portage.catsplit(cpv)
    dbl = portage.dblink(cat, pf, myroot=root, settings=settings, vartree=portage.db[root]["vartree"])
    return dbl.getcontents() or {}

kept = set()
for cpv in base:
    kept.update(norm(p) for p in contents(cpv))
for cpv in gcc_pkgs:
    kept.update(norm(p) for p, e in contents(cpv).items() if e[0] != "dir" and GCC_RUNTIME.search(p))

removed = sorted(installed - base - gcc_pkgs)
gone_files, gone_dirs = set(), set()
for cpv in removed + sorted(gcc_pkgs):
    for p, e in contents(cpv).items():
        n = norm(p)
        if n not in kept:
            (gone_dirs if e[0] == "dir" else gone_files).add(n)
with open(f"{WORKDIR}/removed-packages", "w") as f:
    f.write("".join(c + "\n" for c in removed))
print(f"  base: {len(base)} packages (+ GCC's run-time libraries); "
      f"leaving out {len(removed)} packages, {len(gone_files)} files")
print("  left out:", " ".join(removed))

# nothing from Portage is used after this point
for n in sorted(gone_files):
    try:
        if os.path.isdir(n) and not os.path.islink(n):
            shutil.rmtree(n)
        else:
            os.unlink(n)
    except FileNotFoundError:
        pass
for d in sorted(gone_dirs, key=lambda x: -x.count("/")):
    try:
        os.rmdir(d)
    except OSError:
        pass
PYEOF

log "Trimming files the base doesn't run"
{
	shopt -s nullglob
	# documentation, headers, static libraries, build-system metadata
	rm -rf /usr/share/man /usr/share/info /usr/share/doc /usr/share/gtk-doc /usr/share/help \
		/usr/include /usr/lib64/pkgconfig /usr/share/pkgconfig /usr/lib64/cmake /usr/share/cmake* \
		/usr/share/aclocal /usr/share/gettext /usr/share/i18n /usr/share/vala /usr/share/gir-1.0 \
		/usr/share/sgml /usr/share/xml/docbook /usr/share/zsh /usr/share/fish
	find /usr/lib64 /lib64 /usr/lib -xdev -type f \( -name '*.a' -o -name '*.la' \) -delete || true
	# translations: English only
	for d in /usr/share/locale/*/; do
		case ${d%/} in */en|*/en_US|*/en_GB) ;; *) rm -rf "$d" ;; esac
	done
	# Python: no test suite, IDLE, Tk, turtle demos, bundled pip (venvs here have their
	# own), static libpython; bytecode only for the default optimisation level
	for py in /usr/lib/python3.*; do
		rm -rf "$py"/test "$py"/idlelib "$py"/tkinter "$py"/turtledemo "$py"/ensurepip \
			"$py"/lib2to3 "$py"/config-*
	done
	rm -rf /usr/lib/python/ensurepip
	for py in /usr/lib/python3*; do find "$py" -xdev -name '*.opt-[12].pyc' -delete || true; done
	# udev's hardware database: names for USB/PCI ids, unused by an audio endpoint
	rm -rf /usr/lib/udev/hwdb.d /usr/lib/udev/hwdb.bin /etc/udev/hwdb.bin
	# terminal descriptions: the consoles, xterm-likes, screen/tmux and the common macOS
	# and Linux terminal apps (ssh sends the client's TERM)
	if [ -d /usr/share/terminfo ]; then
		find /usr/share/terminfo -xdev \( -type f -o -type l \) ! \( -name 'ansi*' -o -name 'dumb' \
			-o -name 'linux*' -o -name 'vt1*' -o -name 'vt2*' -o -name 'xterm*' -o -name 'screen*' \
			-o -name 'tmux*' -o -name 'rxvt*' -o -name 'putty*' -o -name 'alacritty*' -o -name 'kitty*' \
			-o -name 'foot*' -o -name 'wezterm*' -o -name 'st-*' -o -name 'st' -o -name 'konsole*' \
			-o -name 'gnome*' -o -name 'vte*' -o -name 'iTerm*' -o -name 'nsterm*' \) -delete || true
		find /usr/share/terminfo -xdev -mindepth 1 -type d -empty -delete || true
	fi
	# Portage is gone: its configuration, trees (the Gentoo tree too: KEEP_PORTAGE_TREE=1
	# turns this whole trim off), database and logs
	rm -rf /etc/portage /var/db/pkg /var/cache/edb /var/lib/portage \
		/var/log/emerge.log /var/log/emerge-fetch.log /var/log/portage /usr/local/bin/cargo
	# every tree but a mounted one (build.d/lean.sh lends the Gentoo tree; it unmounts it)
	for d in /var/db/repos/*; do
		mountpoint -q "$d" || rm -rf "$d"
	done
	# init scripts of add-ons the stage-1 system may still have (no package owns them)
	rm -f /etc/init.d/sendspin /etc/conf.d/sendspin
	# services whose scripts went with an add-on (ENABLED_ENDPOINTS naming one)
	for l in /etc/runlevels/*/*; do
		[ -e "$l" ] && continue
		echo "  WARNING: ${l##*/} is an add-on now: taken out of runlevel $(basename "$(dirname "$l")")"
		rm -f "$l"
	done
	ldconfig

	log "Checking the base system still runs"
	missing_libs > "$WORKDIR/missing-after"
	new=$(comm -13 "$WORKDIR/missing-before" "$WORKDIR/missing-after")
	if [ -n "$new" ]; then
		printf '  missing after the trim:\n%s\n' "$new" | sed 's/^/    /' >&2
		exit 1
	fi
	bad=""
	for t in $TOOLS_FOUND; do command -v "$t" >/dev/null || bad="$bad $t"; done
	[ -z "$bad" ] || { echo "  gone from the base:$bad" >&2; exit 1; }
	# every module of the panel (and its features/), as server.py loads them
	python3 -I -c '
import glob, importlib, os, sys
d = "/usr/lib/rpi-audio-web"; sys.path.insert(0, d)
import ssl, ctypes, hashlib, tarfile, json, http.server, urllib.request, pty, termios
for f in sorted(glob.glob(d + "/*.py")):
    n = os.path.basename(f)[:-3]
    if n != "server":
        importlib.import_module(n)
if os.path.isdir(d + "/features"):
    importlib.import_module("features")
' || { echo "  the control panel's Python modules don't load" >&2; exit 1; }
	for t in "openssl version" "zstd -V" "tar --version" "btop --version" "htop --version"; do
		case " $TOOLS_FOUND " in *" ${t%% *} "*) ;; *) continue ;; esac
		$t >/dev/null 2>&1 || { echo "  $t: doesn't run any more" >&2; exit 1; }
	done
	[ -x /usr/bin/eta-rx ] || { echo "  ETA is missing from the base" >&2; exit 1; }
	echo "  libraries, tools and the control panel: fine"
}

log "Root after: $(rootsize)"
rm -rf "$WORKDIR"
