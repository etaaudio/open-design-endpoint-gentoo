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
#   pin              print the stored Gentoo inputs (stage3=, tree=), empty if none
#   push-pin <file>  store them (written with the snapshot: the inputs it was built from)
#   index            print the list of stored package files (binpkgs-index.txt)
#   await-kernel <min>  (CI, in the background) wait for this run's kernel job, then put
#                    its kernel in $WORK/binpkgs/kernel and mark $WORK/binpkgs/.side/kernel.*
#
# STORE (default packages) names the releases: a branch's test runs use packages-test,
# so they never touch the packages that releases are made from.
# Needs gh with GH_TOKEN (contents: write).
set -euo pipefail
cmd=$1 board=$2
tag=${STORE:-packages}-$board
WORK=${WORK:-work}
mkdir -p "$WORK"   # a fresh runner has none
PART=1900m

assets() { gh release view "$tag" --json assets -q '.assets[].name' 2>/dev/null || true; }

ensure_release() {
	gh release view "$tag" >/dev/null 2>&1 && return
	gh release create "$tag" --prerelease --title "Build cache: $board${STORE:+ ($STORE)}" --notes \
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
	# .side/: this run's hand-over from the parallel kernel job, not worth keeping
	sudo tar -C "$WORK/binpkgs" --exclude=./.side -cf "$WORK/binpkgs.tar" .
	upload binpkgs "$WORK/binpkgs.tar"
	# what is in it, so a parallel job can see what's cached without the whole download
	sudo find "$WORK/binpkgs" -path "$WORK/binpkgs/.side" -prune -o -type f -printf '%P\n' \
		| sort > "$WORK/binpkgs-index.txt"
	gh release upload "$tag" "$WORK/binpkgs-index.txt" --clobber
	rm -f "$WORK/binpkgs.tar" ;;
fetch-snapshot)
	download rootfs "$WORK/rootfs-$board.tar.zst" || { echo "no stage-1 snapshot stored for $board"; exit 3; }
	ls -l "$WORK/rootfs-$board.tar.zst" ;;
push-snapshot)
	ensure_release
	upload rootfs "$WORK/rootfs-$board.tar.zst"
	echo "$3" > "$WORK/key.txt"
	gh release upload "$tag" "$WORK/key.txt" --clobber ;;
key|pin|index)
	f=$cmd.txt; [ "$cmd" = index ] && f=binpkgs-index.txt
	assets | grep -qx "$f" && gh release download "$tag" -p "$f" -O - 2>/dev/null || true ;;
await-kernel)
	# the kernel job uploads artifact side-<board>-kernel: its kernel tar and kernel.done,
	# or kernel.failed. Available while this run is still going.
	sudo rm -rf "$WORK/binpkgs/.side"
	end=$(( $(date +%s) + ${3:-240} * 60 ))
	while [ "$(date +%s)" -lt "$end" ]; do
		id=$(gh api "repos/$GH_REPO/actions/runs/$GITHUB_RUN_ID/artifacts?name=side-$board-kernel" \
			-q '.artifacts[0].id // empty' 2>/dev/null || true)
		if [ -n "$id" ]; then
			d=$(mktemp -d)
			gh api "repos/$GH_REPO/actions/artifacts/$id/zip" > "$d/a.zip"
			( cd "$d" && unzip -q a.zip && rm a.zip )
			sudo mkdir -p "$WORK/binpkgs/kernel" "$WORK/binpkgs/.side"
			for t in "$d"/*.tar; do
				[ -e "$t" ] || continue
				sudo cp "$t" "$WORK/binpkgs/kernel/.${t##*/}.part"   # whole files only
				sudo mv "$WORK/binpkgs/kernel/.${t##*/}.part" "$WORK/binpkgs/kernel/${t##*/}"
			done
			for m in kernel.done kernel.failed; do
				[ -e "$d/$m" ] && sudo touch "$WORK/binpkgs/.side/$m"
			done
			echo "$(date -u +%H:%M:%S) kernel job handed over: $(ls "$d" | tr '\n' ' ')"
			rm -rf "$d"
			exit 0
		fi
		sleep 60
	done
	echo "gave up waiting for the kernel job" ;;
push-pin)
	ensure_release
	d=$(mktemp -d)   # not $WORK/pin.txt: the build wrote that one, as root
	cp "$3" "$d/pin.txt"
	gh release upload "$tag" "$d/pin.txt" --clobber
	rm -rf "$d" ;;
*) echo "usage: ci-store.sh fetch-packages|push-packages|fetch-snapshot|push-snapshot <key>|key|pin|push-pin <file>|index <board>" >&2; exit 2 ;;
esac
