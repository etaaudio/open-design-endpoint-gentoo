# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# ETA's own terminal view, from the eta-receiver submodule (build.sh puts it in files/src;
# its commit is the version). CRATES and the crate licenses are
# filled in by scripts/build-packages.sh (pycargoebuild).
CRATES="
"

RUST_MIN_VER="1.85.0"

inherit cargo

DESCRIPTION="Terminal view of the ETA receiver: stream, clock, buffer, history, outputs"
HOMEPAGE="https://github.com/etaaudio/eta-receiver"
SRC_URI="${CARGO_CRATE_URIS}"
S="${WORKDIR}/src"

LICENSE="MIT"
# Dependent crate licenses
LICENSE+="
	MIT
"
SLOT="0"
KEYWORDS="~arm64"

RDEPEND="media-sound/eta-receiver"

QA_FLAGS_IGNORED="usr/bin/eta-tui"

src_unpack() {
	cargo_src_unpack
	mkdir -p "${S}" && cp -a "${FILESDIR}/src/." "${S}/" || die
}

src_install() {
	dobin "$(cargo_target_dir)"/eta-tui
}
