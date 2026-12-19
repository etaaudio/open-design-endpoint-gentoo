# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit acct-user

DESCRIPTION="User for the audio endpoint control panel"
ACCT_USER_ID=-1
ACCT_USER_HOME=/var/lib/rpi-audio-web
ACCT_USER_HOME_PERMS=0700
ACCT_USER_GROUPS=( rpi-audio-web )

acct-user_add_deps
