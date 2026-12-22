#!/bin/bash
# Stage 1, in the arm64 stage3 chroot: compile everything for the board's CPU (the
# packages are kept in PKGDIR) and install it. build.sh saves the result as a snapshot,
# so a release only runs scripts/configure.sh on top of it and compiles nothing.
set -euo pipefail
source /etc/profile

log() { printf '\n\033[1;34m--> %s\033[0m\n' "$*"; }
OVERLAY=/var/db/repos/rpi4-audio
SENDSPIN_VERSION=9.1.0

# ---------------------------------------------------------------- tree + profile
# build.sh put the pinned tree in place (ODE_TREE, a signed gentoo-mirror commit) when
# there is one: every pass and parallel job of a build, and the next build, see the same
# Gentoo, so only what changed here is compiled. Otherwise: today's snapshot.
if [ -e /var/db/repos/gentoo/.ode-tree ]; then
	log "Gentoo tree pinned at $(cat /var/db/repos/gentoo/.ode-tree)"
else
	log "Syncing the Gentoo tree"
	emerge-webrsync -q
fi
command -v getuto >/dev/null && getuto
eselect profile set default/linux/arm64/23.0
eselect profile show
echo "en_US.UTF-8 UTF-8" > /etc/locale.gen
locale-gen -q
eselect locale set en_US.utf8
env-update && source /etc/profile

# Packages copied in from an earlier build (scripts/wsl/reuse-noarch.sh) are invisible
# until the index lists them: Portage trusts PKGDIR/Packages (FEATURES=pkgdir-index-trusted)
# and doesn't look for other files. Re-index once after each copy (about a minute).
pkgdir=$(portageq envvar PKGDIR)
if [ -f "$pkgdir/reuse-noarch.list" ] && [ "$pkgdir/reuse-noarch.list" -nt "$pkgdir/Packages" ]; then
	log "Indexing the packages copied from an earlier build"
	emaint binhost --fix >/dev/null
	echo "  $(grep -c '^CPV:' "$pkgdir/Packages") packages in the index"
fi

# ---------------------------------------------------------------- Rust ebuilds need CRATES
# The Rust packages ship as templates with an empty CRATES list. Fill it from
# each project's Cargo.lock with pycargoebuild, generating the lock file first when
# upstream doesn't commit one (OAAT doesn't), and keep it in files/ for the ebuild.
# Endpoints this image ships: the uncommented lines of the package set
in_set() { grep -qE "^$1([[:space:]:]|$)" /etc/portage/sets/rpi4-audio; }
# ...or of an add-on's set (sets/ode-addon-*), built into binary packages by packages.d/
in_any_set() { grep -qsE "^$1([[:space:]:]|$)" /etc/portage/sets/rpi4-audio /etc/portage/sets/ode-addon-*; }

