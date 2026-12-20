#!/bin/sh
# Writes ODE's console (/etc/issue) and SSH (/etc/motd) banners, in ETA's colours.
# Run at build time from chroot-build.sh, and again if the hostname changes.
host=$(cat /etc/hostname 2>/dev/null || echo localhost)
board=$(cat /usr/share/rpi-audio/board 2>/dev/null || echo "Raspberry Pi")
L=$(printf '\033[38;2;199;194;245m')   # lavender  #c7c2f5
G=$(printf '\033[38;2;232;200;114m')   # gold      #e8c872
M=$(printf '\033[38;2;154;149;196m')   # muted     #9a95c4
R=$(printf '\033[0m')

# $1: the gold wave under the wordmark
art() {
	printf '\n'
	printf '  %s ██████  ██████  ███████%s\n' "$L" "$R"
	printf '  %s██    ██ ██   ██ ██     %s\n' "$L" "$R"
	printf '  %s██    ██ ██   ██ █████  %s   %sfree audio OS%s\n' "$L" "$R" "$M" "$R"
	printf '  %s██    ██ ██   ██ ██     %s\n' "$L" "$R"
	printf '  %s ██████  ██████  ███████%s\n' "$L" "$R"
	printf '  %s%s%s\n\n' "$G" "$1" "$R"
}

# console, before login: agetty fills in \4 (IPv4 address) and \l (tty)
{
	art '~~~~~~~~~~~~~~~~~~~~~~~~'   # the console font has no ∿
	printf '  ODE · Open Design Endpoint · $board · %s%s%s\n' "$L" "$host" "$R"
	printf '  Control panel: %shttp://\\4/%s  or  http://%s.local/\n\n' "$G" "$R" "$host"
} > /etc/issue

# SSH, after login
{
	art '∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿∿'
	printf '  %s%s%s · ODE, Open Design Endpoint · $board\n\n' "$L" "$host" "$R"
	printf '  %sControl panel%s   http://%s.local/\n' "$M" "$R" "$host"
	printf '  %sEndpoints%s       sudo rc-status default\n' "$M" "$R"
	printf '  %sLogs%s            sudo tail -f /var/log/messages\n' "$M" "$R"
	printf '  %sETA receiver%s    on; settings in the control panel (eta-setup check: what is wrong)\n\n' "$M" "$R"
} > /etc/motd
