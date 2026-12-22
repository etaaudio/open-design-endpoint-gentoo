# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

# ETA's own terminal view, from the ETA source tree (its receiver ebuild leaves it out: it
# is Rust). Same version as ETA_VERSION in build.sh. CRATES and the crate licenses are
# filled in by scripts/build-packages.sh (pycargoebuild).
CRATES="
"

RUST_MIN_VER="1.85.0"

inherit cargo

DESCRIPTION="Terminal view of the ETA receiver: stream, clock, buffer, history, outputs"
HOMEPAGE="https://github.com/etaaudio/ETA"
SRC_URI="
	https://github.com/etaaudio/ETA/archive/refs/tags/v${PV}.tar.gz -> eta-receiver-${PV}.tar.gz
	${CARGO_CRATE_URIS}
"
S="${WORKDIR}/ETA-${PV}/tools/eta-tui"

LICENSE="MIT"
# Dependent crate licenses
LICENSE+="
	MIT
"
SLOT="0"
KEYWORDS="~arm64"

RDEPEND="media-sound/eta-receiver"

QA_FLAGS_IGNORED="usr/bin/eta-tui"

src_install() {
	dobin "$(cargo_target_dir)"/eta-tui
}
