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
cargo_template media-sound/tune-bridge tune-bridge-0.2.9.ebuild \
	https://github.com/Tune-Audio/oaat/archive/refs/tags/v0.2.9.tar.gz oaat-0.2.9
cargo_template media-sound/librespot librespot-0.8.0.ebuild \
	https://github.com/librespot-org/librespot/archive/refs/tags/v0.8.0.tar.gz librespot-0.8.0

# Manifests for the local overlay (vendor tarballs are re-hashed on every build)
log "Writing overlay Manifests"
for e in "$OVERLAY"/*/*/*.ebuild; do
	ebuild "$e" manifest >/dev/null
done

# ---------------------------------------------------------------- packages
log "Updating @world"
emerge --update --deep --newuse --with-bdeps=y --quiet-build @world

# The audio path, compiled for the Pi 4's Cortex-A72 (make.conf's -mcpu) instead of
# Gentoo's generic arm64 binaries: everything a sample passes through on its way to
# the DAC, plus Python for the control panel. These builds go to their own package
# cache (binpkgs/cortex-a72), so later builds reuse them and never the generic ones.
AUDIO_PATH="media-libs/alsa-lib media-libs/soxr media-libs/libsamplerate media-libs/flac
	media-libs/opus media-libs/libogg media-libs/libvorbis media-sound/mpg123 media-libs/faad2
	media-libs/libmad media-video/ffmpeg dev-lang/python"
log "Compiling the audio path for the Cortex-A72"
tune=""
for atom in $AUDIO_PATH; do
	installed=$(portageq match / "$atom")
	if [ -z "$installed" ]; then
		tune="$tune $atom"          # not there yet: install it compiled here
		continue
	fi
	for cpv in $installed; do       # there: keep it only if it was compiled for the A72
		grep -q -- '-mcpu=cortex-a72' "/var/db/pkg/$cpv/CFLAGS" 2>/dev/null || tune="$tune =$cpv"
	done
done
if [ -n "$tune" ]; then
	mkdir -p /var/cache/binpkgs/cortex-a72
	# shellcheck disable=SC2086
	PKGDIR=/var/cache/binpkgs/cortex-a72 FEATURES="-getbinpkg" \
		emerge --oneshot --usepkg --quiet-build $tune
fi
for atom in $AUDIO_PATH; do        # report what the image ships
	for cpv in $(portageq match / "$atom"); do
		if grep -q -- '-mcpu=cortex-a72' "/var/db/pkg/$cpv/CFLAGS" 2>/dev/null; then
			echo "  A72  $cpv"
		else
			echo "  generic  $cpv"
		fi
	done
done

log "Installing the kernel, firmware and audio endpoints"
emerge --noreplace --quiet-build @rpi4-audio

# System monitors to compare (Performance tab: browser terminals). bandwhich and
# below have no arm64 keyword in ::gentoo, so they're tried on their own; if one doesn't
# build, the image goes on without it and the panel doesn't offer it.
for p in net-analyzer/bandwhich sys-process/below; do
	emerge --noreplace --quiet-build "$p" || log "WARNING: $p did not build on arm64; left out"
done

log "Installing the Sendspin (Music Assistant) player into /opt/sendspin"
python3 -m venv /opt/sendspin
/opt/sendspin/bin/pip install --no-cache-dir --quiet "sendspin==${SENDSPIN_VERSION}"
id sendspin >/dev/null 2>&1 || useradd -r -d /var/lib/sendspin -s /sbin/nologin -G audio sendspin

# ---------------------------------------------------------------- system config
log "Configuring the system"
echo "$IMAGE_HOSTNAME" > /etc/hostname
/usr/share/rpi-audio/make-banners.sh   # ODE /etc/issue and /etc/motd
# The system's name: ODE, built on Gentoo (ID_LIKE keeps tools that check for Gentoo working)
rm -f /etc/os-release
cat > /etc/os-release <<OSREL
NAME="ODE"
ID=ode
ID_LIKE=gentoo
PRETTY_NAME="ODE (free audio OS for the Raspberry Pi 4)"
VERSION_ID=$(date -u +%Y%m%d)
ANSI_COLOR="38;2;199;194;245"
OSREL
ln -sf ../usr/share/zoneinfo/UTC /etc/localtime
printf '0.0 0 0.0\n0\nUTC\n' > /etc/adjtime
sed -i 's/^keymap=.*/keymap="us"/' /etc/conf.d/keymaps

# admin user; root stays locked
groupadd -f wheel
id "$ADMIN_USER" >/dev/null 2>&1 || useradd -m -G wheel,audio -s /bin/bash "$ADMIN_USER"
echo "$ADMIN_USER:$ADMIN_PASSWORD" | chpasswd
chage -d 0 "$ADMIN_USER"
passwd -l root
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/wheel
chmod 0440 /etc/sudoers.d/wheel
if [ -n "$SSH_AUTHORIZED_KEY" ]; then
	install -d -m 0700 -o "$ADMIN_USER" -g "$ADMIN_USER" "/home/$ADMIN_USER/.ssh"
	echo "$SSH_AUTHORIZED_KEY" > "/home/$ADMIN_USER/.ssh/authorized_keys"
	chown "$ADMIN_USER:$ADMIN_USER" "/home/$ADMIN_USER/.ssh/authorized_keys"
	chmod 0600 "/home/$ADMIN_USER/.ssh/authorized_keys"
fi

# base services (OpenRC)
rc-update add dhcpcd default
rc-update add sshd default
rc-update add dbus default
rc-update add avahi-daemon default
rc-update add chronyd default
rc-update add sysklogd default
# RTC: hwclock reads the DS3231 at boot and writes it back at shutdown (conf.d/hwclock)
rc-update del swclock boot 2>/dev/null || true
rc-update add hwclock boot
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
grep -q /etc/rpi-audio/upmpdcli.conf /etc/conf.d/upmpdcli 2>/dev/null ||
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
