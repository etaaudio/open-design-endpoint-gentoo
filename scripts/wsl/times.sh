#!/bin/bash
# How long each package took, from the build root's emerge.log: to compare runs.
#
#   scripts/wsl/times.sh [since]      since: anything date(1) reads, default: the newest log
#                                     e.g. "2026-12-20 15:54" or "3 hours ago"
# Prints minutes:seconds and the package, start to installed; then the total and the 10
# slowest. With emerge --jobs, a package's time includes any wait for its turn to install,
# so the slowest list is the best guide when few packages ran at once.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
E=${WORK:-$PWD/work}/rootfs/var/log/emerge.log
[ -f "$E" ] || { echo "no $E"; exit 1; }
# when the newest run started: from its log's name (…-YYYYMMDD-HHMM.log)
run_start() { local t; t=$(ls -t logs/*.log | head -1 | grep -oE '[0-9]{8}-[0-9]{4}' | tail -1)
	date -d "${t:0:8} ${t:9:2}:${t:11:2}" +%s; }
if [ -n "${1:-}" ]; then s=$(date -d "$1" +%s); else s=$(run_start); fi
awk -F: -v s="$s" '
$1 < s { next }
/>>> emerge \(/ { match($0, /\) [^ ]+/); p = substr($0, RSTART + 2, RLENGTH - 2); if (!(p in b)) b[p] = $1 }
/::: completed emerge/ { match($0, /\) [^ ]+/); p = substr($0, RSTART + 2, RLENGTH - 2); if ((p in b) && !(p in e)) e[p] = $1 }
END { for (p in b) if (p in e) { d = e[p] - b[p]; printf "%3d:%02d  %s\n", d / 60, d % 60, p; tot += d }
	else printf "  ...   %s (not finished)\n", p
	printf "total %d:%02d:%02d of package time (packages overlap, so more than the clock)\n", tot / 3600, tot % 3600 / 60, tot % 60 }' "$E" > /tmp/ode-times.$$
grep -v "^total" /tmp/ode-times.$$; grep "^total" /tmp/ode-times.$$
echo "-- slowest:"; grep -v "^total\|not finished" /tmp/ode-times.$$ | sort -t: -k1,1nr -k2,2nr | head -10
rm -f /tmp/ode-times.$$
