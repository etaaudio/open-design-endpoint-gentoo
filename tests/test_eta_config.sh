#!/bin/sh
# eta-config raises the reserved polling core's kernel threads above ETA before it starts, and
# falls back to sleep mode when it can't (a fake machine: ETA_ROOT, ETA_PROCFS, ETA_CHRT).
cd "$(dirname "$0")/.." || exit 1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
is() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', want '$3'"; fail=1; fi; }
mkdir -p "$T/etc/rpi-audio" "$T/sys/devices/system/cpu" "$T/proc/49" "$T/proc/50" "$T/proc/9" "$T/proc/21"
echo rcuc/3 > "$T/proc/49/comm"; echo ktimers/3 > "$T/proc/50/comm"; echo rcuc/2 > "$T/proc/9/comm"; echo rcuc/1 > "$T/proc/21/comm"
printf '#!/bin/sh\necho "$*" >> "%s/log"\nexit $(cat "%s/rc")\n' "$T" "$T" > "$T/chrt"; chmod +x "$T/chrt"
go() {   # go <isolated> <chrt's exit code>
	rm -f "$T/log"; echo "$2" > "$T/rc"; printf '%s\n' "$1" > "$T/sys/devices/system/cpu/isolated"; [ -n "$1" ] || : > "$T/sys/devices/system/cpu/isolated"
	printf 'interface = eth0\nmode = auto\n%s\n' "$3" > "$T/etc/eta-rx.conf"
	ETA_ROOT=$T ETA_PROCFS=$T/proc ETA_CHRT=$T/chrt sh rootfs/usr/lib/rpi-audio/eta-config 2>/dev/null
	log=$(cat "$T/log" 2>/dev/null | tr '\n' ';'); mode=$(sed -n 's/^mode = //p' "$T/etc/eta-rx.conf")
}
go 3 0; is "core 3's threads raised" "$log" "-f -p 81 49;-f -p 81 50;"; is "mode kept" "$mode" auto
go 1-3 0 "poll_cpu = 1"; is "the chosen polling core's" "$log" "-f -p 81 21;"
go 3 1; is "can't raise: sleep mode" "$mode" sleep
go "" 0; is "nothing reserved: nothing raised" "$log$mode" auto
# the identity: from the Pi's serial, the same after the state is lost, kept when there is one
id() { od -An -tx1 "$T/var/lib/eta-rx/device_id" 2>/dev/null | tr -d ' \n'; }
mkdir -p "$T/proc/device-tree"; printf '10000000abcdef12\0' > "$T/proc/device-tree/serial-number"
rm -rf "$T/var"; go "" 0; a=$(id); is "identity: 16 bytes" "${#a}" 32
rm -rf "$T/var"; go "" 0; is "identity: the same after a new card" "$(id)" "$a"
printf '10000000abcdef13\0' > "$T/proc/device-tree/serial-number"; go "" 0; is "identity: kept once there" "$(id)" "$a"
rm -rf "$T/var"; go "" 0; is "identity: another Pi, another one" "$([ "$(id)" != "$a" ]; echo $?)" 0
printf '0000000000000000\0' > "$T/proc/device-tree/serial-number"; rm -rf "$T/var"; go "" 0; is "identity: no serial, ETA makes its own" "$(id)" ""
# direct USB: the setting, ETA stopped first while it holds the DAC, and a DAC left without a driver
mkdir -p "$T/bin" "$T/sys/bus/usb/devices/1-1:1.0" "$T/sys/bus/usb/devices/1-1:1.1/driver" "$T/sys/bus/usb/devices/1-2:1.0"
echo 01 > "$T/sys/bus/usb/devices/1-1:1.0/bInterfaceClass"; echo 01 > "$T/sys/bus/usb/devices/1-1:1.1/bInterfaceClass"; echo 03 > "$T/sys/bus/usb/devices/1-2:1.0/bInterfaceClass"
: > "$T/sys/bus/usb/drivers_probe"
printf '#!/bin/sh\necho "{\\"dac\\":{\\"output\\":\\"$(cat "%s/out")\\",\\"usb_bad\\":0}}"\n' "$T" > "$T/bin/eta-rx"
printf '#!/bin/sh\necho "$*" >> "%s/rclog"\n' "$T" > "$T/bin/rc-service"; chmod +x "$T/bin/"*
echo "ETA_HOG='on'
ETA_USB='on'
ETA_PAIR_ALL='off'" > "$T/etc/rpi-audio/eta-rx.conf"
PATH=$T/bin:$PATH
echo alsa > "$T/out"; go "" 0; is "through ALSA: ETA isn't stopped" "$(cat "$T/rclog" 2>/dev/null)" ""
is "a DAC without a driver gets it back" "$(cat "$T/sys/bus/usb/drivers_probe")" "1-1:1.0"
is "hog and direct USB set" "$(grep -cE '^(hog|usb_direct) = on$' "$T/etc/eta-rx.conf")" 2
is "pairing by itself off" "$(grep -cx 'pair_all = off' "$T/etc/eta-rx.conf")" 1
echo usb > "$T/out"; go "" 0; is "holding the DAC: stopped first" "$(cat "$T/rclog")" "eta-rx stop"
# fetching the network's packets: as chosen, but only on the Pi 4's own port
drv() { mkdir -p "$T/sys/class/net/$1/device"; ln -sfn "../../../bus/x/drivers/$2" "$T/sys/class/net/$1/device/driver"; }
nc() { sed -n 's/^net_collect = //p' "$T/etc/eta-rx.conf"; }
echo alsa > "$T/out"; go "" 0; is "packets: not chosen, not set" "$(nc)" ""
P=$T/etc/rpi-audio/eta-rx.conf; cp "$P" "$T/keep"; echo "ETA_NET_COLLECT='later'" >> "$P"
go "" 0; is "packets: off on an unknown port" "$(nc)" off
for d in smsc95xx lan78xx macb; do drv eth0 $d; go "" 0; is "packets: off with $d (Pi 3, Pi 5)" "$(nc)" off; done
drv wlan0 brcmfmac; drv eth0 bcmgenet; go "" 0; is "packets: later on the Pi 4's port" "$(nc)" later
echo "ETA_INTERFACE='wlan0'" >> "$P"; go "" 0; is "packets: off on Wi-Fi" "$(nc)" off
echo "ETA_MODE='busy'" >> "$P"; go "" 0; is "packets: off on Wi-Fi in busy mode too" "$(nc)" off
cp "$T/keep" "$P"
# another player on: through ALSA, and the choice is kept for when it is off again
mkdir -p "$T/usr/share/rpi-audio-web" "$T/etc/runlevels/default"; cp web/endpoints.json "$T/usr/share/rpi-audio-web/"
usb() { sed -n 's/^usb_direct = //p' "$T/etc/eta-rx.conf"; }
echo alsa > "$T/out"; : > "$T/etc/runlevels/default/eta-rx"; go "" 0; is "only ETA on: direct USB" "$(usb)" on
for s in shairport-sync upmpdcli roonbridge; do
	: > "$T/etc/runlevels/default/$s"; go "" 0; is "$s on: through ALSA" "$(usb)" off
	is "$s on: the choice is kept" "$(grep -c "^ETA_USB='on'" "$T/etc/rpi-audio/eta-rx.conf")" 1
	rm "$T/etc/runlevels/default/$s"; go "" 0; is "$s off again: direct USB" "$(usb)" on
