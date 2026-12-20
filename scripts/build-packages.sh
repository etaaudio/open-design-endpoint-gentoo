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
log "Syncing the Gentoo tree"
emerge-webrsync -q
command -v getuto >/dev/null && getuto
eselect profile set default/linux/arm64/23.0
eselect profile show
echo "en_US.UTF-8 UTF-8" > /etc/locale.gen
locale-gen -q
eselect locale set en_US.utf8
env-update && source /etc/profile

# ---------------------------------------------------------------- Rust ebuilds need CRATES
# The two Rust packages ship as templates with an empty CRATES list. Fill it from
# each project's Cargo.lock with pycargoebuild, generating the lock file first when
# upstream doesn't commit one (OAAT doesn't), and keep it in files/ for the ebuild.
# Packages stage 1 builds: the uncommented lines of the base set and the add-on sets
in_set() { grep -qE "^$1([[:space:]:]|$)" /etc/portage/sets/rpi4-audio /etc/portage/sets/ode-addon-*; }

# Rust endpoints (Tune, Spotify; both add-ons) need their crate lists filled in. A failure
# here only leaves those add-ons out (their build fails later), never the base system.
if in_set media-sound/tune-bridge || in_set media-sound/librespot; then
	log "Generating CRATES for the Rust packages"
	# virtual/rust is gone from Gentoo (Rust is slotted now); the prebuilt toolchain is
	# enough to make lockfiles, and the cargo eclass picks its own Rust for the builds.
	emerge --oneshot --noreplace --quiet-build app-portage/pycargoebuild dev-lang/rust-bin ||
		log "WARNING: no Rust toolchain: the Rust add-ons will not build"
	if ! command -v cargo >/dev/null; then
		eselect rust update >/dev/null 2>&1 || true
	fi
	if ! command -v cargo >/dev/null; then
		c=$(ls -d /usr/lib/rust/*/bin/cargo* /usr/bin/cargo-* 2>/dev/null | sort -V | tail -n1)
		if [ -n "$c" ]; then ln -sf "$c" /usr/local/bin/cargo; else echo "no cargo after installing rust-bin" >&2; fi
	fi
	cargo --version || true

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
	in_set media-sound/tune-bridge && \
	cargo_template media-sound/tune-bridge tune-bridge-0.2.9.ebuild \
		https://github.com/Tune-Audio/oaat/archive/refs/tags/v0.2.9.tar.gz oaat-0.2.9 || log "WARNING: no CRATES for tune-bridge"
	in_set media-sound/librespot && \
	cargo_template media-sound/librespot librespot-0.8.0.ebuild \
		https://github.com/librespot-org/librespot/archive/refs/tags/v0.8.0.tar.gz librespot-0.8.0 || log "WARNING: no CRATES for librespot"
fi

# Manifests for the local overlay (vendor tarballs are re-hashed on every build)
log "Writing overlay Manifests"
# ODE's overlay, and the ETA repo's packaging/gentoo (its Manifest has no entry for the
# release tarball, and emerge refuses to fetch without one)
for e in "$OVERLAY"/*/*/*.ebuild /var/db/repos/eta/*/*/*.ebuild; do
	[ -e "$e" ] || continue
	ebuild "$e" manifest >/dev/null
done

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
	# shellcheck disable=SC2086
	emerge --oneshot --quiet-build $generic
fi
left=$(not_a72)
echo "  packages not built for the $MCPU: $(printf '%s' "$left" | grep -c . || true)"
[ -z "$left" ] || printf '    %s\n' $left

# ---------------------------------------------------------------- kernel
# Our own kernel: the Raspberry Pi Foundation's source ($DEFCONFIG for this board),
# fully preemptible (PREEMPT_RT, in mainline since 6.12) for steady audio latency,
# 1000 Hz tick, compiled for the board's CPU. The Pi 5 kernel uses 4K pages (its
# defconfig has 16K), which some closed-source endpoints still assume. Cached by source version and config, so
# a rebuild only recompiles it when one of those changes.
log "Building the real-time kernel"
emerge --noreplace --quiet-build sys-kernel/raspberrypi-sources sys-devel/bc app-alternatives/lex \
	app-alternatives/yacc dev-libs/elfutils
KSRC=$(ls -d /usr/src/linux-*raspberrypi* | sort -V | tail -n1)
[ -d "$KSRC" ] || { echo "no raspberrypi-sources tree in /usr/src" >&2; exit 1; }
KFRAG='
-d PREEMPT_NONE -d PREEMPT_VOLUNTARY -d PREEMPT -d PREEMPT_DYNAMIC -e EXPERT -e PREEMPT_RT
-d HZ_100 -d HZ_250 -d HZ_300 -e HZ_1000 --set-val HZ 1000
--set-str LOCALVERSION '"$KLOCAL"' -d LOCALVERSION_AUTO
-d ARM64_16K_PAGES -d ARM64_64K_PAGES -e ARM64_4K_PAGES
'
KCFLAGS="-mcpu=$MCPU"
KEY=$(printf '%s\n%s\n%s\n' "${KSRC##*/}" "$KFRAG" "$KCFLAGS" | sha256sum | cut -c1-16)
KCACHE=/var/cache/binpkgs/kernel/ode-rt-$BOARD-$KEY.tar
if [ -f "$KCACHE" ]; then
	echo "  cached: ${KSRC##*/} ($KEY)"
	tar -C / -xpf "$KCACHE"
