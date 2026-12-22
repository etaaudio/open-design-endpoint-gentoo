# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit autotools

DESCRIPTION="AirPlay 2 audio receiver"
HOMEPAGE="https://github.com/mikebrady/shairport-sync"
SRC_URI="https://github.com/mikebrady/shairport-sync/archive/refs/tags/${PV}.tar.gz -> ${P}.tar.gz"

LICENSE="MIT BSD"
SLOT="0"
KEYWORDS="~arm64"

DEPEND="
	app-pda/libplist:=
	dev-libs/libconfig:=
	dev-libs/libgcrypt:=
	dev-libs/libsodium:=
	dev-libs/openssl:=
	dev-libs/popt
	media-libs/alsa-lib
	media-libs/soxr
	media-video/ffmpeg:=
	net-dns/avahi[dbus]
	sys-apps/util-linux
"
RDEPEND="${DEPEND}
	acct-user/shairport-sync
	media-sound/nqptp
"
BDEPEND="
	dev-util/xxd
	virtual/pkgconfig
"

src_prepare() {
	default
	eautoreconf
}

src_configure() {
	econf \
		--sysconfdir=/etc \
		--with-airplay-2 \
		--with-alsa \
		--with-avahi \
		--with-ffmpeg \
		--with-soxr \
		--with-ssl=openssl \
		--without-configfiles
}

src_install() {
	emake DESTDIR="${D}" install
	insinto /etc
	doins "${FILESDIR}"/shairport-sync.conf
	newinitd "${FILESDIR}"/shairport-sync.initd shairport-sync
}
