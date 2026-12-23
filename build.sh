#!/usr/bin/env bash
# Build ODE, a free audio OS (Gentoo arm64, OpenRC), as an SD card image for the
# Raspberry Pi 3, 4 or 5 (BOARD=rpi3|rpi4|rpi5), each compiled for its own CPU.
#
# Two stages, so a release compiles nothing:
#   STAGE=packages  stage3 -> compile and install everything (scripts/build-packages.sh),
#                   then save the result as $SNAPSHOT. Slow the first time; after that
#                   only what changed is compiled (packages are kept in $WORK/binpkgs).
#   STAGE=image     unpack $SNAPSHOT, install the control panel and set the system up
#                   (scripts/configure.sh), then write the SD card image and the update
#                   files. Minutes.
#   STAGE=all       both, without saving a snapshot (the default, for a local build).
#   STAGE=kernel    stage3 -> only the kernel, into $WORK/binpkgs/kernel (CI compiles it on
#                   a second runner while the first compiles the packages).
#   STAGE=preflight stage3 -> dry run (scripts/preflight.sh): every set resolves (masks,
#                   keywords, licences, Manifests), the overlay installs, nothing compiles.
#                   Minutes; CI runs it before the long compile.
#
# Run as root on an arm64 Linux host (GitHub's ubuntu-24.04-arm runner, a Pi 5, an
# Ampere box...). An x86_64 host works too if qemu-user-static is registered with
# binfmt_misc, but compiling under emulation takes many hours.
#
# Environment (all optional):
#   JOBS                 parallel jobs (default: nproc)
#   WORK                 scratch dir (default: ./work)        binpkgs/ and distfiles/ in it are reused
#   OUT                  output dir  (default: ./out)
#   SNAPSHOT             the stage-1 result (default: $WORK/rootfs-$BOARD.tar.zst)
#   ODE_VERSION          release name, e.g. v0.3.0 (default: dev-<date>); updates compare it
#   RELEASES_URL         where releases are published (default: this project's GitHub releases)
#   UPDATE_SIGNING_KEY   Ed25519 private key (PEM) that signs the update manifest; without
#                        it no update files are written (the Pi only installs signed ones)
#   IMAGE_HOSTNAME       hostname, also the name every endpoint announces (default: ode)
#   ADMIN_USER           login user in wheel+audio (default: ode)
#   ADMIN_PASSWORD       its password, expired on first login (default: audio)
#   SSH_AUTHORIZED_KEY   an SSH public key for ADMIN_USER
#   ENABLED_ENDPOINTS    endpoint services on at first boot, e.g. "eta-rx roonbridge" (default: eta-rx)
#   WEB_PASSWORD         control panel password, flagged as a default to change (default: ADMIN_PASSWORD)
#   KEEP_PORTAGE_TREE    1 keeps /var/db/repos/gentoo in the image; it then sits in RAM too (default: 0)
#   DATA_MB              initial size of the ODE_DATA settings partition; it grows on first boot (default: 64)
#   GENTOO_MIRROR        default: https://distfiles.gentoo.org
#   ODE_STAGE3           stage3 to start from, as a path under the mirror's arm64 autobuilds
#                        (default: the latest)
#   ODE_TREE             Gentoo tree to build with: a commit of github.com/gentoo-mirror/gentoo,
#                        signature checked (default: today's emerge-webrsync snapshot)
#                        Stage 1 writes the two it used to $WORK/pin.txt; CI keeps them, so
#                        a later build compiles only what changed here, not Gentoo's updates.
#   KERNEL_WAIT          minutes to wait for a kernel compiled by a parallel job (CI)
#   Optional parts of the build document their own options in scripts/build.d/.
#
# Optional parts (kernel choices, add-ons...) add files instead of editing this one or
# the chroot scripts (docs/MODULES.md):
#   scripts/build.d/*.sh      sourced here after the options; may set their own options,
#                             add CHROOT_ENV+=(NAME=value) and SQFS_EXCLUDE+=('pattern'),
#                             and add functions to HOOKS_compile (stage 1 or the kernel is
#                             about to compile; the stage3 and Gentoo tree are in $ROOT),
#                             HOOKS_prepare (the system is in $ROOT,
#                             before configure.sh), HOOKS_configured (after it), HOOKS_boot (the boot files are in $BOOTFS;
#                             before root.sqfs) and HOOKS_release ($OUT has the image;
#                             file_json, sign_file and $WORK/manifest.d/<key>.json add
#                             to the signed update manifest)
#   scripts/packages.d/*.sh   sourced in the chroot at the end of stage 1 (*.pre.sh: at its start)
#   scripts/kernel.d/*.sh     sourced by build-kernel.sh after the standard kernel
#   scripts/configure.d/*.sh  sourced at the end of configure.sh
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$HERE/work}
OUT=${OUT:-$HERE/out}
ROOT=$WORK/rootfs
JOBS=${JOBS:-$(nproc)}
STAGE=${STAGE:-all}
IMAGE_HOSTNAME=${IMAGE_HOSTNAME:-ode}
ADMIN_USER=${ADMIN_USER:-ode}
ADMIN_PASSWORD=${ADMIN_PASSWORD:-audio}
WEB_PASSWORD=${WEB_PASSWORD:-$ADMIN_PASSWORD}
ENABLED_ENDPOINTS=${ENABLED_ENDPOINTS:-eta-rx}
SSH_AUTHORIZED_KEY=${SSH_AUTHORIZED_KEY:-}
KEEP_PORTAGE_TREE=${KEEP_PORTAGE_TREE:-0}
DATA_MB=${DATA_MB:-64}
MIRROR=${GENTOO_MIRROR:-https://distfiles.gentoo.org}
ODE_VERSION=${ODE_VERSION:-dev-$(date -u +%Y%m%d)}
RELEASES_URL=${RELEASES_URL:-https://github.com/etaaudio/open-design-endpoint-gentoo/releases}
UPDATE_SIGNING_KEY=${UPDATE_SIGNING_KEY:-}
BOOT_MB=256

# One image per board, each compiled for its own CPU and with its own kernel.
# FIRMWARE: the boot firmware files that sit at the top of the boot partition (the Pi 5
# keeps its firmware in EEPROM). Everything else that boots goes in a slot, a/ or b/.
BOARD=${BOARD:-rpi4}
case $BOARD in
rpi3) BOARD_NAME="Raspberry Pi 3"; MCPU=cortex-a53; DEFCONFIG=bcm2711_defconfig
      KIMG=kernel8.img; KLOCAL=-v8-a53-ode-rt; DTB=bcm2710
      FIRMWARE="bootcode.bin start.elf fixup.dat" ;;
rpi4) BOARD_NAME="Raspberry Pi 4"; MCPU=cortex-a72; DEFCONFIG=bcm2711_defconfig
      KIMG=kernel8.img; KLOCAL=-v8-ode-rt; DTB=bcm2711
      FIRMWARE="start4.elf fixup4.dat" ;;
