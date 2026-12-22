#!/bin/sh
# packages-key.sh <board>: a short hash of everything the compiled packages and the
# stage-1 snapshot depend on (Portage config, the overlay except the control panel, the
# package build script, the kernel choices, the board's CPU and kernel settings, the ETA version). The
# workflows keep the packages under this key: the same key means nothing needs compiling.
# The control panel, rootfs/ and configure.sh are left out: a release applies them.
set -eu
cd "$(dirname "$0")/.."
board=$1
{
	echo "board=$board"
	sed -n "/^$board)/,/;;/p" build.sh
	grep '^ETA_VERSION=' build.sh
	git ls-files -s config overlay scripts/build-packages.sh scripts/build-kernel.sh \
		scripts/packages.d scripts/kernel.d scripts/build.d/kernel.sh | grep -v 'overlay/www-apps/rpi-audio-web/'
} | sha256sum | cut -c1-16