else
	cd "$KSRC"
	make -s mrproper
	make -s "$DEFCONFIG"
	# shellcheck disable=SC2086
	./scripts/config $KFRAG
	make -s olddefconfig
	for want in CONFIG_PREEMPT_RT=y CONFIG_HZ_1000=y CONFIG_ARM64_4K_PAGES=y; do
		grep -qx "$want" .config || { echo "kernel config lacks $want" >&2; exit 1; }
	done
	make -j"$JOBS" KCFLAGS="$KCFLAGS" Image modules dtbs
	KREL=$(make -s kernelrelease)
	rm -rf "/lib/modules/$KREL"
	make -s INSTALL_MOD_STRIP=1 modules_install
	rm -f "/lib/modules/$KREL/build" "/lib/modules/$KREL/source"
	cp arch/arm64/boot/Image "/boot/$KIMG"
	cp arch/arm64/boot/dts/broadcom/"$DTB"-*.dtb /boot/
	mkdir -p /boot/overlays
	cp arch/arm64/boot/dts/overlays/*.dtbo /boot/overlays/
	[ -f arch/arm64/boot/dts/overlays/README ] && cp arch/arm64/boot/dts/overlays/README /boot/overlays/
	cp .config "/boot/config-$KREL"
	echo "$KREL" > /usr/share/rpi-audio/kernel.release
	mkdir -p "${KCACHE%/*}"
	rm -f "${KCACHE%/*}"/ode-rt-"$BOARD"-*.tar
	# shellcheck disable=SC2046
	tar -C / -cpf "$KCACHE" "boot/$KIMG" boot/overlays "lib/modules/$KREL" \
		usr/share/rpi-audio/kernel.release "boot/config-$KREL" $(cd / && ls boot/"$DTB"-*.dtb)
	make -s clean
	cd /
fi
KREL=$(cat /usr/share/rpi-audio/kernel.release)
grep -qx CONFIG_PREEMPT_RT=y "/boot/config-$KREL" || { echo "kernel $KREL is not PREEMPT_RT" >&2; exit 1; }
depmod "$KREL"
echo "  kernel $KREL: PREEMPT_RT, HZ=1000, $KCFLAGS"

log "Installing the firmware and the base system"
emerge --noreplace --quiet-build @rpi4-audio

# Add-on modules (every player but ETA): compiled and installed here too, so the snapshot
# has them; scripts/lean-root.sh packs each one and keeps it out of the image's root.
# One set at a time: an add-on that fails to build leaves only itself out.
log "Compiling the add-on modules"
for s in $(grep -oE '^@ode-addon-[a-z0-9-]+' /etc/portage/sets/ode-addons); do
	emerge --noreplace --quiet-build "$s" || log "WARNING: add-on ${s#@ode-addon-} did not build; left out"
done

# Packages with their own optimisation level (package.env: -O3 for the audio DSP). A
# cached binary package keeps the flags it was built with, so rebuild from source any
# whose installed copy was built at another -O level than package.env now gives it.
opt_drift() {
	python3 - <<'PYEOF'
import glob, re
import portage
from portage.dep import Atom
settings = portage.config(clone=portage.settings)
vdb = portage.db[portage.root]["vartree"].dbapi
atoms = set()
for f in glob.glob("/etc/portage/package.env/*") + glob.glob("/etc/portage/package.env"):
    try:
        lines = open(f).read().splitlines()
    except OSError:   # a directory
        continue
    for line in lines:
        w = line.split("#", 1)[0].split()
        if w:
            atoms.add(w[0])
def last_o(flags):
    o = re.findall(r"(?<!\S)-O\S*", flags)
    return o[-1] if o else "-O2"
for a in sorted(atoms):
    for cpv in vdb.match(Atom(a)):
        settings.setcpv(cpv, mydb=vdb)
        if last_o(settings.get("CFLAGS", "")) != last_o(vdb.aux_get(cpv, ["CFLAGS"])[0]):
            print(f"={cpv}")
PYEOF
}
drift=$(opt_drift) || { log "WARNING: could not check the package.env flags"; drift=""; }
if [ -n "$drift" ]; then
	echo "  rebuilding for their package.env flags:" $drift
	# shellcheck disable=SC2086
	emerge --oneshot --usepkg=n --quiet-build $drift
fi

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
log "Packages done for the $MCPU"