rpi5) BOARD_NAME="Raspberry Pi 5"; MCPU=cortex-a76; DEFCONFIG=bcm2712_defconfig
      KIMG=kernel_2712.img; KLOCAL=-2712-ode-rt; DTB=bcm2712
      FIRMWARE="" ;;
*) printf 'BOARD must be rpi3, rpi4 or rpi5\n' >&2; exit 1 ;;
esac
# What each board's CPU has, for make.conf (CPU_FLAGS_ARM: packages turn on their NEON,
# CRC and crypto code; MCPU_EXT: -mcpu feature suffix). Only the Pi 5's BCM2712 has the
# ARMv8 crypto extension. The Pi 3's Cortex-A53 (r0p4) has errata 835769 and 843419:
# compiler and linker work around them in everything built for it (CPU_CONF).
# (Rust: a target feature; its LLVM no longer has the old -aarch64-fix... option. rustc warns
# that it doesn't know the feature, but the workaround is in the machine code.)
MCPU_EXT=""; CPU_CONF=""
case $BOARD in
rpi3) CPU_FLAGS="edsp neon thumb vfp vfpv3 vfpv4 vfp-d32 crc32 v4 v5 v6 v7 v8 thumb2"
      CPU_CONF='COMMON_FLAGS="${COMMON_FLAGS} -mfix-cortex-a53-835769"
CFLAGS="${COMMON_FLAGS}"
CXXFLAGS="${COMMON_FLAGS}"
LDFLAGS="${LDFLAGS} -Wl,--fix-cortex-a53-843419"
RUSTFLAGS="${RUSTFLAGS} -C target-feature=+fix-cortex-a53-835769 -C link-arg=-Wl,--fix-cortex-a53-843419"' ;;
rpi4) CPU_FLAGS="edsp neon thumb vfp vfpv3 vfpv4 vfp-d32 crc32 v4 v5 v6 v7 v8 thumb2"
      ;;
