# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# CRATES and the crate licenses are filled in by scripts/chroot-build.sh (pycargoebuild).
# Upstream doesn't commit Cargo.lock, so the build generates one into files/.
CRATES="
"

RUST_MIN_VER="1.85.0"

inherit cargo systemd

DESCRIPTION="Tune Bridge: OAAT (Open Advanced Audio Transport) endpoint for Tune servers"
HOMEPAGE="https://github.com/Tune-Audio/oaat"
SRC_URI="
	https://github.com/Tune-Audio/oaat/archive/refs/tags/v${PV}.tar.gz -> oaat-${PV}.tar.gz
	${CARGO_CRATE_URIS}
"
S="${WORKDIR}/oaat-${PV}"

LICENSE="Apache-2.0"
# Dependent crate licenses
LICENSE+="
	MIT
"
SLOT="0"
KEYWORDS="~arm64"

DEPEND="media-libs/alsa-lib"
RDEPEND="${DEPEND}"
BDEPEND="
	dev-build/cmake
	virtual/pkgconfig
"

QA_FLAGS_IGNORED="usr/bin/tune-bridge"

src_prepare() {
	if [[ -e ${FILESDIR}/${P}-Cargo.lock ]]; then
		cp "${FILESDIR}/${P}-Cargo.lock" Cargo.lock || die
	fi
	default
}

src_compile() {
	cargo_src_compile --package oaat-cli --bin tune-bridge
}

src_install() {
	dobin "$(cargo_target_dir)"/tune-bridge
	dodoc README.md
	docinto rpi
	dodoc dist/rpi/endpoint.toml
	insinto /etc/default
	newins "${FILESDIR}"/tune-bridge.default tune-bridge
	systemd_dounit "${FILESDIR}"/oaat-endpoint.service
}
