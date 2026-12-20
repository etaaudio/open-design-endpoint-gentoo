#!/usr/bin/env bash
# Build ODE, a free audio OS (Gentoo arm64, OpenRC), as an SD card image for the Raspberry Pi 4 or 5 (BOARD=rpi4|rpi5)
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
#   IMAGE_HOSTNAME       hostname, also the name every endpoint announces (default: ode)
#   ADMIN_USER           login user in wheel+audio (default: audio)
#   ADMIN_PASSWORD       its password, expired on first login (default: audio)
#   SSH_AUTHORIZED_KEY   an SSH public key for ADMIN_USER
#   ENABLED_ENDPOINTS    endpoint services on at first boot, e.g. "eta-rx roonbridge" (default: eta-rx)
#   WEB_PASSWORD         control panel password, flagged as a default to change (default: ADMIN_PASSWORD)
#   KEEP_PORTAGE_TREE    1 keeps /var/db/repos/gentoo in the image; it then sits in RAM too (default: 0)
#   DATA_MB              initial size of the ODE_DATA settings partition; it grows on first boot (default: 64)
#   GENTOO_MIRROR        default: https://distfiles.gentoo.org
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$HERE/work}
OUT=${OUT:-$HERE/out}
ROOT=$WORK/rootfs
JOBS=${JOBS:-$(nproc)}
IMAGE_HOSTNAME=${IMAGE_HOSTNAME:-ode}
ADMIN_USER=${ADMIN_USER:-audio}
ADMIN_PASSWORD=${ADMIN_PASSWORD:-audio}
WEB_PASSWORD=${WEB_PASSWORD:-$ADMIN_PASSWORD}
ENABLED_ENDPOINTS=${ENABLED_ENDPOINTS:-eta-rx}
SSH_AUTHORIZED_KEY=${SSH_AUTHORIZED_KEY:-}
KEEP_PORTAGE_TREE=${KEEP_PORTAGE_TREE:-0}
DATA_MB=${DATA_MB:-64}
MIRROR=${GENTOO_MIRROR:-https://distfiles.gentoo.org}
ETA_VERSION=${ETA_VERSION:-0.4.5}
BOOT_MB=256

# One image per board, each compiled for its own CPU and with its own kernel.
BOARD=${BOARD:-rpi4}
case $BOARD in
rpi4) BOARD_NAME="Raspberry Pi 4"; MCPU=cortex-a72; DEFCONFIG=bcm2711_defconfig
      KIMG=kernel8.img; KLOCAL=-v8-ode-rt; DTB=bcm2711
      BOOT_FILES="kernel8.img start4.elf fixup4.dat bcm2711-rpi-4-b.dtb" ;;
rpi5) BOARD_NAME="Raspberry Pi 5"; MCPU=cortex-a76; DEFCONFIG=bcm2712_defconfig
      KIMG=kernel_2712.img; KLOCAL=-2712-ode-rt; DTB=bcm2712
      BOOT_FILES="kernel_2712.img bcm2712-rpi-5-b.dtb" ;;   # the Pi 5 boots from its EEPROM
