# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# CRATES and the crate licenses are filled in by scripts/chroot-build.sh (pycargoebuild)
CRATES="
"

RUST_MIN_VER="1.85.0"

inherit cargo systemd

DESCRIPTION="Spotify Connect receiver, ALSA output with mDNS (zeroconf) discovery"
HOMEPAGE="https://github.com/librespot-org/librespot"
SRC_URI="
	https://github.com/librespot-org/${PN}/archive/refs/tags/v${PV}.tar.gz -> ${P}.tar.gz
	${CARGO_CRATE_URIS}
"

LICENSE="MIT"
# Dependent crate licenses
LICENSE+="
	MIT
"
SLOT="0"
KEYWORDS="~arm64"

DEPEND="
	dev-libs/openssl:=
	media-libs/alsa-lib
"
RDEPEND="${DEPEND}"
BDEPEND="virtual/pkgconfig"

QA_FLAGS_IGNORED="usr/bin/librespot"

src_prepare() {
	if [[ -e ${FILESDIR}/${P}-Cargo.lock ]]; then
		cp "${FILESDIR}/${P}-Cargo.lock" Cargo.lock || die
	fi
	default
}

src_configure() {
	# GURU's build drops with-libmdns, which hides the device from Spotify apps
	local myfeatures=( alsa-backend with-libmdns native-tls )
	cargo_src_configure --no-default-features
}

src_install() {
	dobin "$(cargo_target_dir)"/librespot
	einstalldocs
	insinto /etc/default
	newins "${FILESDIR}"/librespot.default librespot
	systemd_dounit "${FILESDIR}"/librespot.service
}
