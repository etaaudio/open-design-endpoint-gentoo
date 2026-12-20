#!/bin/bash
# UPnP: Gentoo's upmpdcli init script reads only /etc/conf.d/upmpdcli; have it load the
# control panel's settings too (upmpdcli takes UPMPD_* from the environment).
set -euo pipefail
grep -q /etc/rpi-audio/upmpdcli.conf /etc/conf.d/upmpdcli 2>/dev/null ||
	printf '%s\n' '[ -r /etc/rpi-audio/upmpdcli.conf ] && . /etc/rpi-audio/upmpdcli.conf' >> /etc/conf.d/upmpdcli