rpi5) CPU_FLAGS="aes asimddp asimdhp sha1 sha2 edsp neon thumb vfp vfpv3 vfpv4 vfp-d32 crc32 v4 v5 v6 v7 v8 thumb2"
      MCPU_EXT="+crypto" ;;
esac
SNAPSHOT=${SNAPSHOT:-$WORK/rootfs-$BOARD.tar.zst}

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31merror: %s\033[0m\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- optional parts
CHROOT_ENV=() SQFS_EXCLUDE=() HOOKS_compile=() HOOKS_prepare=() HOOKS_configured=() HOOKS_boot=() HOOKS_release=()
run_hooks() { local fn hooks="HOOKS_$1[@]"; for fn in "${!hooks}"; do "$fn"; done; }
file_json() {   # <name in the manifest> <file>
	printf '"%s": {"url": "%s", "size": %s, "sha256": "%s"}' "$1" \
		"$RELEASES_URL/download/$ODE_VERSION/${2##*/}" "$(stat -c %s "$2")" \
		"$(sha256sum "$2" | cut -d' ' -f1)"
}
sign_file() {   # <file>: writes <file>.sig with UPDATE_SIGNING_KEY, checked like the Pi does
	local keyfile
	[ -n "$UPDATE_SIGNING_KEY" ] || return 1
	keyfile=$(mktemp); chmod 600 "$keyfile"
	printf '%s\n' "$UPDATE_SIGNING_KEY" > "$keyfile"
	openssl pkeyutl -sign -rawin -inkey "$keyfile" -in "$1" -out "$1.sig"
	rm -f "$keyfile"
	openssl pkeyutl -verify -pubin -inkey "$ROOT/usr/share/rpi-audio/update-key.pem" -rawin \
		-in "$1" -sigfile "$1.sig" >/dev/null \
		|| die "the signature of ${1##*/} does not match the key built into the image"
}
for f in "$HERE"/scripts/build.d/*.sh; do [ -f "$f" ] && . "$f"; done

case $STAGE in packages|image|all|kernel|preflight) ;; *) die "STAGE must be packages, image, all, kernel or preflight" ;; esac
[ "$(id -u)" = 0 ] || die "run as root (the chroot and file ownership need it)"
for t in curl gpg xz zstd tar git sfdisk mkfs.vfat mkfs.ext4 mcopy truncate od mksquashfs cpio gzip openssl sha256sum; do
	command -v "$t" >/dev/null || die "missing host tool: $t"
done
if [ "$(uname -m)" != aarch64 ] && [ ! -e /proc/sys/fs/binfmt_misc/qemu-aarch64 ]; then
	die "not an arm64 host and qemu-aarch64 binfmt is not registered"
fi

mkdir -p "$WORK" "$OUT" "$WORK/binpkgs" "$WORK/distfiles"

# ---------------------------------------------------------------- unmount on exit
MOUNTS=()
cleanup() {
	local i
	for ((i=${#MOUNTS[@]}-1; i>=0; i--)); do
		umount -R "${MOUNTS[$i]}" 2>/dev/null || umount -lR "${MOUNTS[$i]}" 2>/dev/null || true
	done
}
trap cleanup EXIT
bind() { mkdir -p "$2"; mount --rbind "$1" "$2"; mount --make-rslave "$2"; MOUNTS+=("$2"); }

# chroot "$ROOT" <script>: run one of scripts/ inside the build root
in_chroot() {
	install -m 0755 "$HERE/scripts/$1" "$ROOT/root/$1"
	install -m 0755 "$HERE/scripts/build-kernel.sh" "$ROOT/root/build-kernel.sh"
	local d
	for d in packages kernel configure; do   # the optional parts' chroot steps
		rm -rf "$ROOT/root/$d.d"; mkdir -p "$ROOT/root/$d.d"
		cp "$HERE/scripts/$d.d/"*.sh "$ROOT/root/$d.d/" 2>/dev/null || true
		cp "$HERE/scripts/$d.d/"*.patch "$ROOT/root/$d.d/" 2>/dev/null || true
	done
	cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
	mkdir -p "$ROOT/proc"; mount -t proc proc "$ROOT/proc"; MOUNTS+=("$ROOT/proc")
	bind /sys "$ROOT/sys"
	bind /dev "$ROOT/dev"
	bind /run "$ROOT/run"
	mkdir -p "$WORK/binpkgs/kernel"   # kernel.d saves its kernels there, also when the standard one is not built
	bind "$WORK/binpkgs" "$ROOT/var/cache/binpkgs"
	bind "$WORK/distfiles" "$ROOT/var/cache/distfiles"
	chroot "$ROOT" /usr/bin/env -i \
		HOME=/root TERM="${TERM:-dumb}" PATH=/usr/sbin:/usr/bin:/sbin:/bin \
		JOBS="$JOBS" IMAGE_HOSTNAME="$IMAGE_HOSTNAME" ADMIN_USER="$ADMIN_USER" \
		ADMIN_PASSWORD="$ADMIN_PASSWORD" SSH_AUTHORIZED_KEY="$SSH_AUTHORIZED_KEY" \
		WEB_PASSWORD="$WEB_PASSWORD" ENABLED_ENDPOINTS="$ENABLED_ENDPOINTS" \
		KEEP_PORTAGE_TREE="$KEEP_PORTAGE_TREE" ODE_VERSION="$ODE_VERSION" \
		UPDATE_URL="$RELEASES_URL/latest/download" \
		BOARD="$BOARD" BOARD_NAME="$BOARD_NAME" MCPU="$MCPU" DEFCONFIG="$DEFCONFIG" \
		KIMG="$KIMG" KLOCAL="$KLOCAL" DTB="$DTB" \
		KERNEL_WAIT="${KERNEL_WAIT:-0}" KERNEL_ONLY="${KERNEL_ONLY:-0}" \
		"${CHROOT_ENV[@]}" \
		/bin/bash "/root/$1"
	cleanup; MOUNTS=()
	rm -rf "$ROOT/root/$1" "$ROOT/root/build-kernel.sh" "$ROOT/etc/resolv.conf" \
		"$ROOT"/root/{packages,kernel,configure}.d
}

# files that go into the root (units are enabled in the chroot). tar, not cp: the
# stage3 has merged /usr (/usr/sbin is a link to bin), and those links must stay; the
# files belong to root, not to whoever checked out the repository.
copy_rootfs() {
	tar -C "$HERE/rootfs" --owner=0 --group=0 --numeric-owner -cf - . \
		| tar -C "$ROOT" --keep-directory-symlink --no-overwrite-dir -xpf -
}

# the control panel source lives in web/; its ebuild installs it from files/
copy_panel() {
	local d=$ROOT/var/db/repos/rpi4-audio/www-apps/rpi-audio-web
	rm -rf "$d"
	cp -a "$HERE/overlay/www-apps/rpi-audio-web" "$d"
	mkdir -p "$d/files"
	cp -a "$HERE/web/." "$d/files/"
	rm -rf "$d/files/__pycache__"
}

# ================================================================ stage 1: packages
if [ "$STAGE" != image ]; then
	log "Build host: $(nproc) CPUs, $(free -g | awk '/^Mem:/ {print $2}') GB RAM, $(df -h --output=avail "$WORK" | tail -n1 | tr -d ' ') free in $WORK"
	base=$MIRROR/releases/arm64/autobuilds
	stage3=${ODE_STAGE3:-}
	if [ -z "$stage3" ]; then
		stage3=$(curl -fsSL "$base/latest-stage3-arm64-openrc.txt" | grep -m1 -E '^[0-9TZ]+/stage3-arm64-openrc-[0-9TZ]+\.tar\.xz' | cut -d' ' -f1)
		[ -n "$stage3" ] || die "could not find the latest stage3"
	fi
	if [ "$(cat "$ROOT/.stage3-openrc-done" 2>/dev/null)" != "$stage3" ]; then
		log "Fetching the arm64 OpenRC stage3 ($stage3)"
		curl -fL --retry 3 -o "$WORK/stage3.tar.xz" "$base/$stage3"
		curl -fL --retry 3 -o "$WORK/stage3.tar.xz.asc" "$base/$stage3.asc"

		log "Verifying the stage3 signature (Gentoo release key via WKD)"
		export GNUPGHOME=$WORK/gnupg
		mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
		gpg --batch --auto-key-locate=clear,nodefault,wkd --locate-keys releng@gentoo.org >/dev/null
		gpg --batch --verify "$WORK/stage3.tar.xz.asc" "$WORK/stage3.tar.xz"
		unset GNUPGHOME

		rm -rf "$ROOT"; mkdir -p "$ROOT"
		tar xpf "$WORK/stage3.tar.xz" --xattrs-include='*.*' --numeric-owner -C "$ROOT"
		rm -f "$WORK/stage3.tar.xz"
		echo "$stage3" > "$ROOT/.stage3-openrc-done"
	fi

	# The Gentoo tree at a fixed commit of Gentoo's git mirror, its signature checked
	# against the repository key (WKD), instead of whatever today's snapshot is.
	if [ -n "${ODE_TREE:-}" ]; then
		log "Fetching the Gentoo tree at $ODE_TREE"
		G=$WORK/gentoo.git
		[ -d "$G" ] || git init -q --bare "$G"
		git -C "$G" fetch -q --depth 1 https://github.com/gentoo-mirror/gentoo "$ODE_TREE"
		export GNUPGHOME=$WORK/gnupg
		mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
		gpg --batch --auto-key-locate=clear,nodefault,wkd --locate-keys repomirrorci@gentoo.org >/dev/null
		v=$(git -C "$G" verify-commit "$ODE_TREE" 2>&1 || true)
		grep -q 'Good signature' <<<"$v" \
			|| die "the Gentoo tree commit $ODE_TREE is not signed by Gentoo's repository key: $v"
		unset GNUPGHOME
		rm -rf "$ROOT/var/db/repos/gentoo"; mkdir -p "$ROOT/var/db/repos/gentoo"
		git -C "$G" --work-tree="$ROOT/var/db/repos/gentoo" checkout -q -f "$ODE_TREE" -- .
		git -C "$G" log -1 --format='%H (%cd)' --date=iso-strict "$ODE_TREE" > "$ROOT/var/db/repos/gentoo/.ode-tree"
		tree=$ODE_TREE
	else
		rm -f "$ROOT/var/db/repos/gentoo/.ode-tree"
		tree=$(git ls-remote https://github.com/gentoo-mirror/gentoo refs/heads/master | cut -f1)
	fi
	# what this build started from, for CI to keep (see ODE_TREE). Without a pinned tree
	# it names the mirror's head now, close to (not exactly) today's snapshot.
	printf 'stage3=%s\ntree=%s\n' "$stage3" "$tree" > "$WORK/pin.txt"

	log "Installing Portage configuration and overlays"
	cp -a "$HERE/config/portage/." "$ROOT/etc/portage/"
	sed -i "s/^MAKEOPTS=.*/MAKEOPTS=\"-j${JOBS} -l$((JOBS + 1))\"/" "$ROOT/etc/portage/make.conf"
	# compile for this board's CPU (make.conf is written for the Pi 4's Cortex-A72)
	sed -i "s/cortex-a72/${MCPU}/g; s/^# Raspberry Pi 4 (Cortex-A72)/# ${BOARD_NAME} (${MCPU})/" "$ROOT/etc/portage/make.conf"
	# ...with what that CPU has (see CPU_FLAGS above)
	sed -i "s/-mcpu=${MCPU}\"/-mcpu=${MCPU}${MCPU_EXT}\"/" "$ROOT/etc/portage/make.conf"
	printf '\n# %s CPU (build.sh)\nCPU_FLAGS_ARM="%s"\n%s\n' "$BOARD_NAME" "$CPU_FLAGS" "$CPU_CONF" \
		>> "$ROOT/etc/portage/make.conf"
	rm -rf "$ROOT/var/db/repos/rpi4-audio"
	mkdir -p "$ROOT/var/db/repos"
	cp -a "$HERE/overlay" "$ROOT/var/db/repos/rpi4-audio"
	copy_panel

	# ETA's receiver and eta-tui come from the eta-receiver submodule: its commit is the version.
	# Their ebuilds find the source in files/, so the sums below see it change.
	[ -e "$HERE/eta-receiver/eta-protocol/common" ] || die "eta-receiver is missing: git submodule update --init --recursive"
	d=$ROOT/var/db/repos/rpi4-audio/media-sound
	mkdir -p "$d/eta-receiver/files/src" "$d/eta-tui/files/src"
	tar -C "$HERE/eta-receiver" --exclude=.git --exclude=./tools -cf - . | tar -C "$d/eta-receiver/files/src" -xf -
	tar -C "$HERE/eta-receiver/tools/eta-tui" -cf - . | tar -C "$d/eta-tui/files/src" -xf -

	# Stored packages are used whenever version and USE match, so an overlay package
	# edited without a revision bump would come back from the cache unchanged. Compare
	# each overlay package's files with the last finished stage 1's, and compile the
	# changed ones again.
	SUMS=$WORK/binpkgs/.ode-overlay.sums
	overlay_sums() {
		local d
		for d in "$ROOT"/var/db/repos/rpi4-audio/*/*; do
			[ -d "$d" ] && ls "$d"/*.ebuild >/dev/null 2>&1 || continue
			# its patches (config/portage/patches/<category>/<package>*) count too
			printf '%s %s\n' "$( { (cd "$d" && find . -type f ! -name Manifest -print0 | sort -z | xargs -0 sha256sum)
				cat "$ROOT/etc/portage/patches/${d#"$ROOT"/var/db/repos/*/}"*/*.patch 2>/dev/null; } | sha256sum | cut -c1-16)" \
				"${d#"$ROOT"/var/db/repos/*/}"
		done | sort -k2
	}
	overlay_sums > "$WORK/overlay.sums"
	changed=
	if [ -f "$SUMS" ]; then
		changed=$(grep -vxFf "$SUMS" "$WORK/overlay.sums" | cut -d' ' -f2 | tr '\n' ' ' || true)
		[ -z "$changed" ] || log "Overlay packages changed since the stored build, compiled again: $changed"
	fi

	# Build-host tuning, kept out of the image (stripped again before the snapshot): enough
	# packages at once to keep every core busy through the serial configure steps, and
	# binary packages installed side by side.
	cat >> "$ROOT/etc/portage/make.conf" <<-EOF
	# ode-build-host (begin)
	EMERGE_DEFAULT_OPTS="\${EMERGE_DEFAULT_OPTS} --jobs=$(( JOBS > 3 ? JOBS : 3 )) --load-average=$((JOBS + 1))"
	FEATURES="\${FEATURES} parallel-install"
	EMERGE_DEFAULT_OPTS="\${EMERGE_DEFAULT_OPTS}$(for p in $changed; do printf ' --usepkg-exclude %s' "$p"; done)"
	# ode-build-host (end)
	EOF

	copy_rootfs
	# the stage3 merges /usr: these must still be links after rootfs/ went on top
	for l in bin sbin lib usr/sbin; do
		[ -L "$ROOT/$l" ] || [ ! -e "$ROOT/$l" ] || die "/$l is no longer a symlink after copying rootfs/ (merged /usr broken)"
	done

	[ "$STAGE" = preflight ] || run_hooks compile
	case $STAGE in
	preflight)
		log "Preflight: dry run of everything stage 1 installs (chroot)"
		in_chroot preflight.sh
		log "Preflight passed for the $BOARD_NAME"
		exit 0 ;;
	kernel)
		log "Compiling only the kernel (chroot)"
		KERNEL_ONLY=1 in_chroot build-kernel.sh
		ls -l "$WORK/binpkgs/kernel/"
		log "Done: the kernel for the $BOARD_NAME"
		exit 0 ;;
	esac

	log "Compiling and installing the packages (chroot)"
	in_chroot build-packages.sh
	cp "$WORK/overlay.sums" "$SUMS"
	sed -i '/^# ode-build-host (begin)/,/^# ode-build-host (end)/d' "$ROOT/etc/portage/make.conf"

	if [ "$STAGE" = packages ]; then
		log "Saving the system as $SNAPSHOT"
		# the kernel source and the package caches stay out: the kernel is installed,
		# and the packages are kept separately ($WORK/binpkgs)
		tar -C "$ROOT" --numeric-owner --xattrs --xattrs-include='*' --anchored \
			--exclude='./usr/src/*' --exclude='./var/cache/binpkgs/*' \
			--exclude='./var/cache/distfiles/*' --exclude='./var/tmp/portage/*' \
			--exclude='./proc/*' --exclude='./sys/*' --exclude='./dev/*' --exclude='./run/*' \
			-cf - . | zstd -T0 -10 -q -f -o "$SNAPSHOT"
		ls -l "$SNAPSHOT"
		log "Done: stage 1 for the $BOARD_NAME"
		exit 0
	fi
