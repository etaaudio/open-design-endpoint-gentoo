#!/bin/bash
# ODE on a Windows PC: build.sh in WSL, with a log. Run as root in WSL from this checkout:
#
#   scripts/wsl/build.sh [preflight|all|packages|image|kernel]   (default: all)
#
# Settings (environment): BOARD=rpi4, JOBS (CPUs minus 4), ADDONS=none,
# ODE_SYNC_FROM=<git checkout> [ODE_SYNC_BRANCH=integrate]: take the newest commits of that
# branch first, e.g. a checkout on the Windows side (/mnt/c/...). Logs go to logs/.
# Keep the terminal open while it runs: closing it ends the build. docs/LOCAL-BUILDS.md
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
stage=${1:-all}
if [ -n "${ODE_SYNC_FROM:-}" ]; then
	b=${ODE_SYNC_BRANCH:-integrate}
	git fetch -q "$ODE_SYNC_FROM" "$b" && git checkout -q -B "$b" FETCH_HEAD || exit 1
fi
echo "== $(git log --oneline -1)"
left=$(grep -c "$PWD/work" /proc/mounts || true)
echo "== left mounted from an earlier run: $left"
[ "$left" = 0 ] || echo "   (build.sh unmounts its own; if this stays above 0, run: wsl --shutdown)"
file -L /usr/bin/qemu-aarch64 | grep -qE 'statically linked|static-pie linked' \
	|| { echo "qemu-aarch64 isn't static (apt install qemu-user-static): the chroot can't use it"; exit 1; }
jobs=${JOBS:-$(( $(nproc) > 6 ? $(nproc) - 4 : 2 ))}
mkdir -p logs
log=logs/$stage-${BOARD:-rpi4}-$(date +%Y%m%d-%H%M).log
echo "== STAGE=$stage BOARD=${BOARD:-rpi4} JOBS=$jobs ADDONS=${ADDONS:-none}, log: $PWD/$log ($(date))"
time env STAGE="$stage" BOARD="${BOARD:-rpi4}" JOBS="$jobs" ADDONS="${ADDONS:-none}" ./build.sh 2>&1 | tee "$log"
echo "== exit ${PIPESTATUS[0]} ($(date))"
