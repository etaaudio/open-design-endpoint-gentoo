#!/bin/bash
# Stage 2, in the chroot made by build-packages.sh (or its saved snapshot): install the
# control panel from this checkout and set the system up. Compiles nothing else, so a
# release takes minutes; a package change goes through build-packages.sh first.
set -euo pipefail
source /etc/profile

log() { printf '\n\033[1;34m--> %s\033[0m\n' "$*"; }
OVERLAY=/var/db/repos/rpi4-audio

# ---------------------------------------------------------------- control panel
# Always from source: its files (web/) change without a new version number, so a
# saved binary package of it could be out of date. It has nothing to compile.
log "Installing the control panel from this checkout"
ebuild "$OVERLAY"/www-apps/rpi-audio-web/rpi-audio-web-1.0.ebuild manifest >/dev/null
emerge --usepkg=n --quiet-build www-apps/rpi-audio-web

# ---------------------------------------------------------------- version, board, updates
install -d /usr/share/rpi-audio
echo "$ODE_VERSION" > /usr/share/rpi-audio/version
echo "$BOARD" > /usr/share/rpi-audio/board-id
echo "$UPDATE_URL" > /usr/share/rpi-audio/update-url
[ -s /usr/share/rpi-audio/update-key.pem ] || { echo "no update key in the image" >&2; exit 1; }
rc-update add ode-update-commit default   # finishes an update once the new system is up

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
VERSION="${ODE_VERSION#v}"
VERSION_ID="${ODE_VERSION#v}"
BUILD_ID=$(date -u +%Y%m%d)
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
# Time. The Pi 3 and 4 have no RTC: rpi-persist keeps the time across reboots (see its init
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
for k in /boot/kernels/*/kernel.release; do   # one for each kernel choice (build-packages.sh)
	[ -f "$k" ] || continue
	d=${k%/kernel.release}
	KV=$(cat "$k") /usr/share/rpi-audio/mkinitramfs-tree.sh "/var/tmp/initramfs-${d##*/}"
done
