#!/usr/bin/env bash
# ci-store.sh <command> <board>: the build cache, kept in GitHub releases.
#
# Each board's compiled packages and its stage-1 snapshot live in a release named
# packages-<board>: a pre-release, so it never counts as ODE's latest release (which is
# where the Pis look for updates). Release files don't expire the way the Actions cache
# does. Big files go up in parts under GitHub's 2 GB limit. key.txt names the inputs
# (scripts/packages-key.sh) the snapshot was built from; it is written last.
#
#   fetch-packages   -> $WORK/binpkgs/          (exit 3: none stored yet)
#   push-packages    <- $WORK/binpkgs/
#   fetch-snapshot   -> $WORK/rootfs-<board>.tar.zst
#   push-snapshot <key>  <- $WORK/rootfs-<board>.tar.zst, then key.txt
#   key              print the stored key (empty if none)
#
# Needs gh with GH_TOKEN (contents: write).
set -euo pipefail
cmd=$1 board=$2
tag=packages-$board
WORK=${WORK:-work}
PART=1900m

assets() { gh release view "$tag" --json assets -q '.assets[].name' 2>/dev/null || true; }

ensure_release() {
	gh release view "$tag" >/dev/null 2>&1 && return
	gh release create "$tag" --prerelease --title "Build cache: $board" --notes \
		"Compiled packages and the stage-1 system for the $board, used by ODE's image builds. Not an ODE release: download ODE from the latest release instead."
}

upload() {   # <name> <file>: replace the parts of <name>
	local name=$1 file=$2 d a
	d=$(mktemp -d)
	split -b "$PART" -d -a 2 "$file" "$d/$name.part"
	gh release upload "$tag" "$d"/* --clobber
	for a in $(assets | grep "^$name\.part" || true); do   # parts left from a bigger upload
		[ -e "$d/$a" ] || gh release delete-asset "$tag" "$a" -y
	done
	rm -rf "$d"
}

download() {   # <name> <file>: put the parts of <name> back together (1: none)
	local name=$1 out=$2 d
	assets | grep -q "^$name\.part" || return 1
	d=$(mktemp -d)
	gh release download "$tag" -p "$name.part*" -D "$d"
	cat "$d/$name".part* > "$out"
	rm -rf "$d"
}

case $cmd in
fetch-packages)
	mkdir -p "$WORK/binpkgs"
	download binpkgs "$WORK/binpkgs.tar" || { echo "no packages stored for $board yet"; exit 3; }
	sudo tar -C "$WORK/binpkgs" -xf "$WORK/binpkgs.tar"
	rm -f "$WORK/binpkgs.tar"
	sudo du -sh "$WORK/binpkgs" ;;
push-packages)
	ensure_release
	sudo tar -C "$WORK/binpkgs" -cf "$WORK/binpkgs.tar" .
	upload binpkgs "$WORK/binpkgs.tar"
	rm -f "$WORK/binpkgs.tar" ;;
fetch-snapshot)
	download rootfs "$WORK/rootfs-$board.tar.zst" || { echo "no stage-1 snapshot stored for $board"; exit 3; }
	ls -l "$WORK/rootfs-$board.tar.zst" ;;
push-snapshot)
	ensure_release
	upload rootfs "$WORK/rootfs-$board.tar.zst"
	echo "$3" > "$WORK/key.txt"
	gh release upload "$tag" "$WORK/key.txt" --clobber ;;
key)
	assets | grep -qx key.txt && gh release download "$tag" -p key.txt -O - 2>/dev/null || true ;;
*) echo "usage: ci-store.sh fetch-packages|push-packages|fetch-snapshot|push-snapshot <key>|key <board>" >&2; exit 2 ;;
esac