fi

# ================================================================ stage 2: image
if [ "$STAGE" = image ]; then
	[ -s "$SNAPSHOT" ] || die "no stage-1 snapshot at $SNAPSHOT (run STAGE=packages first)"
	log "Unpacking the stage-1 system ($SNAPSHOT)"
	rm -rf "$ROOT"; mkdir -p "$ROOT"
	zstd -dc "$SNAPSHOT" | tar -C "$ROOT" --numeric-owner --xattrs --xattrs-include='*' -xpf -
	copy_panel
	copy_rootfs
fi
run_hooks prepare
log "Setting the system up (chroot)"
in_chroot configure.sh
run_hooks configured

# ---------------------------------------------------------------- boot partition
# Firmware at the top; this system's kernel, initramfs, device trees, overlays and
# cmdline.txt in slot a/ (config.txt: os_prefix=a/). An update writes slot b/ and
# switches, so the running system is never overwritten.
log "Writing the boot partition"
DISKID=$(od -An -N4 -tx4 /dev/urandom | tr -d ' \n')
BOOTFS=$WORK/bootfs
rm -rf "$BOOTFS"; mkdir -p "$BOOTFS/a/overlays"
for f in $FIRMWARE; do
	[ -e "$ROOT/boot/$f" ] || die "missing /boot/$f: the firmware package did not install it"
	cp "$ROOT/boot/$f" "$BOOTFS/"
