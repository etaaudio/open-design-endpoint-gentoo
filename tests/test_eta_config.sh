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
exit $fail
