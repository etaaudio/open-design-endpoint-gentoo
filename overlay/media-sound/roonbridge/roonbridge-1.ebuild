# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit systemd

DESCRIPTION="Roon Bridge: makes this device a Roon audio endpoint"
HOMEPAGE="https://roon.app/"
# Roon publishes one unversioned tarball and Roon Bridge updates itself in place,
# so build.sh re-hashes this on every build.
SRC_URI="https://download.roonlabs.net/builds/RoonBridge_linuxarmv8.tar.bz2 -> RoonBridge_linuxarmv8-${PV}.tar.bz2"
S="${WORKDIR}/RoonBridge"

LICENSE="Roon-EULA"
SLOT="0"
KEYWORDS="~arm64"
RESTRICT="bindist mirror strip"

RDEPEND="
	dev-libs/icu
	media-libs/alsa-lib
"

QA_PREBUILT="opt/RoonBridge/*"

src_install() {
	dodir /opt
	cp -a "${S}" "${ED}"/opt/ || die
	keepdir /var/roon
	systemd_dounit "${FILESDIR}"/roonbridge.service
}