done
for f in LICENCE.broadcom; do [ -e "$ROOT/boot/$f" ] && cp "$ROOT/boot/$f" "$BOOTFS/"; done
[ -e "$ROOT/boot/$KIMG" ] || die "missing /boot/$KIMG: the kernel build did not install it"
cp "$ROOT/boot/$KIMG" "$BOOTFS/a/"
ls "$ROOT/boot/$DTB"-*.dtb >/dev/null 2>&1 || die "no $DTB-*.dtb device trees in /boot"
cp "$ROOT/boot/$DTB"-*.dtb "$BOOTFS/a/"
cp -a "$ROOT/boot/overlays/." "$BOOTFS/a/overlays/"
[ -e "$BOOTFS/a/overlays/hifiberry-dacplus.dtbo" ] || die "missing overlays/hifiberry-dacplus.dtbo"
# the firmware only looks for overlays under os_prefix when this README is there
[ -e "$BOOTFS/a/overlays/README" ] || echo "Device tree overlays for ODE" > "$BOOTFS/a/overlays/README"
printf '%s ode.slot=a\n' "$(tr -d '\n' < "$HERE/boot/cmdline.txt")" > "$BOOTFS/a/cmdline.txt"
install -m 0644 "$HERE/boot/config.txt" "$BOOTFS/config.txt"
printf '%s\n' '' '[all]' '# This system: slot a/ or b/. An update writes the other one, then switches here.' \
	'os_prefix=a/' >> "$BOOTFS/config.txt"

