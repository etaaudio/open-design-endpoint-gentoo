#!/bin/bash
# Where the running (or last) local build is: its last steps, the packages emerge started
# and finished, errors, how much compiling is native, and how busy the CPUs are.
#
#   scripts/wsl/status.sh [lines]     (run as root in WSL, from this checkout)
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
n=${1:-10}
W=${WORK:-$PWD/work}; E=$W/rootfs/var/log/emerge.log
L=$(ls -t logs/*.log 2>/dev/null | head -1)
[ -n "$L" ] || { echo "no build logs in logs/"; exit 1; }
plain() { sed 's/\x1b\[[0-9;]*m//g' "$L"; }
# when the newest run started: from its log's name (…-YYYYMMDD-HHMM.log)
run_start() { local t; t=$(ls -t logs/*.log | head -1 | grep -oE '[0-9]{8}-[0-9]{4}' | tail -1)
	date -d "${t:0:8} ${t:9:2}:${t:11:2}" +%s; }
start=$(run_start)
echo "$(date +%T)  $L"
if pgrep -f "build.sh" >/dev/null; then echo "running"; else echo "NOT RUNNING: $(plain | grep -a '^== exit' | tail -1)"; fi
echo "-- steps:"; plain | grep -aE "^(==>|-->) |packages to build" | tail -5
echo "-- emerge (this run):"
[ -f "$E" ] && awk -F: -v s="$start" '$1>=s && (/>>> emerge \(/ || /::: completed emerge/ || /exiting/) {
	cmd = "date -d @" $1 " +%H:%M:%S"; cmd | getline t; close(cmd); $1 = ""; print "  " t $0 }' "$E" | tail -n "$n" | cut -c1-100
echo "-- errors:"; plain | tail -c 6000 | grep -aE "ERROR:|!!! |failed \(" | tail -3
echo "-- compilers: $(pgrep -fc '^/usr/lib/ode-native/.*cc1' || true) native, $(pgrep -fc 'qemu-aarch64 .*/cc1' || true) emulated"
top -b -n1 | sed -n 3p