# The Rust programs (eta-tui, Tune) need their crate lists filled in; skipped when the
# image ships neither.
if in_any_set media-sound/tune-bridge || in_any_set media-sound/eta-tui; then
	log "Generating CRATES for the Rust packages"
	# virtual/rust is gone from Gentoo (Rust is slotted now); the prebuilt toolchain is
	# enough to make lockfiles, and the cargo eclass picks its own Rust for the builds.
	emerge --oneshot --noreplace --quiet-build app-portage/pycargoebuild dev-lang/rust-bin
	if ! command -v cargo >/dev/null; then
		eselect rust update >/dev/null 2>&1 || true
	fi
	if ! command -v cargo >/dev/null; then
		c=$(ls -d /usr/lib/rust/*/bin/cargo* /usr/bin/cargo-* 2>/dev/null | sort -V | tail -n1)
		[ -n "$c" ] || { echo "no cargo after installing rust-bin" >&2; exit 1; }
		ln -sf "$c" /usr/local/bin/cargo
	fi
	cargo --version

	cargo_template() {   # <category/pkg> <ebuild> <src tarball url> <top dir in tarball>
		local pkg=$1 ebuild=$2 url=$3 top=$4 tmp
		tmp=$(mktemp -d)
		curl -fsSL "$url" | tar xz -C "$tmp"
		if [ ! -e "$tmp/$top/Cargo.lock" ]; then
			( cd "$tmp/$top" && cargo generate-lockfile )
			mkdir -p "$OVERLAY/$pkg/files"
			cp "$tmp/$top/Cargo.lock" "$OVERLAY/$pkg/files/${ebuild%.ebuild}-Cargo.lock"
		fi
		# a workspace (several crates under one root): pycargoebuild wants its members,
		# all of them, so the offline build has every crate the lockfile names
		local dirs
		dirs=$(cd "$tmp/$top" && cargo metadata --no-deps --format-version 1 --offline 2>/dev/null \
			| python3 -c 'import json,os,sys; m=json.load(sys.stdin); ids=set(m["workspace_members"]); print("\n".join(sorted({os.path.dirname(p["manifest_path"]) for p in m["packages"] if p["id"] in ids})))')
		[ -n "$dirs" ] || dirs="$tmp/$top"
		# shellcheck disable=SC2086
		pycargoebuild --fill-crates --no-manifest --inplace "$OVERLAY/$pkg/$ebuild" $dirs
		rm -rf "$tmp"
	}
	in_any_set media-sound/tune-bridge && \
	cargo_template media-sound/tune-bridge tune-bridge-0.2.9.ebuild \
		https://github.com/Tune-Audio/oaat/archive/refs/tags/v0.2.9.tar.gz oaat-0.2.9
	if in_any_set media-sound/eta-tui; then   # from the ETA source, in tools/eta-tui
		e=$(basename "$OVERLAY"/media-sound/eta-tui/eta-tui-*.ebuild); v=${e#eta-tui-}; v=${v%.ebuild}
		cargo_template media-sound/eta-tui "$e" \
			"https://github.com/etaaudio/ETA/archive/refs/tags/v$v.tar.gz" "ETA-$v/tools/eta-tui"
	fi
fi

# Manifests for the local overlay (vendor tarballs are re-hashed on every build)
log "Writing overlay Manifests"
# ODE's overlay, and the ETA repo's packaging/gentoo (its Manifest has no entry for the
# release tarball, and emerge refuses to fetch without one)
for e in "$OVERLAY"/*/*/*.ebuild /var/db/repos/eta/*/*/*.ebuild; do
	[ -e "$e" ] || continue
	ebuild "$e" manifest >/dev/null
done

# optional parts that go first (scripts/packages.d/*.pre.sh, docs/MODULES.md)
for f in /root/packages.d/*.pre.sh; do [ -f "$f" ] && . "$f"; done

# ---------------------------------------------------------------- packages
log "Updating @world"
emerge --update --deep --newuse --with-bdeps=y --quiet-build @world

# The stage3 itself is built for generic ARMv8. Rebuild every package that wasn't
# compiled with make.conf's -mcpu (Gentoo records each package's CFLAGS), so the
# whole system on the card is built for this board's CPU ($MCPU). Cached builds (PKGDIR) make
# this an install, not a compile, after the first time.
log "Compiling the whole system for the $MCPU"
not_a72() {   # installed packages not compiled for the A72, as cat/pkg:slot
	MCPU="$MCPU" python3 - <<'PYEOF'
import os, portage
vdb = portage.db[portage.root]["vartree"].dbapi
for cpv in sorted(vdb.cpv_all()):
    cflags, slot = vdb.aux_get(cpv, ["CFLAGS", "SLOT"])
    if cflags.strip() and f"-mcpu={os.environ['MCPU']}" not in cflags:
        print(f"{portage.cpv_getkey(cpv)}:{slot.split('/')[0]}")
PYEOF
}
generic=$(not_a72)
if [ -n "$generic" ]; then
	echo "  $(echo "$generic" | wc -l) packages to build for the $MCPU"
	# GCC rebuilt only for -mcpu, the very version the stage3 already runs: the stage3's
	# compiler was bootstrapped (three stages, compared) from the same source, so a
	# one-stage build by it is the same compiler and takes a third of the time (an hour
	# less). A new GCC version still gets its full bootstrap.
	gcc_env=
	for g in $(printf '%s\n' $generic | grep '^sys-devel/gcc:' || true); do
		have=$(portageq best_version / "$g" || true); want=$(portageq best_visible / "$g" || true)
		if [ -n "$have" ] && [ "$have" = "$want" ]; then
			mkdir -p /etc/portage/env
			echo 'EXTRA_ECONF="${EXTRA_ECONF} --disable-bootstrap"' > /etc/portage/env/ode-gcc-rebuild.conf
			if [ -f /etc/portage/package.env ]; then
				echo "=$have ode-gcc-rebuild.conf" >> /etc/portage/package.env
			else
				mkdir -p /etc/portage/package.env
				echo "=$have ode-gcc-rebuild.conf" >> /etc/portage/package.env/ode-gcc-rebuild
			fi
			gcc_env=1
			echo "  $have: same version as installed, one-stage rebuild"
		fi
	done
	# shellcheck disable=SC2086
	emerge --oneshot --quiet-build $generic
	if [ -n "$gcc_env" ]; then
		rm -f /etc/portage/env/ode-gcc-rebuild.conf /etc/portage/package.env/ode-gcc-rebuild
		[ -f /etc/portage/package.env ] && sed -i '/ode-gcc-rebuild\.conf/d' /etc/portage/package.env
	fi
fi

log "Installing the firmware and audio endpoints"
emerge --noreplace --quiet-build @rpi4-audio

# More system monitors, for a later release: bandwhich and below have no arm64 keyword
# in ::gentoo, so they're tried on their own and left out if they don't build. Off for
# the first release (OPTIONAL_MONITORS=1 turns them on).
if [ "${OPTIONAL_MONITORS:-0}" = 1 ]; then
	for p in net-analyzer/bandwhich sys-process/below; do
		emerge --noreplace --quiet-build "$p" || log "WARNING: $p did not build on arm64; left out"
	done
fi

if in_set media-libs/portaudio; then
	log "Installing the Sendspin (Music Assistant) player into /opt/sendspin"
	python3 -m venv /opt/sendspin
	/opt/sendspin/bin/pip install --no-cache-dir --quiet "sendspin==${SENDSPIN_VERSION}"
	id sendspin >/dev/null 2>&1 || useradd -r -d /var/lib/sendspin -s /sbin/nologin -G audio sendspin
else
	rm -f /etc/init.d/sendspin /etc/conf.d/sendspin   # its init script comes from rootfs/
fi
# optional parts (scripts/packages.d/, docs/MODULES.md)
for f in /root/packages.d/*.sh; do
	case $f in *.pre.sh) continue ;; esac
	[ -f "$f" ] && . "$f"
done

# Last, so a kernel compiled by the parallel CI job (KERNEL_WAIT) has the most time to
# arrive; without one it is compiled here.
bash /root/build-kernel.sh
hash -r   # it removed the native tools (kernel.d/zz-distcc.sh); forget where grep, python3... were

left=$(not_a72)
echo "  packages not built for the $MCPU: $(printf '%s' "$left" | grep -c . || true)"
[ -z "$left" ] || printf '    %s\n' $left
log "Packages done for the $MCPU"