# the system runs from RAM (see the initramfs); nothing is mounted from the card.
cat > "$ROOT/etc/fstab" <<EOF
# The system runs from RAM: the initramfs copies ODE_SYSTEM/<slot>/root.sqfs into RAM and
# rpi-persist keeps settings on ODE_DATA. Nothing here is mounted at boot.
# <fs>          <mountpoint>  <type>  <opts>                              <dump> <pass>
LABEL=BOOT      /boot         vfat    noauto,noatime,umask=0077            0 0
EOF

[ -x "$ROOT/var/tmp/initramfs/init" ] || die "the chroot did not assemble the initramfs"
( cd "$ROOT/var/tmp/initramfs" &&
	find . -print0 | cpio --null -o -H newc --owner=0:0 --quiet | gzip -9 ) > "$BOOTFS/a/initramfs8"
mkdir -p "$WORK/manifest.d"; rm -f "$WORK/manifest.d/"*.json
run_hooks boot

# ---------------------------------------------------------------- disk image
# p1 BOOT (FAT32): firmware, config.txt, slots a/ and b/
# p2 ODE_SYSTEM (ext4): a/root.sqfs (and b/ during an update), copied into RAM at boot
# p3 ODE_DATA (ext4): saved settings (persist.tar); grows to fill the card on first boot
log "Assembling the SD card image"
IMG_DIR=$WORK/img
rm -rf "$IMG_DIR"
mkdir -p "$IMG_DIR/system/a" "$IMG_DIR/data"

