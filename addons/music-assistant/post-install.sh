#!/bin/bash
# Music Assistant's Sendspin player: a pip venv in /opt/sendspin (it isn't in Gentoo),
# its user, and its init script (addons/music-assistant/rootfs/etc/init.d/sendspin).
set -euo pipefail
SENDSPIN_VERSION=${SENDSPIN_VERSION:-9.1.0}
python3 -m venv /opt/sendspin
/opt/sendspin/bin/pip install --no-cache-dir --quiet "sendspin==${SENDSPIN_VERSION}"
find /opt/sendspin -name __pycache__ -prune -exec rm -rf {} +
id sendspin >/dev/null 2>&1 || useradd -r -d /var/lib/sendspin -s /sbin/nologin -G audio sendspin
