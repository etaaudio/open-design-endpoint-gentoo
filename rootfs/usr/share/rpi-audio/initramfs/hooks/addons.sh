# ODE add-ons in the initramfs (a hook sourced by /init; busybox sh). docs/ADDONS.md.
#
# ODE_DATA/addons/installed lists the add-on modules the panel installed, one per line:
#   <id> <base version> <sha256> <size> <file>
# Each one made for the running version (/lower/usr/share/rpi-audio/version) is checked
# against its SHA-256 (recorded only after the signed list vouched for it), loop-mounted
# read-only straight from the card (no RAM copy) and stacked above the system as another
# lower layer of the root overlay. ODE_DATA then stays mounted read-only at
# /mnt/rpi-ram/data; rpi-persist remounts it to save settings.
#
# Modules made for another version are left out: after an update, the panel's ode-addons
# service fetches the matching ones (addons.py refresh).

ADDON_LOWER=   # "/ram/addons/<id>:..." to put in front of the overlay's lowerdir
ADDON_DIRS=

addons_mount() {   # ODE_DATA is mounted at /ram/data
	rec=/ram/data/addons/installed
	[ -s "$rec" ] || return 0
	version=$(cat /lower/usr/share/rpi-audio/version 2>/dev/null)
	mkdir -p /ram/addons
	: > /ram/addons/stacked
	while read -r id base sum size file; do
		case $id in ''|\#*) continue ;; esac
		case $file in */*|.*|'') continue ;; esac
		[ "$base" = "$version" ] || continue      # another version's: refreshed after boot
		f=/ram/data/addons/$file
		if [ ! -f "$f" ] || [ "$(stat -c %s "$f")" != "$size" ]; then
			msg "add-on $id: $file is missing or the wrong size; left out"
			continue
		fi
		if [ "$(sha256sum "$f" | cut -d' ' -f1)" != "$sum" ]; then
			msg "add-on $id: checksum mismatch (the SD card may be damaged); left out"
			continue
		fi
		mkdir -p "/ram/addons/$id"
		if ! mount -t squashfs -o loop,ro,nodev "$f" "/ram/addons/$id"; then
			msg "add-on $id: cannot mount $file; left out"
			continue
		fi
		ADDON_LOWER="/ram/addons/$id:$ADDON_LOWER"
		ADDON_DIRS="$ADDON_DIRS /ram/addons/$id"
		echo "$id $base $sum" >> /ram/addons/stacked
		msg "add-on $id ($base)"
	done < "$rec"
}

# After the saved settings are in the upper layer: the add-ons' accounts join the saved
# ones (as the system's do, in /init), and copies of add-on files that a live install
# made under /etc and /var while the module wasn't stacked yet are dropped where the
# module has the same file, so a newer module's version shows through.
addons_settle() {
	for m in $ADDON_DIRS; do
		for f in passwd shadow group gshadow; do
			[ -f "$m/etc/$f" ] || continue
			if [ ! -f "/ram/upper/etc/$f" ]; then
				mkdir -p /ram/upper/etc
				cp -p "/lower/etc/$f" "/ram/upper/etc/$f" || continue
			fi
			merge_accounts "$f" "$m/etc/$f"
		done
		( cd "$m" && find etc var -type f 2>/dev/null ) | while read -r p; do
			case $p in etc/passwd|etc/shadow|etc/group|etc/gshadow) continue ;; esac
			[ -f "/ram/upper/$p" ] && cmp -s "$m/$p" "/ram/upper/$p" && rm -f "/ram/upper/$p"
		done
	done
}

# hook points (init): after the settings are restored, and after the accounts are merged
addons_data() {
	addons_mount
	LOWER=$ADDON_LOWER$LOWER
	[ -z "$ADDON_DIRS" ] || KEEP_DATA=1   # their modules are mounted from ODE_DATA
}
HOOKS_data="$HOOKS_data addons_data"
HOOKS_accounts="$HOOKS_accounts addons_settle"
