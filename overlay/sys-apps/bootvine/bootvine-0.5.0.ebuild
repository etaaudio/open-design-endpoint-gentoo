# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# CRATES and the crate licenses are filled in by scripts/chroot-build.sh (pycargoebuild),
# from the Cargo.lock upstream commits.
CRATES="
"

RUST_MIN_VER="1.95.0"

inherit cargo

DESCRIPTION="Live dependency tree of boot jobs on the console, for OpenRC (and systemd)"
HOMEPAGE="https://codeberg.org/wvhulle/bootvine"
SRC_URI="
	https://codeberg.org/wvhulle/bootvine/archive/v${PV}.tar.gz -> ${P}.tar.gz
	${CARGO_CRATE_URIS}
"
S="${WORKDIR}/${PN}"

LICENSE="GPL-3+"
# Dependent crate licenses
LICENSE+="
	MIT
"
SLOT="0"
KEYWORDS="~arm64"

RDEPEND="sys-apps/openrc"

QA_FLAGS_IGNORED="usr/bin/bootvine"

src_compile() {
	# OpenRC only: no systemd, no fontconfig (the kernel console's bitmap font)
	cargo_src_compile --package bootvine --no-default-features --features openrc
}

src_install() {
	dobin "$(cargo_target_dir)"/bootvine
	newinitd bootvine-openrc/system-files/openrc/bootvine bootvine
	dodoc README.md
}

pkg_postinst() {
	elog "Show the boot on the console:  rc-update add bootvine sysinit"
}
