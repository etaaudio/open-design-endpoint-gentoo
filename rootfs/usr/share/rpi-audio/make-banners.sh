#!/bin/sh
# Writes ODE's console (/etc/issue) and SSH (/etc/motd) banners, in the Wireframe theme's colours.
# Run at build time from configure.sh, and again if the hostname changes.
host=$(cat /etc/hostname 2>/dev/null || echo localhost)
board=$(cat /usr/share/rpi-audio/board 2>/dev/null || echo "Raspberry Pi")
C=$(printf '\033[38;2;246;237;221m')   # cream   #f6eddd
B=$(printf '\033[38;2;180;138;87m')    # bronze  #b48a57
M=$(printf '\033[38;2;160;141;115m')   # muted   #a08d73
R=$(printf '\033[0m')

# the name in block letters
art() {
	printf '\n'
	printf '  %s ██████  ██████  ███████%s\n' "$C" "$R"
	printf '  %s██    ██ ██   ██ ██     %s\n' "$C" "$R"
	printf '  %s██    ██ ██   ██ █████  %s   %sOpen Design Endpoint%s\n' "$C" "$R" "$M" "$R"
	printf '  %s██    ██ ██   ██ ██     %s\n' "$C" "$R"
	printf '  %s ██████  ██████  ███████%s\n\n' "$C" "$R"
}

# console, before login: agetty fills in \4 (IPv4 address) and \l (tty)
{
	art
	printf '  ODE · %s · %s%s%s\n' "$board" "$B" "$host" "$R"
	printf '  Control panel: %shttp://\\4/%s  or  http://%s.local/\n\n' "$B" "$R" "$host"
} > /etc/issue

# SSH, after login
{
	art
	printf '  %s%s%s · ODE, Open Design Endpoint · %s\n\n' "$B" "$host" "$R" "$board"
	printf '  %sControl panel%s   http://%s.local/\n' "$M" "$R" "$host"
	printf '  %sEndpoints%s       sudo rc-status default\n' "$M" "$R"
	printf '  %sLogs%s            sudo tail -f /var/log/messages\n' "$M" "$R"
	printf '  %sETA receiver%s    on; settings in the control panel (eta-setup check: what is wrong)\n\n' "$M" "$R"
} > /etc/motd
