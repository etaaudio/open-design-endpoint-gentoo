# Saved settings follow their accounts (a hook sourced by /init; busybox sh). An account's
# number can differ between two versions of ODE, and persist.tar keeps numbers, so after an
# update a service could be locked out of its own files (the control panel then refuses
# every password). Here the running system's numbers win: the saved passwd and group take
# them, and saved files move from the old number to the new one, by account name.
#
# The old numbers come from the saved passwd and group, or, when those were never changed
# and so not saved, from var/lib/rpi-persist/ids (rpi-persist save writes it). Settings
# saved before there was such a list: what is in an account's home directory is its own.

# <record> <saved file or ''> <the system's file> <u|g>: "<u|g> <old> <new>" per changed number
ids_map() {
	[ -f "$1" ] || set -- /dev/null "$2" "$3" "$4"
	[ -f "$2" ] || set -- "$1" /dev/null "$3" "$4"
	awk -v k="$4" -v saved="$2" -v sys="$3" '
		FILENAME == sys { split($0, f, ":"); new[f[1]] = f[3]; used[f[3]] = 1; next }
		FILENAME == saved { split($0, f, ":"); old[f[1]] = f[3]; used[f[3]] = 1; own = 1; next }
		$1 == k { rec[$2] = $3 }
		END {
			if (!own) for (n in rec) if (n in new) old[n] = rec[n]
			for (n in new) taken[new[n]] = 1
			free = 899
			for (n in old) {
				if (n in new) to = new[n]
				else if (old[n] in taken) {   # only in the saved list, and its number is gone
					while (free in used) free--
					to = free; used[free] = 1
				} else to = old[n]
				if (to != old[n]) print k, old[n], to
			}
		}' "$3" "$2" "$1"
}

# <map> <passwd or group> <field of the user number, or 0> <field of the group number>:
# the file with its new numbers. Lines are matched by name first: after the merge in /init,
# an account new in this version can have the number an older account is leaving.
ids_accounts() {
	awk -F: -v OFS=: -v uf="$3" -v gf="$4" -v map="$1" -v sys="$5" '
		FILENAME == map { split($0, m, " "); to[m[1], m[2]] = m[3]; next }
		FILENAME == sys { u[$1] = $3; g[$1] = $4; have[$1] = 1; next }
		{
			if ($1 in have) { $3 = u[$1]; if (uf) $4 = g[$1] }
			else {
				if (uf && ("u", $uf) in to) $uf = to["u", $uf]
				if (("g", $gf) in to) $gf = to["g", $gf]
			}
			print
		}' "$1" "$5" "$2"
}

# <map>, "<uid> <gid> <path>" lines on stdin: "<uid>:<gid> <path>" for files that change
ids_files() {
	awk -v map="$1" '
		BEGIN { while ((getline l < map) > 0) { split(l, m, " "); to[m[1], m[2]] = m[3] } }
		{
			u = ("u", $1) in to ? to["u", $1] : $1
			g = ("g", $2) in to ? to["g", $2] : $2
			if (u == $1 && g == $2) next
			p = $0; sub(/^[0-9]+ [0-9]+ /, "", p)
			print u ":" g " " p
		}'
}

ids_list() { find "$1" -exec stat -c '%u %g %n' {} +; }

ids_settle() {
	up=${1:-/ram/upper} low=${2:-/lower} map=${3:-/ram/ids.map}
	rec=$up/var/lib/rpi-persist/ids
	if [ -f "$rec" ] || [ -f "$up/etc/passwd" ]; then
		ids_map "$rec" "$up/etc/passwd" "$low/etc/passwd" u > "$map"
		ids_map "$rec" "$up/etc/group" "$low/etc/group" g >> "$map"
		if [ -s "$map" ]; then
			msg "accounts have new numbers; moving their saved files"
			ids_list "$up" | ids_files "$map" | while read -r own p; do chown -h "$own" "$p"; done
			for f in passwd group; do
				[ -f "$up/etc/$f" ] || continue
				uf=0 gf=3; [ "$f" = passwd ] && uf=3 gf=4
				ids_accounts "$map" "$up/etc/$f" $uf $gf "$low/etc/$f" > "$map.new" &&
					[ -s "$map.new" ] && cat "$map.new" > "$up/etc/$f"
			done
		fi
		rm -f "$map" "$map.new"
	fi
	[ ! -f "$rec" ] || return 0
	# no list yet: nobody but root and the account itself owns anything in its home
	while IFS=: read -r name _ uid gid _ home _; do
		[ "$name" != eta ] || home=/var/lib/eta-rx   # its state (DEVICE_ID, pairings) isn't in its home
		case $home in /var/lib/?*|/var/cache/?*) ;; *) continue ;; esac
		[ -d "$up$home" ] && [ ! -L "$up$home" ] || continue
		ids_list "$up$home" | awk -v u="$uid" '
			$1 >= 100 && $1 != u { sub(/^[0-9]+ [0-9]+ /, ""); print }' |
			while read -r p; do chown -h "$uid:$gid" "$p"; done
	done < "$low/etc/passwd"
}
HOOKS_accounts="$HOOKS_accounts ids_settle"   # before addons.sh adds the add-ons' accounts
