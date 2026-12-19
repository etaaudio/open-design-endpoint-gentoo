# Copyright 2026
# Distributed under the terms of the GNU General Public License v2

EAPI=8

inherit acct-user

DESCRIPTION="User for squeezelite (Lyrion player)"
ACCT_USER_ID=-1
ACCT_USER_HOME=/var/lib/squeezelite
ACCT_USER_HOME_PERMS=0750
ACCT_USER_GROUPS=( squeezelite audio )

acct-user_add_deps