done
# updates from ETA Player: on a Pi 4 or 5 that runs a release from memory
S=$T/usr/share/rpi-audio M=$T/mnt/rpi-ram; mkdir -p "$S" "$M/upper"
up() { sed -n "s/^update_$1 = //p" "$T/etc/eta-rx.conf"; }
cp rootfs/usr/share/rpi-audio/update-key.pem "$S/"; echo rpi4 > "$S/board-id"; echo v2.5.0-beta.1 > "$S/version"
go "" 0; is "updates: ODE says what it is" "$(up system)" "ode-os rpi4 2.5.0-beta.1"
is "updates: the key" "$(up key)" "$(python3 -c 'import base64, sys; print(base64.b64decode(open(sys.argv[1]).read().split("-----")[2])[-32:].hex())' "$S/update-key.pem")"
is "updates: the file's folder" "$([ -d "$M/eta-update" ] && [ ! -e "$M/eta-update/new.trial" ] && up file)" "$M/eta-update/new"
is "updates: only its own command" "$(up command)" "exec sudo -n $(sed -n 's/^eta ALL=(root) NOPASSWD: //p' web/rpi-audio-web.sudoers)"
echo '{}' > "$T/etc/rpi-audio/update-pending.json"; go "" 0; is "updates: on trial" "$([ -e "$M/eta-update/new.trial" ]; echo $?)" 0
rm "$T/etc/rpi-audio/update-pending.json"
echo dev-20261228 > "$S/version"; go "" 0; is "updates: not a development build" "$(up system)" ""
echo v2.5.0 > "$S/version"; echo rpi3 > "$S/board-id"; go "" 0; is "updates: not a Pi 3" "$(up system)" ""
# the linked receiver knows every setting that eta-config writes: it ignores the others, and only its log says so
known=$(sed -n '/^ *\[K_/p' eta-receiver/linux/eta-rx/main.c | grep -o '{ "[a-z_]*"' | tr -d '{ "')
is "the linked eta-receiver is here (git submodule update --init)" "$([ -n "$known" ]; echo $?)" 0
for k in $(grep -o 'set_key [a-z_]*' rootfs/usr/lib/rpi-audio/eta-config | cut -d' ' -f2 | sort -u); do
	is "the receiver knows $k" "$(echo "$known" | grep -cx "$k")" 1
done
exit $fail
