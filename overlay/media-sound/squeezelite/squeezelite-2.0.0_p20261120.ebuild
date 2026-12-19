# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit systemd toolchain-funcs

COMMIT="b02a9ac77794c9914fa2b70caa98010e9f23cc2d"

DESCRIPTION="Headless Squeezebox player for Lyrion Music Server"
HOMEPAGE="https://github.com/ralph-irving/squeezelite"
SRC_URI="https://github.com/ralph-irving/squeezelite/archive/${COMMIT}.tar.gz -> ${P}.tar.gz"
S="${WORKDIR}/${PN}-${COMMIT}"

LICENSE="GPL-3"
SLOT="0"
KEYWORDS="~arm64"

DEPEND="
	media-libs/alsa-lib
	media-libs/faad2
	media-libs/flac:=
	media-libs/libmad
	media-libs/libogg
	media-libs/libvorbis
	media-libs/opus
	media-libs/opusfile
	media-libs/soxr
	media-sound/mpg123
"
RDEPEND="${DEPEND}"
BDEPEND="virtual/pkgconfig"

src_compile() {
	# DSD/DoP, soxr resampling, Opus; link every codec at build time
	local opts="-DDSD -DRESAMPLE -DOPUS -DLINKALL"
	emake \
		CC="$(tc-getCC)" \
		OPTS="${opts}" \
		CFLAGS="${CFLAGS} -fPIC ${opts} $($(tc-getPKG_CONFIG) --cflags opusfile)" \
		LDFLAGS="${LDFLAGS}"
}

src_install() {
	dobin squeezelite
	einstalldocs
	insinto /etc/default
	newins "${FILESDIR}"/squeezelite.default squeezelite
	systemd_dounit "${FILESDIR}"/squeezelite.service
}