mkfs.vfat -F 32 -n BOOT -C "$IMG_DIR/boot.img" $((BOOT_MB * 1024)) >/dev/null
mcopy -s -i "$IMG_DIR/boot.img" "$BOOTFS"/* ::/

log "Compressing the system into root.sqfs"
mksquashfs "$ROOT" "$IMG_DIR/system/a/root.sqfs" -noappend -comp xz -b 1M -no-progress -wildcards \
	-e 'boot/*' 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'var/tmp/*' 'usr/src/*' \
	'var/cache/binpkgs/*' 'var/cache/distfiles/*' '.stage3-openrc-done' "${SQFS_EXCLUDE[@]}"
( cd "$IMG_DIR/system/a" && sha256sum root.sqfs > root.sqfs.sha256 )
SQFS_MB=$(( $(stat -c %s "$IMG_DIR/system/a/root.sqfs") / 1048576 + 1 ))
log "root.sqfs: ${SQFS_MB} MB (this much RAM holds the system)"
# about 75 MB; much more means something was left behind (Beta 3 carried 131 MB of compiler packages)
[ "${LEAN_ROOT:-1}" != 1 ] || [ "$SQFS_MB" -le 110 ] || die "root.sqfs is ${SQFS_MB} MB, at most 110 expected: see what is in it"

# room for the next version beside this one during an update, with space to grow
SYSTEM_MB=$(( SQFS_MB * 2 + 384 ))
truncate -s "${SYSTEM_MB}M" "$IMG_DIR/system.img"
mkfs.ext4 -q -L ODE_SYSTEM -m 0 -E root_owner=0:0 -d "$IMG_DIR/system" "$IMG_DIR/system.img"
truncate -s "${DATA_MB}M" "$IMG_DIR/data.img"
mkfs.ext4 -q -L ODE_DATA -m 0 -E root_owner=0:0 -d "$IMG_DIR/data" "$IMG_DIR/data.img"

NAME=ode-$BOARD-$ODE_VERSION
DISK=$OUT/$NAME.img
rm -f "$DISK" "$DISK.xz"
truncate -s $(( 1 + BOOT_MB + SYSTEM_MB + DATA_MB ))M "$DISK"
sfdisk -q "$DISK" <<EOF
label: dos
label-id: 0x$DISKID
start=1MiB, size=${BOOT_MB}MiB, type=c, bootable
start=$(( 1 + BOOT_MB ))MiB, size=${SYSTEM_MB}MiB, type=83
start=$(( 1 + BOOT_MB + SYSTEM_MB ))MiB, type=83
EOF
dd if="$IMG_DIR/boot.img" of="$DISK" bs=1M seek=1 conv=notrunc status=none
dd if="$IMG_DIR/system.img" of="$DISK" bs=1M seek=$(( 1 + BOOT_MB )) conv=notrunc status=none
dd if="$IMG_DIR/data.img" of="$DISK" bs=1M seek=$(( 1 + BOOT_MB + SYSTEM_MB )) conv=notrunc status=none

# ---------------------------------------------------------------- update files
# What a running ODE downloads to update itself: the system (root.sqfs) and the boot
# files (firmware + slot a/, which the Pi writes to whichever slot is free), listed with
# their sizes and SHA-256 in a manifest signed with the project's Ed25519 key. The Pi
# checks the signature against the key built into it, then every file's checksum.
if [ -n "$UPDATE_SIGNING_KEY" ]; then
	log "Writing the signed update files"
	U=ode-$BOARD
	cp "$IMG_DIR/system/a/root.sqfs" "$OUT/$U-root.sqfs"
	tar -C "$BOOTFS" --owner=0 --group=0 --numeric-owner --sort=name -cf "$OUT/$U-boot.tar" \
		--exclude=./config.txt .
	{
		printf '{\n  "format": 1,\n  "board": "%s",\n  "version": "%s",\n  "date": "%s",\n' \
			"$BOARD" "$ODE_VERSION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
		printf '  "notes": "%s",\n' "$RELEASES_URL/tag/$ODE_VERSION"
		printf '  "files": {\n    %s,\n    %s\n  }' \
			"$(file_json root.sqfs "$OUT/$U-root.sqfs")" "$(file_json boot.tar "$OUT/$U-boot.tar")"
		for part in "$WORK/manifest.d/"*.json; do   # from the optional parts (HOOKS_boot)
			[ -f "$part" ] || continue
			k=${part##*/}; printf ',\n  "%s": %s' "${k%.json}" "$(cat "$part")"
		done
		printf '\n}\n'
	} > "$OUT/$U-update.json"
	sign_file "$OUT/$U-update.json"
else
	log "No UPDATE_SIGNING_KEY: skipping the update files"
fi
run_hooks release
rm -rf "$IMG_DIR"

log "Compressing"
xz -T0 -6 "$DISK"
( cd "$OUT" && sha256sum "$NAME.img.xz" > "$NAME.img.xz.sha256" )
log "Done: $DISK.xz"
