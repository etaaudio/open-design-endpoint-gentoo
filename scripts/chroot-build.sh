#!/bin/bash
# Runs inside the arm64 stage3 chroot (build.sh copies it to /root and calls it).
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

# ---------------------------------------------------------------- system config
log "Configuring the system"
echo "$IMAGE_HOSTNAME" > /etc/hostname
echo "$BOARD_NAME" > /usr/share/rpi-audio/board   # the banners name the board
/usr/share/rpi-audio/make-banners.sh   # ODE /etc/issue and /etc/motd
# The system's name: ODE, built on Gentoo (ID_LIKE keeps tools that check for Gentoo working)
rm -f /etc/os-release
cat > /etc/os-release <<OSREL
NAME="ODE"
ID=ode
ID_LIKE=gentoo
PRETTY_NAME="ODE (free audio OS for the $BOARD_NAME)"
VERSION_ID=$(date -u +%Y%m%d)
ANSI_COLOR="38;2;199;194;245"
OSREL
ln -sf ../usr/share/zoneinfo/UTC /etc/localtime
printf '0.0 0 0.0\n0\nUTC\n' > /etc/adjtime
sed -i 's/^keymap=.*/keymap="us"/' /etc/conf.d/keymaps

# admin user; root stays locked
groupadd -f wheel
if ! id "$ADMIN_USER" >/dev/null 2>&1; then
	# a name that is already a group (e.g. "audio") gets that group, not a new one
	if getent group "$ADMIN_USER" >/dev/null; then
		useradd -m -g "$ADMIN_USER" -G wheel,audio -s /bin/bash "$ADMIN_USER"
	else
		useradd -m -U -G wheel,audio -s /bin/bash "$ADMIN_USER"
	fi
fi
echo "$ADMIN_USER:$ADMIN_PASSWORD" | chpasswd
chage -d 0 "$ADMIN_USER"
passwd -l root
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/wheel
chmod 0440 /etc/sudoers.d/wheel
if [ -n "$SSH_AUTHORIZED_KEY" ]; then
	install -d -m 0700 -o "$ADMIN_USER" -g "$(id -gn "$ADMIN_USER")" "/home/$ADMIN_USER/.ssh"
	echo "$SSH_AUTHORIZED_KEY" > "/home/$ADMIN_USER/.ssh/authorized_keys"
	chown "$ADMIN_USER:$(id -gn "$ADMIN_USER")" "/home/$ADMIN_USER/.ssh/authorized_keys"
	chmod 0600 "/home/$ADMIN_USER/.ssh/authorized_keys"
fi

# base services (OpenRC)
rc-update add dhcpcd default
rc-update add sshd default
rc-update add dbus default
rc-update add avahi-daemon default
rc-update add chronyd default
rc-update add sysklogd default
# Time. The Pi 4 has no RTC: rpi-persist keeps the time across reboots (see its init
# script) and chrony sets it from the network; hwclock would only fail on /dev/rtc0.
# The Pi 5 has one built in (it keeps time across power-off with the battery fitted):
# hwclock reads it at boot, and chrony keeps it right.
rc-update del swclock boot 2>/dev/null || true
if [ "$BOARD" = rpi5 ]; then
	rc-update add hwclock boot
	printf 'clock="UTC"\nclock_hctosys="YES"\nclock_systohc="YES"\n' > /etc/conf.d/hwclock
	grep -qx rtcsync /etc/chrony/chrony.conf || echo rtcsync >> /etc/chrony/chrony.conf
else
	rc-update del hwclock boot 2>/dev/null || true
fi
rc-update add rpi-persist boot   # the system runs from RAM: keep settings on ODE_DATA

# ETA: the package wrote /etc/eta-rx.conf for this build machine (its port and sound
# card). Drop it: on the Pi, eta-autoconfig detects the port and DAC at every boot,
# before eta-rx starts, so ETA works without running eta-setup.
rm -f /etc/eta-rx.conf /etc/eta-rx.conf.bak
rc-update add eta-autoconfig default
# logs live in RAM too: keep at most 4 x 1 MB of /var/log/messages
sed -i 's/-r 10M:10/-r 1M:3/' /etc/conf.d/sysklogd

# Audio endpoints are installed but off: turn on the ones you use in the control
# panel. ENABLED_ENDPOINTS (OpenRC service names) pre-enables some, e.g. "roonbridge".
for svc in $ENABLED_ENDPOINTS; do
	rc-update add "$svc" default
done
# UPnP: Gentoo's upmpdcli init script reads only /etc/conf.d/upmpdcli; have it load
# the control panel's settings too (upmpdcli takes UPMPD_* from the environment)
[ -e /etc/init.d/upmpdcli ] && ! grep -q /etc/rpi-audio/upmpdcli.conf /etc/conf.d/upmpdcli 2>/dev/null &&
	printf '%s\n' '[ -r /etc/rpi-audio/upmpdcli.conf ] && . /etc/rpi-audio/upmpdcli.conf' >> /etc/conf.d/upmpdcli

# Network: dhcpcd gives eth0 (and wlan0) addresses; the System tab can set a fixed
# address for eth0 (a marked block in /etc/dhcpcd.conf) and turn on Wi-Fi (rpi-wifi).
# The hostname file is the one the panel edits; conf.d/hostname follows it.
printf '# set at build time; the control panel rewrites it\nhostname="%s"\n' "$IMAGE_HOSTNAME" > /etc/conf.d/hostname
install -d -m 0755 /etc/wpa_supplicant

# Performance tab: rpi-tune applies its settings after the endpoints start.
rc-update add rpi-tune default
# The network monitors read traffic: capabilities on the binary instead of root, and only
# the rpi-netmon group (the panel's user, for its browser terminals) may run them.
getent group rpi-netmon >/dev/null || groupadd -r rpi-netmon
usermod -a -G rpi-netmon rpi-audio-web
for b in /usr/sbin/nethogs /usr/bin/bandwhich; do
	[ -x "$b" ] || continue
	chgrp rpi-netmon "$b"
	chmod 0750 "$b"
	setcap 'cap_net_raw,cap_net_admin,cap_sys_ptrace,cap_dac_read_search+ep' "$b"
done

# web control panel on port 80; its password is flagged as a default until changed
rc-update add rpi-audio-web default
printf '%s\n' "$WEB_PASSWORD" | STATE_DIRECTORY=/var/lib/rpi-audio-web \
	/usr/lib/rpi-audio-web/server.py --set-password --default

# ---------------------------------------------------------------- slim down
log "Cleaning up"
rm -rf /var/tmp/portage/* /var/log/portage/* /root/.cache /root/.cargo
rm -f /etc/ssh/ssh_host_*
rm -f /etc/machine-id /var/lib/dbus/machine-id   # regenerated per device at first boot
if [ "$KEEP_PORTAGE_TREE" != 1 ]; then
	rm -rf /var/db/repos/gentoo
fi

# ---------------------------------------------------------------- RAM boot
log "Assembling the initramfs"
/usr/share/rpi-audio/mkinitramfs-tree.sh /var/tmp/initramfs
