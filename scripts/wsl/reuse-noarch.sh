#!/bin/bash
# Copy the saved binary packages that hold no compiled code from one build's PKGDIR to
# another's: scripts, data, fonts, docs, config, virtual and account packages come out
# the same whichever compiler built them, so a later build can install them instead of
# building them again. Anything with machine code in it (an ELF program or library, a
# Python C extension, a static library) is left behind, to be compiled by the new build.
#
#   scripts/wsl/reuse-noarch.sh <from PKGDIR> <to PKGDIR>
#   e.g. scripts/wsl/reuse-noarch.sh /root/ode/work/binpkgs/cortex-a72 work/binpkgs/cortex-a72
#
# Copies (never links) the .gpkg.tar files, keeping their category/package/ folders.
# Writes reuse-noarch.list in <to>: each package, with "reused", "compiled code" or
# "unreadable". Portage won't see the copies until its index (<to>/Packages) lists them:
# a reuse-noarch.list newer than the index makes build-packages.sh run
# "emaint binhost --fix" before anything is installed. Run it as root in WSL.
# docs/LOCAL-BUILDS.md
set -euo pipefail
FROM=${1:?from PKGDIR} TO=${2:?to PKGDIR}
[ -d "$FROM" ] || { echo "no $FROM"; exit 1; }
mkdir -p "$TO"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
list=$TO/reuse-noarch.list; : > "$list"
n=0 r=0
while IFS= read -r -d '' g; do
	n=$((n + 1)); rel=${g#"$FROM"/}; name=$(basename "$g" .gpkg.tar)
	verdict=reused
	# a package that doesn't open (cut short, or another format) is never reused
	# (the whole listing first, then no pipes: a reader that stops early cuts tar off with
	# SIGPIPE, and pipefail calls that a failure)
	img=
	if members=$(tar -tf "$g" 2>/dev/null); then
		while IFS= read -r m; do case $m in */image.tar*) img=$m; break ;; esac; done <<< "$members"
	fi
	[ -n "$img" ] || verdict=unreadable
	if [ -n "$img" ]; then
		rm -rf "${tmp:?}"/*
		case $img in
			*.zst) dec="zstd -dc" ;; *.xz) dec="xz -dc" ;; *.bz2) dec="bzip2 -dc" ;;
			*.gz) dec="gzip -dc" ;; *.lz4) dec="lz4 -dc" ;; *) dec=cat ;;
		esac
		tar -xOf "$g" "$img" | $dec | tar -xf - -C "$tmp" 2>/dev/null || verdict=unreadable
		# ELF (7f 45 4c 46) or ar archive ("!<arch>"): machine code
		while IFS= read -r -d '' f; do
			m=$(head -c 8 "$f" | od -An -tx1 | tr -d ' \n')
			case $m in 7f454c46*|213c617263683e0a) verdict="compiled code"; break ;; esac
		done < <([ "$verdict" = reused ] && find "$tmp" -type f -print0)
	fi
	if [ "$verdict" = reused ]; then
		mkdir -p "$TO/$(dirname "$rel")"; cp -p "$g" "$TO/$rel"; r=$((r + 1))
	fi
	printf '%s\t%s\n' "$name" "$verdict" >> "$list"
done < <(find "$FROM" -name '*.gpkg.tar' -print0)
echo "$r of $n packages hold no compiled code: copied to $TO (list: $list)"
echo "the next build indexes them before it installs anything (build-packages.sh)"
