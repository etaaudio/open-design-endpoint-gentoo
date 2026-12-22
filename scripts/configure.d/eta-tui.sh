# eta-tui on the ETA page (web/features/eta.*): the receiver's status socket is for group
# eta, and the panel's browser terminals run as the panel's user.
[ ! -x /usr/bin/eta-tui ] || usermod -a -G eta rpi-audio-web
