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
# Endpoints this image ships: the uncommented lines of the package set
in_set() { grep -qE "^$1([[:space:]:]|$)" /etc/portage/sets/rpi4-audio; }

# Rust endpoints (Tune, Spotify) need their crate lists filled in; skipped when the
# image ships neither.
if in_set media-sound/tune-bridge || in_set media-sound/librespot; then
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
	in_set media-sound/tune-bridge && \
	cargo_template media-sound/tune-bridge tune-bridge-0.2.9.ebuild \
		https://github.com/Tune-Audio/oaat/archive/refs/tags/v0.2.9.tar.gz oaat-0.2.9
	in_set media-sound/librespot && \
	cargo_template media-sound/librespot librespot-0.8.0.ebuild \
		https://github.com/librespot-org/librespot/archive/refs/tags/v0.8.0.tar.gz librespot-0.8.0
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

# ---------------------------------------------------------------- kernel choices
# Other kernels to switch to under System → Kernel, on the Pi 4 and 5 (their firmware's
# tryboot brings the previous kernel back if one doesn't start). Each is the kernel above
# plus one thing:
#   bore        the BORE scheduler (firelzrd/bore-scheduler), pinned to a commit
#   lowlatency  NO_HZ_FULL and RCU_NOCB_CPU, so cores reserved on the Performance tab
#               (isolcpus= nohz_full= rcu_nocbs=) get no timer ticks at all
# Each goes in /boot/kernels/<name>/ with its modules in /lib/modules/<release>; neither is
# part of the system in RAM (build.sh leaves them out of root.sqfs and packs each choice as
# ode-<board>-kernel-<name>.tar). A choice that fails to build is left out with a warning.
BORE_URL=https://raw.githubusercontent.com/firelzrd/bore-scheduler/19cfa07068e359e7c0b00fd12b1738f1416a0e5d/patches/stable/0001-linux6.18.62-bore-7.0.4.patch
kernel_choice() {   # <name> <extra scripts/config args> <CONFIG_ that must be =y> [patch url]
	local name=$1 frag="$KFRAG --set-str LOCALVERSION $KLOCAL-$1 $2" want=$3 url=${4:-}
	local key cache src krel
	key=$(printf '%s\n%s\n%s\n%s\n' "${KSRC##*/}" "$frag" "$KCFLAGS" "$url" | sha256sum | cut -c1-16)
	cache=/var/cache/binpkgs/kernel/ode-$name-$BOARD-$key.tar
	if [ -f "$cache" ]; then
		echo "  cached: $name ($key)"
		tar -C / -xpf "$cache" || return 1
		return 0
	fi
	src=/var/tmp/kernel-$name
	rm -rf "$src" && cp -a "$KSRC" "$src" || return 1
	cd "$src" || return 1
	if [ -n "$url" ]; then
		curl -fsSL --retry 3 "$url" | patch -p1 --forward --batch || { cd /; rm -rf "$src"; return 1; }
	fi
	make -s mrproper && make -s "$DEFCONFIG" || return 1
	# shellcheck disable=SC2086
	./scripts/config $frag && make -s olddefconfig || return 1
	for w in CONFIG_PREEMPT_RT=y CONFIG_HZ_1000=y CONFIG_ARM64_4K_PAGES=y $want; do
		grep -qx "$w" .config || { echo "  $name: config lacks $w" >&2; cd /; rm -rf "$src"; return 1; }
	done
	make -j"$JOBS" KCFLAGS="$KCFLAGS" Image modules dtbs || { cd /; rm -rf "$src"; return 1; }
	krel=$(make -s kernelrelease)
	rm -rf "/lib/modules/$krel" "/boot/kernels/$name"
	make -s INSTALL_MOD_STRIP=1 modules_install || return 1
	rm -f "/lib/modules/$krel/build" "/lib/modules/$krel/source"
	depmod "$krel"
	mkdir -p "/boot/kernels/$name/overlays"
	cp arch/arm64/boot/Image "/boot/kernels/$name/$KIMG"
	cp arch/arm64/boot/dts/broadcom/"$DTB"-*.dtb "/boot/kernels/$name/"
	cp arch/arm64/boot/dts/overlays/*.dtbo "/boot/kernels/$name/overlays/"
	cp .config "/boot/kernels/$name/config"
	echo "$krel" > "/boot/kernels/$name/kernel.release"
	cd /
	rm -rf "$src"
	rm -f /var/cache/binpkgs/kernel/ode-"$name"-"$BOARD"-*.tar
	tar -C / -cpf "$cache" "boot/kernels/$name" "lib/modules/$krel"
	echo "  kernel choice $name: $krel"
}
if [ "$BOARD" = rpi4 ] || [ "$BOARD" = rpi5 ]; then
	log "Building the kernel choices (bore, lowlatency)"
	kernel_choice bore '-e SCHED_BORE' CONFIG_SCHED_BORE=y "$BORE_URL" \
		|| log "WARNING: the bore kernel did not build (does BORE's 6.18 patch still apply?); left out"
	kernel_choice lowlatency '-d HZ_PERIODIC -d NO_HZ_IDLE -e NO_HZ_FULL -e RCU_NOCB_CPU' \
		'CONFIG_NO_HZ_FULL=y CONFIG_RCU_NOCB_CPU=y' \
		|| log "WARNING: the lowlatency kernel did not build; left out"
	cd /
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
log "Packages done for the $MCPU"
