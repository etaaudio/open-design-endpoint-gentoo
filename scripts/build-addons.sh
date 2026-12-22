#!/usr/bin/env bash
# Build ODE's add-on modules for one board, from the stage-1 binary packages. build.sh
# runs it (STAGE=image or all) once the system is final; docs/ADDONS.md has the design.
#
# For each add-on in addons/catalog:
#   1. an overlay over the finished system ($ROOT, read-only) catches every change
#   2. in it: emerge --usepkgonly the add-on's set (config/portage/sets/ode-addon-<id>,
#      or the catalog's fallback atoms), plus addons/<id>/rootfs and post-install.sh
#   3. the overlay's upper layer, minus build leftovers and anything that would change
#      the system rather than add to it, is the module: $OUT/ode-<board>-addon-<id>.sqfs
# Then ode-<board>-addons.json lists them (size, SHA-256, packages) for this version
# ("base"), signed like the update manifest when UPDATE_SIGNING_KEY is set.
#
# Environment (from build.sh): ROOT WORK OUT BOARD ODE_VERSION RELEASES_URL, optional
# UPDATE_SIGNING_KEY JOBS, and ADDONS: "all" (default), "none", or a list of ids.
# An add-on that can't be built (no binary package) is left out with a warning.
set -euo pipefail
: "${ROOT:?}" "${WORK:?}" "${OUT:?}" "${BOARD:?}" "${ODE_VERSION:?}" "${RELEASES_URL:?}"
HERE=$(cd "$(dirname "$0")/.." && pwd)
CATALOG=$HERE/addons/catalog
ADDONS=${ADDONS:-all}
JOBS=${JOBS:-$(nproc)}
A=$WORK/addons
# configure.sh deletes the Gentoo tree from the system; build.sh keeps a hard-linked copy
TREE=$WORK/addon-tree
[ -d "$TREE/profiles" ] || TREE=$ROOT/var/db/repos/gentoo

log() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mwarning: %s\033[0m\n' "$*" >&2; [ -z "${GITHUB_ACTIONS:-}" ] || echo "::warning::$*"; }

[ "$ADDONS" = none ] && exit 0
if [ ! -d "$TREE/profiles" ]; then
	warn "no Gentoo tree for the add-on builds (KEEP_PORTAGE_TREE or $WORK/addon-tree): add-ons skipped"
	exit 0
fi
command -v mksquashfs >/dev/null || { warn "no mksquashfs: add-ons skipped"; exit 0; }

MOUNTS=()
umount_all() {
	local i
	for ((i=${#MOUNTS[@]}-1; i>=0; i--)); do
		umount -R "${MOUNTS[$i]}" 2>/dev/null || umount -lR "${MOUNTS[$i]}" 2>/dev/null || true
	done
	MOUNTS=()
}
trap umount_all EXIT
rbind() { mkdir -p "$2"; mount --rbind "$1" "$2"; mount --make-rslave "$2"; MOUNTS+=("$2"); }

atoms_for() { awk -v id="$1" '!/^#/ && $1 == id { $1 = ""; print }' "$CATALOG"; }

# what the add-on root must not keep: build leftovers, and changes to the system itself
prune() {   # <upper dir>
	local up=$1 p
	# overlayfs bookkeeping: whiteouts (char 0:0) mean "deleted from the system"; an
	# add-on only adds
	find "$up" -type c -print0 | while IFS= read -r -d '' p; do
		[ "$(stat -c %t:%T "$p")" = 0:0 ] && rm -f "$p"
	done
	( cd "$up" && rm -rf ./etc/portage ./var/db/repos ./var/cache/binpkgs ./var/cache/distfiles \
		./var/cache/edb ./var/tmp ./var/log/portage ./var/log/emerge.log ./var/log/emerge-fetch.log \
		./tmp ./run ./root ./var/lib/portage \
		./etc/ld.so.cache ./etc/profile.env ./etc/csh.env ./etc/resolv.conf ./usr/share/info/dir \
		./usr/src ./boot )
	# files the system already has: changing them would differ from what ODE tested, and
	# several add-ons would fight over them. Accounts are the exception: the Pi merges them.
	( cd "$up" && find . ! -type d -print0 ) | while IFS= read -r -d '' p; do
		p=${p#./}
		case $p in etc/passwd|etc/group|etc/shadow|etc/gshadow) continue ;; esac
		if [ -e "$ROOT/$p" ] || [ -L "$ROOT/$p" ]; then
			echo "    left out (the system's own file): /$p"
			rm -f "$up/$p"
		fi
	done
	# directories the system has, now empty: not needed as parents of anything
	( cd "$up" && find . -mindepth 1 -depth -type d -print0 ) | while IFS= read -r -d '' p; do
		p=${p#./}
		[ -d "$ROOT/$p" ] && rmdir "$up/$p" 2>/dev/null || true
	done
	# (overlayfs's own trusted.* xattrs, e.g. opaque directories, stay out of the module:
	# mksquashfs -xattrs-exclude below; an add-on never hides the system's files)
}

build_one() {   # <id>
	local id=$1 d=$A/$1 set atoms
	rm -rf "${d:?}"; mkdir -p "$d/upper" "$d/work" "$d/root"
	mount -t overlay overlay -o "lowerdir=$ROOT,upperdir=$d/upper,workdir=$d/work" "$d/root"
	MOUNTS+=("$d/root")
	local R=$d/root
	set=$HERE/config/portage/sets/ode-addon-$id
	mkdir -p "$R/etc/portage/sets"
	if [ -f "$set" ]; then
		cp "$set" "$R/etc/portage/sets/ode-addon-$id"
	else
		atoms=$(atoms_for "$id")
		[ -n "${atoms// /}" ] || { warn "add-on $id: no set and no fallback atoms"; return 1; }
		printf '%s\n' $atoms > "$R/etc/portage/sets/ode-addon-$id"
	fi
	[ -d "$HERE/addons/$id/rootfs" ] &&
		tar -C "$HERE/addons/$id/rootfs" --owner=0 --group=0 --numeric-owner -cf - . |
			tar -C "$R" --keep-directory-symlink --no-overwrite-dir -xpf -
	mkdir -p "$R/proc"; mount -t proc proc "$R/proc"; MOUNTS+=("$R/proc")
	rbind /sys "$R/sys"
	rbind /dev "$R/dev"
	rbind "$TREE" "$R/var/db/repos/gentoo"
	rbind "$WORK/binpkgs" "$R/var/cache/binpkgs"
	rbind "$WORK/distfiles" "$R/var/cache/distfiles"
	cp -L /etc/resolv.conf "$R/etc/resolv.conf"
	[ -f "$HERE/addons/$id/post-install.sh" ] && install -m 0755 "$HERE/addons/$id/post-install.sh" "$R/root/post-install.sh"
	local rc=0
	chroot "$R" /usr/bin/env -i HOME=/root TERM="${TERM:-dumb}" PATH=/usr/sbin:/usr/bin:/sbin:/bin \
		/bin/bash -c "source /etc/profile
			emerge --usepkgonly --noreplace --quiet --jobs=$JOBS --load-average=$JOBS @ode-addon-$id || exit 3
			if [ -x /root/post-install.sh ]; then /root/post-install.sh || exit 4; fi
			env-update >/dev/null 2>&1 || true" || rc=$?
	umount_all
	case $rc in
	0) ;;
	3) warn "add-on $id: emerge --usepkgonly failed (are its binary packages built in stage 1?)"; return 1 ;;
	*) warn "add-on $id: its post-install step failed ($rc)"; return 1 ;;
	esac

	prune "$d/upper"
	if ! ls "$d/upper/var/db/pkg"/*/* >/dev/null 2>&1 && [ ! -f "$HERE/addons/$id/post-install.sh" ]; then
		warn "add-on $id: nothing to add (is it part of the system already?)"
		return 1
	fi
	local sq=$OUT/ode-$BOARD-addon-$id.sqfs
	mksquashfs "$d/upper" "$sq" -noappend -comp xz -b 1M -no-progress -quiet \
		-xattrs-exclude '^trusted\.' >/dev/null
	( cd "$d/upper/var/db/pkg" 2>/dev/null && ls -d */* ) > "$d/packages" || : > "$d/packages"
	echo "    $(( $(stat -c %s "$sq") / 1024 )) KiB: $(tr '\n' ' ' < "$d/packages")"
	rm -rf "${d:?}/upper" "${d:?}/work" "${d:?}/root"
}

ids=$(awk '!/^#/ && NF { print $1 }' "$CATALOG")
[ "$ADDONS" = all ] || ids=$ADDONS
BUILT=()
for id in $ids; do
	awk -v id="$id" '!/^#/ && $1 == id { f = 1 } END { exit !f }' "$CATALOG" ||
		{ warn "add-on $id is not in addons/catalog"; continue; }
	log "Add-on $id"
	if build_one "$id"; then BUILT+=("$id"); else umount_all; rm -f "$OUT/ode-$BOARD-addon-$id.sqfs"; fi
done

# ---------------------------------------------------------------- the signed list
M=$OUT/ode-$BOARD-addons.json
{
	printf '{\n  "format": 1,\n  "board": "%s",\n  "base": "%s",\n  "date": "%s",\n  "addons": {' \
		"$BOARD" "$ODE_VERSION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
	sep=
	for id in "${BUILT[@]}"; do
		f=$OUT/ode-$BOARD-addon-$id.sqfs
		pk=$(sed 's/.*/"&"/' "$A/$id/packages" | paste -sd, -)
		printf '%s\n    "%s": {"url": "%s", "size": %s, "sha256": "%s", "packages": [%s]}' "$sep" "$id" \
			"$RELEASES_URL/download/$ODE_VERSION/${f##*/}" "$(stat -c %s "$f")" \
			"$(sha256sum "$f" | cut -d' ' -f1)" "$pk"
		sep=,
	done
	printf '\n  }\n}\n'
} > "$M"
log "Add-ons for the $BOARD: ${BUILT[*]:-none}"
if [ -n "${UPDATE_SIGNING_KEY:-}" ]; then
	keyfile=$(mktemp); chmod 600 "$keyfile"
	printf '%s\n' "$UPDATE_SIGNING_KEY" > "$keyfile"
	openssl pkeyutl -sign -rawin -inkey "$keyfile" -in "$M" -out "$M.sig"
	rm -f "$keyfile"
	openssl pkeyutl -verify -pubin -inkey "$ROOT/usr/share/rpi-audio/update-key.pem" -rawin \
		-in "$M" -sigfile "$M.sig" >/dev/null ||
		{ echo "error: the add-on list's signature does not match the key built into the image" >&2; exit 1; }
else
	warn "no UPDATE_SIGNING_KEY: $M is unsigned, so no Pi will install from it"
fi
rm -rf "${A:?}"
