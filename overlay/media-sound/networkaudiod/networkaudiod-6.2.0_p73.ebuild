# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit systemd unpacker

MY_PV="${PV/_p/-}"

DESCRIPTION="HQPlayer Network Audio Adapter (NAA) daemon"
HOMEPAGE="https://www.signalyst.com/"
SRC_URI="https://www.signalyst.eu/bins/naa/linux/trixie/${PN}_${MY_PV}_arm64.deb"
S="${WORKDIR}"

LICENSE="HQPlayer-NAA"
SLOT="0"
KEYWORDS="~arm64"
RESTRICT="bindist mirror strip"

RDEPEND="media-libs/alsa-lib"

QA_PREBUILT="usr/sbin/networkaudiod"

src_install() {
	dosbin usr/sbin/networkaudiod usr/sbin/naa-start-uac-gadget.sh
	insinto /etc/networkaudiod
	doins etc/networkaudiod/networkaudiod.xml
	insinto /etc/default
	doins etc/default/networkaudiod
	systemd_dounit usr/lib/systemd/system/networkaudiod.service
	dodoc usr/share/doc/networkaudiod/copyright
}
