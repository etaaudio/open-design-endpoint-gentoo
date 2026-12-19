#!/usr/bin/env bash
# Build a Gentoo arm64 (OpenRC) SD card image for the Raspberry Pi 4 with a DS3231
# real time clock and a set of network audio endpoints.
#
# Run as root on an arm64 Linux host (GitHub's ubuntu-24.04-arm runner, a Pi 5, an
# Ampere box...). An x86_64 host works too if qemu-user-static is registered with
# binfmt_misc, but compiling the Rust packages under emulation takes many hours.
#
# Environment (all optional):
#   JOBS                 parallel jobs (default: nproc)
#   WORK                 scratch dir (default: ./work)        binpkgs/ and distfiles/ in it are reused
#   OUT                  output dir  (default: ./out)
#   IMAGE_HOSTNAME       hostname, also the name every endpoint announces (default: gentoo-audio)
#   ADMIN_USER           login user in wheel+audio (default: audio)
#   ADMIN_PASSWORD       its password, expired on first login (default: audio)
#   SSH_AUTHORIZED_KEY   an SSH public key for ADMIN_USER
#   ENABLED_ENDPOINTS    endpoint services on at first boot, e.g. "roonbridge shairport-sync" (default: none)
#   WEB_PASSWORD         control panel password, flagged as a default to change (default: ADMIN_PASSWORD)
#   KEEP_PORTAGE_TREE    1 keeps /var/db/repos/gentoo in the image (default: 1)
#   GENTOO_MIRROR        default: https://distfiles.gentoo.org
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$HERE/work}
OUT=${OUT:-$HERE/out}
ROOT=$WORK/rootfs
JOBS=${JOBS:-$(nproc)}
IMAGE_HOSTNAME=${IMAGE_HOSTNAME:-gentoo-audio}
ADMIN_USER=${ADMIN_USER:-audio}
ADMIN_PASSWORD=${ADMIN_PASSWORD:-audio}
WEB_PASSWORD=${WEB_PASSWORD:-$ADMIN_PASSWORD}
ENABLED_ENDPOINTS=${ENABLED_ENDPOINTS:-}
SSH_AUTHORIZED_KEY=${SSH_AUTHORIZED_KEY:-}
KEEP_PORTAGE_TREE=${KEEP_PORTAGE_TREE:-1}
MIRROR=${GENTOO_MIRROR:-https://distfiles.gentoo.org}
ETA_VERSION=${ETA_VERSION:-0.4.5}
BOOT_MB=256

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31merror: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root (the chroot and file ownership need it)"
for t in curl gpg xz tar git sfdisk mkfs.vfat mkfs.ext4 mcopy truncate od; do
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

# ---------------------------------------------------------------- 1. stage3
if [ ! -e "$ROOT/.stage3-openrc-done" ]; then
	log "Fetching the latest arm64 OpenRC stage3"
	base=$MIRROR/releases/arm64/autobuilds
	path=$(curl -fsSL "$base/latest-stage3-arm64-openrc.txt" | grep -m1 -E '^[0-9TZ]+/stage3-arm64-openrc-[0-9TZ]+\.tar\.xz' | cut -d' ' -f1)
	[ -n "$path" ] || die "could not find the latest stage3"
	curl -fL --retry 3 -o "$WORK/stage3.tar.xz" "$base/$path"
	curl -fL --retry 3 -o "$WORK/stage3.tar.xz.asc" "$base/$path.asc"

	log "Verifying the stage3 signature (Gentoo release key via WKD)"
	export GNUPGHOME=$WORK/gnupg
	mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
	gpg --batch --auto-key-locate=clear,nodefault,wkd --locate-keys releng@gentoo.org >/dev/null
	gpg --batch --verify "$WORK/stage3.tar.xz.asc" "$WORK/stage3.tar.xz"
	unset GNUPGHOME

	rm -rf "$ROOT"; mkdir -p "$ROOT"
	tar xpf "$WORK/stage3.tar.xz" --xattrs-include='*.*' --numeric-owner -C "$ROOT"
	touch "$ROOT/.stage3-openrc-done"
fi

# ---------------------------------------------------------------- 2. portage config + overlays
log "Installing Portage configuration and overlays"
cp -a "$HERE/config/portage/." "$ROOT/etc/portage/"
sed -i "s/^MAKEOPTS=.*/MAKEOPTS=\"-j${JOBS} -l${JOBS}\"/" "$ROOT/etc/portage/make.conf"

rm -rf "$ROOT/var/db/repos/rpi4-audio"
mkdir -p "$ROOT/var/db/repos"
cp -a "$HERE/overlay" "$ROOT/var/db/repos/rpi4-audio"
# the control panel source lives in web/; its ebuild installs it from files/
mkdir -p "$ROOT/var/db/repos/rpi4-audio/www-apps/rpi-audio-web/files"
cp -a "$HERE/web/." "$ROOT/var/db/repos/rpi4-audio/www-apps/rpi-audio-web/files/"

# ETA ships its own Gentoo overlay inside its source tree
rm -rf "$WORK/eta-src" "$ROOT/var/db/repos/eta"
git clone -q --depth 1 --branch "v$ETA_VERSION" https://github.com/etaaudio/ETA "$WORK/eta-src"
cp -a "$WORK/eta-src/packaging/gentoo" "$ROOT/var/db/repos/eta"

# files that go into the root before packages are installed (units are enabled in the chroot)
cp -a "$HERE/rootfs/." "$ROOT/"
install -m 0755 "$HERE/scripts/chroot-build.sh" "$ROOT/root/chroot-build.sh"

# ---------------------------------------------------------------- 3. build inside the chroot
log "Entering the chroot"
cp -L /etc/resolv.conf "$ROOT/etc/resolv.conf"
mkdir -p "$ROOT/proc"; mount -t proc proc "$ROOT/proc"; MOUNTS+=("$ROOT/proc")
bind /sys "$ROOT/sys"
bind /dev "$ROOT/dev"
bind /run "$ROOT/run"
bind "$WORK/binpkgs" "$ROOT/var/cache/binpkgs"
bind "$WORK/distfiles" "$ROOT/var/cache/distfiles"

chroot "$ROOT" /usr/bin/env -i \
	HOME=/root TERM="${TERM:-dumb}" PATH=/usr/sbin:/usr/bin:/sbin:/bin \
	JOBS="$JOBS" IMAGE_HOSTNAME="$IMAGE_HOSTNAME" ADMIN_USER="$ADMIN_USER" \
	ADMIN_PASSWORD="$ADMIN_PASSWORD" SSH_AUTHORIZED_KEY="$SSH_AUTHORIZED_KEY" \
	WEB_PASSWORD="$WEB_PASSWORD" ENABLED_ENDPOINTS="$ENABLED_ENDPOINTS" \
	KEEP_PORTAGE_TREE="$KEEP_PORTAGE_TREE" \
	/bin/bash /root/chroot-build.sh

cleanup; MOUNTS=()
rm -f "$ROOT/root/chroot-build.sh"

# ---------------------------------------------------------------- 4. boot files, fstab
log "Writing boot configuration"
DISKID=$(od -An -N4 -tx4 /dev/urandom | tr -d ' \n')
for f in kernel8.img start4.elf fixup4.dat bcm2711-rpi-4-b.dtb overlays/i2c-rtc.dtbo; do
	[ -e "$ROOT/boot/$f" ] || die "missing /boot/$f: the kernel or firmware package did not install it"
done
install -m 0644 "$HERE/boot/config.txt" "$ROOT/boot/config.txt"
sed "s/@DISKID@/$DISKID/g" "$HERE/boot/cmdline.txt" > "$ROOT/boot/cmdline.txt"
cat > "$ROOT/etc/fstab" <<EOF
# <fs>                   <mountpoint>  <type>  <opts>                   <dump> <pass>
PARTUUID=$DISKID-01      /boot         vfat    defaults,noatime,umask=0077  0 2
PARTUUID=$DISKID-02      /             ext4    defaults,noatime             0 1
EOF
rm -f "$ROOT/etc/resolv.conf"   # dhcpcd writes it at boot

# ---------------------------------------------------------------- 5. disk image
log "Assembling the SD card image"
IMG_DIR=$WORK/img; rm -rf "$IMG_DIR"; mkdir -p "$IMG_DIR"

# boot partition (FAT32) from /boot
mkfs.vfat -F 32 -n BOOT -C "$IMG_DIR/boot.img" $((BOOT_MB * 1024)) >/dev/null
mcopy -s -i "$IMG_DIR/boot.img" "$ROOT"/boot/* ::/

# root partition (ext4) from everything but /boot and build leftovers
mv "$ROOT/boot" "$IMG_DIR/boot.hold"; mkdir -m 0755 "$ROOT/boot"
rm -f "$ROOT/.stage3-openrc-done"
used=$(du -sm --apparent-size "$ROOT" | cut -f1)
ROOT_MB=$(( used * 13 / 10 + 512 ))
truncate -s "${ROOT_MB}M" "$IMG_DIR/root.img"
mkfs.ext4 -q -L gentoo-root -E root_owner=0:0 -d "$ROOT" "$IMG_DIR/root.img"
rmdir "$ROOT/boot"; mv "$IMG_DIR/boot.hold" "$ROOT/boot"
touch "$ROOT/.stage3-openrc-done"

NAME=gentoo-rpi4-audio-$(date -u +%Y%m%d)
DISK=$OUT/$NAME.img
rm -f "$DISK" "$DISK.xz"
truncate -s $(( 1 + BOOT_MB + ROOT_MB ))M "$DISK"
sfdisk -q "$DISK" <<EOF
label: dos
label-id: 0x$DISKID
start=1MiB, size=${BOOT_MB}MiB, type=c, bootable
start=$(( 1 + BOOT_MB ))MiB, type=83
EOF
dd if="$IMG_DIR/boot.img" of="$DISK" bs=1M seek=1 conv=notrunc status=none
dd if="$IMG_DIR/root.img" of="$DISK" bs=1M seek=$(( 1 + BOOT_MB )) conv=notrunc status=none
rm -rf "$IMG_DIR"

log "Compressing"
xz -T0 -6 "$DISK"
( cd "$OUT" && sha256sum "$NAME.img.xz" > "$NAME.img.xz.sha256" )
log "Done: $DISK.xz"
