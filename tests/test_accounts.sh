#!/bin/bash
# Saved settings after an update that numbers the accounts differently (initramfs hook
# accounts.sh). Needs root for chown:  sudo bash tests/test_accounts.sh
# HOOKSH="busybox sh" runs the hook with the initramfs's own shell and tools.
set -euo pipefail
cd "$(dirname "$0")/.."
HOOK=$PWD/rootfs/usr/share/rpi-audio/initramfs/hooks/accounts.sh
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
is() { [ "$2" = "$3" ] && echo "ok   $1" || { echo "FAIL $1: got '$2', want '$3'"; fail=1; }; }
own() { stat -c %u:%g "$T/up/$1"; }
settle() { ${HOOKSH:-sh} -c 'msg() { :; }; HOOKS_accounts=; . "$1"; ids_settle "$2/up" "$2/low" "$2/map"' _ "$HOOK" "$T"; }
# as in a real update: panel 999 -> 249, eta 998 -> 999 (the panel's old number), and
# squeezelite new with eta's old one; "mine" exists only on this Pi, with a taken number
fresh() {
	rm -rf "$T"/{up,low}; mkdir -p "$T"/low/etc "$T"/up/{etc,var/lib/{panel,eta,mine,rpi-persist,eta-rx}}
	printf '%s\n' root:x:0:0::/root:/bin/sh panel:x:249:122::/var/lib/panel:/x eta:x:999:18::/var/lib/eta:/x \
		squeezelite:x:998:998::/var/lib/sq:/x new:x:300:300::/:/x > "$T/low/etc/passwd"
	printf '%s\n' root:x:0: audio:x:18:ode panel:x:122: eta:x:999: squeezelite:x:998: new:x:300: > "$T/low/etc/group"
	echo secret > "$T/up/var/lib/panel/password"; echo x > "$T/up/var/lib/panel/with a space"
	touch "$T/up/var/lib/eta/f" "$T/up/var/lib/mine/f" "$T/up/etc/key" "$T/up/var/lib/rootfile"
	ln -s /nowhere "$T/up/var/lib/panel/link"
	chmod 600 "$T/up/var/lib/panel/password"
	touch "$T/up/var/lib/eta-rx/device_id"; chown 998:18 "$T/up/var/lib/eta-rx/device_id"
	chown -hR 999:999 "$T/up/var/lib/panel"; chown -R 998:998 "$T/up/var/lib/eta"
	chown -R 300:300 "$T/up/var/lib/mine"; chown 0:999 "$T/up/etc/key"
}
saved() {  # the saved accounts, after /init merged the new system's into them
	printf '%s\n' root:x:0:0::/root:/bin/sh panel:x:999:999::/var/lib/panel:/x eta:x:998:18::/var/lib/eta:/x \
		mine:x:300:300::/:/x squeezelite:x:998:998::/var/lib/sq:/x new:x:300:300::/:/x > "$T/up/etc/passwd"
	printf '%s\n' root:x:0: audio:x:18:ode,me panel:x:999: eta:x:998: mine:x:300: squeezelite:x:998: new:x:300: > "$T/up/etc/group"
}
record() { printf '%s\n' "u root 0" "u panel 999" "u eta 998" "g root 0" "g panel 999" "g eta 998" > "$T/up/var/lib/rpi-persist/ids"; }
moved() {
	is "$1: panel password" "$(own var/lib/panel/password)" 249:122
	is "$1: mode kept" "$(stat -c %a "$T/up/var/lib/panel/password")" 600
	is "$1: name with a space" "$(own 'var/lib/panel/with a space')" 249:122
	is "$1: link" "$(own var/lib/panel/link)" 249:122
	is "$1: eta, whose new number was the panel's" "$(own var/lib/eta/f)" "$2"
	is "$1: root's file" "$(own var/lib/rootfile)" 0:0
}

fresh; saved; settle; moved "saved accounts" 999:999
is "group of a root file" "$(own etc/key)" 0:122
is "own account moved off a taken number" "$(own var/lib/mine/f)" 899:899
is "passwd" "$(cut -d: -f1,3,4 "$T/up/etc/passwd" | tr '\n' ' ')" \
	"root:0:0 panel:249:122 eta:999:18 mine:899:899 squeezelite:998:998 new:300:300 "
is "group members kept" "$(grep ^audio "$T/up/etc/group")" audio:x:18:ode,me
a=$(cd "$T/up" && find . -exec stat -c '%n %u %g' {} + | sort; cat "$T/up/etc/passwd"); settle
is "a second start changes nothing" "$(cd "$T/up" && find . -exec stat -c '%n %u %g' {} + | sort; cat "$T/up/etc/passwd")" "$a"
fresh; record; settle; moved "only the list" 999:999
fresh; settle; moved "older settings, no list" 998:998
is "older settings, no list: ETA's identity" "$(own var/lib/eta-rx/device_id)" 999:18
exit $fail