*) printf 'BOARD must be rpi4 or rpi5\n' >&2; exit 1 ;;
esac

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
die() { printf '\033[1;31merror: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run as root (the chroot and file ownership need it)"
for t in curl gpg xz tar git sfdisk mkfs.vfat mkfs.ext4 mcopy truncate od mksquashfs cpio gzip; do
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
# compile for this board's CPU (make.conf is written for the Pi 4's Cortex-A72)
sed -i "s/cortex-a72/${MCPU}/g; s/^# Raspberry Pi 4 (Cortex-A72)/# ${BOARD_NAME} (${MCPU})/" "$ROOT/etc/portage/make.conf"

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

# files that go into the root before packages are installed (units are enabled in the chroot).
# tar, not cp: the stage3 has merged /usr (/usr/sbin is a link to bin), and those links
# must stay; the files belong to root, not to whoever checked out the repository.
tar -C "$HERE/rootfs" --owner=0 --group=0 --numeric-owner -cf - . \
	| tar -C "$ROOT" --keep-directory-symlink --no-overwrite-dir -xpf -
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
	BOARD="$BOARD" BOARD_NAME="$BOARD_NAME" MCPU="$MCPU" DEFCONFIG="$DEFCONFIG" \
	KIMG="$KIMG" KLOCAL="$KLOCAL" DTB="$DTB" \
	/bin/bash /root/chroot-build.sh

cleanup; MOUNTS=()
rm -f "$ROOT/root/chroot-build.sh"

# ---------------------------------------------------------------- 4. boot files, initramfs
log "Writing boot configuration"
DISKID=$(od -An -N4 -tx4 /dev/urandom | tr -d ' \n')
for f in $BOOT_FILES overlays/hifiberry-dacplus.dtbo; do
	[ -e "$ROOT/boot/$f" ] || die "missing /boot/$f: the kernel or firmware package did not install it"
done
install -m 0644 "$HERE/boot/config.txt" "$ROOT/boot/config.txt"
install -m 0644 "$HERE/boot/cmdline.txt" "$ROOT/boot/cmdline.txt"

# the system runs from RAM (see the initramfs); nothing is mounted from the card.
# /boot can be mounted by hand to change config.txt.
cat > "$ROOT/etc/fstab" <<EOF
# The system runs from RAM: the initramfs copies ODE_SYSTEM/root.sqfs into RAM and
# rpi-persist keeps settings on ODE_DATA. Nothing here is mounted at boot.
# <fs>          <mountpoint>  <type>  <opts>                              <dump> <pass>
LABEL=BOOT      /boot         vfat    noauto,noatime,umask=0077            0 0
EOF
rm -f "$ROOT/etc/resolv.conf"   # dhcpcd writes it at boot

[ -x "$ROOT/var/tmp/initramfs/init" ] || die "the chroot did not assemble the initramfs"
( cd "$ROOT/var/tmp/initramfs" &&
	find . -print0 | cpio --null -o -H newc --owner=0:0 --quiet | gzip -9 ) > "$ROOT/boot/initramfs8"

# ---------------------------------------------------------------- 5. disk image
# p1 BOOT (FAT32): firmware, kernel, initramfs
# p2 ODE_SYSTEM (ext4): root.sqfs, the whole system, copied into RAM at boot
# p3 ODE_DATA (ext4): saved settings (persist.tar); grows to fill the card on first boot
log "Assembling the SD card image"
IMG_DIR=$WORK/img
rm -rf "$IMG_DIR"
mkdir -p "$IMG_DIR/system" "$IMG_DIR/data"

mkfs.vfat -F 32 -n BOOT -C "$IMG_DIR/boot.img" $((BOOT_MB * 1024)) >/dev/null
mcopy -s -i "$IMG_DIR/boot.img" "$ROOT"/boot/* ::/

log "Compressing the system into root.sqfs"
mksquashfs "$ROOT" "$IMG_DIR/system/root.sqfs" -noappend -comp xz -b 1M -no-progress -wildcards \
	-e 'boot/*' 'proc/*' 'sys/*' 'dev/*' 'run/*' 'tmp/*' 'var/tmp/*' 'usr/src/*' \
	'var/cache/binpkgs/*' 'var/cache/distfiles/*' 'root/chroot-build.sh' '.stage3-openrc-done'
( cd "$IMG_DIR/system" && sha256sum root.sqfs > root.sqfs.sha256 )
SQFS_MB=$(( $(stat -c %s "$IMG_DIR/system/root.sqfs") / 1048576 + 1 ))
log "root.sqfs: ${SQFS_MB} MB (this much RAM holds the system)"

# room for a second root.sqfs during a future in-place update
SYSTEM_MB=$(( SQFS_MB * 2 + 64 ))
truncate -s "${SYSTEM_MB}M" "$IMG_DIR/system.img"
mkfs.ext4 -q -L ODE_SYSTEM -m 0 -E root_owner=0:0 -d "$IMG_DIR/system" "$IMG_DIR/system.img"
truncate -s "${DATA_MB}M" "$IMG_DIR/data.img"
mkfs.ext4 -q -L ODE_DATA -m 0 -E root_owner=0:0 -d "$IMG_DIR/data" "$IMG_DIR/data.img"

NAME=ode-$BOARD-$(date -u +%Y%m%d)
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
rm -rf "$IMG_DIR"

log "Compressing"
xz -T0 -6 "$DISK"
( cd "$OUT" && sha256sum "$NAME.img.xz" > "$NAME.img.xz.sha256" )
log "Done: $DISK.xz"
