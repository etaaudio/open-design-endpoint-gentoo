# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit systemd

# Plexamp's native module (treble.node) is built for Node 20 (module ABI 115);
# ::gentoo only carries newer Node, so bundle the official Node 20 build.
NODE_PV="20.20.2"

DESCRIPTION="Plexamp headless player"
HOMEPAGE="https://www.plex.tv/plexamp/"
SRC_URI="
	https://plexamp.plex.tv/headless/Plexamp-Linux-headless-v${PV}.tar.bz2
	https://nodejs.org/dist/v${NODE_PV}/node-v${NODE_PV}-linux-arm64.tar.xz
"
S="${WORKDIR}/plexamp"

LICENSE="Plexamp-EULA MIT"
SLOT="0"
KEYWORDS="~arm64"
RESTRICT="bindist mirror strip"

RDEPEND="
	acct-user/plexamp
	media-libs/alsa-lib
"

QA_PREBUILT="opt/plexamp/*"

src_install() {
	rm -rf treble/linux-x64 treble/linux-arm plexamp.service || die
	dodir /opt
	cp -a "${S}" "${ED}"/opt/plexamp || die
	cp -a "${WORKDIR}/node-v${NODE_PV}-linux-arm64" "${ED}"/opt/plexamp/node || die
	rm -rf "${ED}"/opt/plexamp/node/{include,share} || die

	dosbin "${FILESDIR}"/plexamp-setup
	systemd_dounit "${FILESDIR}"/plexamp.service
}

pkg_postinst() {
	elog "Plexamp needs a one-time claim before it starts: run plexamp-setup"
}
