#!/bin/sh
# Puts Gentoo's signing key for one of these addresses into $GNUPGHOME: from openpgpkey.gentoo.org as gpg does it (WKD) or,
# when that server is down, the same key from gentoo.org itself (WKD's "direct" place, which gpg doesn't try by itself).
# The caller still checks the signature.
set -eu
case "$1" in          # the file name is WKD's hash of the name before the @
releng@gentoo.org)       h=wtktzo4gyuhzu8a4z5fdj3fgmr1u6tob ;;
repomirrorci@gentoo.org) h=9tik1tjkx1fe3wke63tpd7iikyogfbtq ;;
*) echo "gentoo-key: no such key: $1" >&2; exit 1 ;;
esac
timeout 60 gpg --batch -q --auto-key-locate=clear,nodefault,wkd --locate-keys "$1" >/dev/null && exit 0
echo "gentoo-key: trying gentoo.org itself" >&2
f=$GNUPGHOME/key.$$; trap 'rm -f "$f"' EXIT
curl -fsSL --proto '=https' --retry 3 -o "$f" "https://gentoo.org/.well-known/openpgpkey/hu/$h?l=${1%%@*}"
gpg --batch -q --import "$f"
