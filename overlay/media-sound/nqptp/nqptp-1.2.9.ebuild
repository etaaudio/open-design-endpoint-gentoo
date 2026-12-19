# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit autotools systemd

DESCRIPTION="Not Quite PTP: the timing companion shairport-sync needs for AirPlay 2"
HOMEPAGE="https://github.com/mikebrady/nqptp"
SRC_URI="https://github.com/mikebrady/nqptp/archive/refs/tags/${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="GPL-2"
SLOT="0"
KEYWORDS="~arm64"

src_prepare() {
	default
	eautoreconf
}

src_install() {
	dobin nqptp
	doman nqptp.8
	systemd_dounit "${FILESDIR}"/nqptp.service
}
