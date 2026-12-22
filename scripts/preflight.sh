#!/bin/bash
# Preflight, in the stage-1 chroot (build.sh STAGE=preflight): everything stage 1 is going
# to install must resolve before hours of compiling start. Catches, in minutes, the kinds
# of failure that used to surface hours into a build: masked or keyword-less packages,
# licences, ebuilds gone from Gentoo, missing or broken Manifests, USE requirements
# (busybox[static] needing a static libcrypt), and the control panel's install layout.
# Nothing is compiled.
set -euo pipefail
source /etc/profile
log() { printf '\n\033[1;34m--> %s\033[0m\n' "$*"; }
fail=0
bad() { printf '\033[1;31mPREFLIGHT: %s\033[0m\n' "$*" >&2; fail=1; }

if [ -e /var/db/repos/gentoo/.ode-tree ]; then
	log "Gentoo tree pinned at $(cat /var/db/repos/gentoo/.ode-tree)"
else
	log "Syncing the Gentoo tree"
	emerge-webrsync -q
fi
eselect profile set default/linux/arm64/23.0

log "Overlay Manifests (every ebuild's sources fetched and hashed)"
for e in /var/db/repos/rpi4-audio/*/*/*.ebuild /var/db/repos/eta/*/*/*.ebuild; do
	[ -e "$e" ] || continue
	ebuild "$e" manifest >/dev/null 2>&1 || bad "Manifest failed: ${e#/var/db/repos/}"
done
# the repositories must be valid as Portage sees them (repos.conf, layout, masters)
for r in gentoo rpi4-audio eta; do
	portageq get_repo_path / "$r" >/dev/null || bad "repository $r is not configured"
done

# What stage 1 installs: the system rebuilt for the CPU, every package set (the image's
# and the add-on modules'), the tools the kernel build and the Rust templates need.
sets=()
for s in /etc/portage/sets/*; do [ -f "$s" ] && sets+=("@${s##*/}"); done
extra=(sys-kernel/raspberrypi-sources sys-devel/bc app-alternatives/lex app-alternatives/yacc
	dev-libs/elfutils app-portage/pycargoebuild dev-lang/rust-bin)
log "Resolving @world, ${sets[*]} and the build tools"
pretend() {   # <what> <emerge args...>
	local what=$1; shift
	local out
	if ! out=$(emerge --pretend --quiet --color=n --usepkg=n "$@" 2>&1); then
		printf '%s\n' "$out" | tail -n 60 >&2
		bad "$what does not resolve"
	fi
}
pretend "@world" --update --deep --newuse --with-bdeps=y @world
for s in "${sets[@]}"; do pretend "$s" --noreplace "$s"; done
pretend "the build tools" --noreplace "${extra[@]}"
# and all together, as one install, so conflicts between them show too
pretend "everything together" --update --deep --newuse --with-bdeps=y @world "${sets[@]}" "${extra[@]}"

# The control panel is installed for real (no compiling: Python files and an init
# script): every module must land next to server.py, which imports them.
log "Installing the control panel (layout check)"
if emerge --oneshot --nodeps --quiet --color=n www-apps/rpi-audio-web >/tmp/panel.log 2>&1; then
	contents=$(cat /var/db/pkg/www-apps/rpi-audio-web-*/CONTENTS)
	server=$(awk '$1 == "obj" && $2 ~ /\/server\.py$/ {print $2}' <<<"$contents" | head -n1)
	if [ -z "$server" ]; then
		bad "the control panel installs no server.py"
	else
		dir=${server%/*}
		for m in /var/db/repos/rpi4-audio/www-apps/rpi-audio-web/files/*.py; do
			[ -e "$m" ] || continue
			[ -f "$dir/${m##*/}" ] || bad "control panel: ${m##*/} is not next to server.py ($dir)"
		done
		python3 -c "import ast,sys; [ast.parse(open(f).read(), f) for f in sys.argv[1:]]" "$dir"/*.py \
			|| bad "control panel: installed Python does not parse"
	fi
else
	tail -n 40 /tmp/panel.log >&2
	bad "the control panel (www-apps/rpi-audio-web) does not install"
fi

[ "$fail" = 0 ] || { echo "preflight failed" >&2; exit 1; }
log "Preflight passed"
