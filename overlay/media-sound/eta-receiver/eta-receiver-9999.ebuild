# Copyright 2026 etaaudio
# Distributed under the terms of the MIT license
# ETA's receiver, from the eta-receiver submodule (build.sh puts it in files/src; its commit is the
# version). ODE's changes to it: config/portage/patches/media-sound/eta-receiver/.

EAPI=8

inherit systemd toolchain-funcs

DESCRIPTION="ETA (aEther Transport Audio) receiver: bit-perfect audio from an ETA sender to a DAC"
HOMEPAGE="https://github.com/etaaudio/eta-receiver"
S="${WORKDIR}/src"

LICENSE="MIT"
SLOT="0"
KEYWORDS="~arm64"
IUSE="+dnssd"

DEPEND="media-libs/alsa-lib"
RDEPEND="${DEPEND}
	dnssd? ( net-dns/avahi[mdnsresponder-compat] )
	sys-apps/shadow
"

src_unpack() {
	mkdir -p "${S}" && cp -a "${FILESDIR}/src/." "${S}/" || die
}

src_compile() {
	emake -C linux CC="$(tc-getCC)" CFLAGS="${CFLAGS}" WERROR= eta-rx/eta-rx eta-hwstamp
}

src_install() {
	dobin linux/eta-rx/eta-rx linux/eta-setup
	exeinto /usr/lib/eta
	doexe linux/eta-tune linux/eta-hwstamp linux/migrate.sh linux/first-config.sh
	insinto /usr/share/eta
	doins linux/eta-rx/eta-rx.conf
	doins linux/measured-boards
	newinitd linux/eta-rx/eta-rx.openrc eta-rx
	systemd_dounit linux/eta-rx/eta-rx.service
	dodoc README.md
}

pkg_postinst() {
	sh /usr/lib/eta/migrate.sh || die
	sh /usr/lib/eta/first-config.sh || die
}
