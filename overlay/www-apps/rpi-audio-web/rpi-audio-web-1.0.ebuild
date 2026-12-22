# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

PYTHON_COMPAT=( python3_{12..14} )

inherit python-single-r1

DESCRIPTION="LAN web page to switch the Pi's audio endpoints on and off"
HOMEPAGE="https://github.com/etaaudio/open-design-endpoint-gentoo"
# The source lives in web/ of this project; build.sh copies it into files/.
S="${WORKDIR}"

LICENSE="MIT"
SLOT="0"
KEYWORDS="~arm64"
REQUIRED_USE="${PYTHON_REQUIRED_USE}"

RDEPEND="
	${PYTHON_DEPS}
	acct-user/rpi-audio-web
	app-admin/sudo
	dev-libs/openssl
	sys-apps/openrc
"

src_install() {
	# Plain files, not python_doscript: that would put server.py under
	# /usr/lib/python-exec, away from the modules it imports from its own dir.
	# Globs, not lists: a new module or feature is a new file, never an edit here.
	insinto /usr/lib/rpi-audio-web
	doins "${FILESDIR}"/*.py
	exeinto /usr/lib/rpi-audio-web
	doexe "${FILESDIR}"/{server.py,svcctl}
	python_fix_shebang "${ED}"/usr/lib/rpi-audio-web/{server.py,svcctl}
	insinto /usr/lib/rpi-audio-web/features    # optional parts (web/features/README)
	doins "${FILESDIR}"/features/*.{py,js,css}
	keepdir /etc/rpi-audio

	insinto /usr/share/rpi-audio-web
	doins "${FILESDIR}"/{*.html,*.js,*.css,*.json,*.svg}
	insinto /usr/share/rpi-audio-web/vendor
	doins "${FILESDIR}"/vendor/{xterm.js,xterm.css,addon-fit.js,LICENSE.xterm}

	dosbin "${FILESDIR}"/rpi-audio-web-passwd
	insinto /etc/sudoers.d
	insopts -m 0440
	newins "${FILESDIR}"/rpi-audio-web.sudoers rpi-audio-web
	insopts -m 0644
	insinto /etc/avahi/services
	doins "${FILESDIR}"/rpi-audio-web.service.avahi
	mv "${ED}"/etc/avahi/services/rpi-audio-web{.service.avahi,.service} || die

	newinitd "${FILESDIR}"/rpi-audio-web.initd rpi-audio-web
}

pkg_postinst() {
	elog "Set the control panel password:  rpi-audio-web-passwd"
	elog "Then open http://$(hostname 2>/dev/null || echo '<hostname>').local/ from the local network."
}
