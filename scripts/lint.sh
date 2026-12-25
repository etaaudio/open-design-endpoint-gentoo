#!/usr/bin/env bash
# lint.sh: seconds-long checks run before any build (CI's first job). Every shell script
# parses (bash -n, or sh -n for /bin/sh ones), shellcheck finds no errors, every Python
# file compiles, and every JSON file parses.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
bad() { printf '::error::%s\n' "$*"; fail=1; }

while IFS= read -r -d '' f; do
	first=$(head -n1 "$f" 2>/dev/null || true)
	case $f in
	*.sh|build.sh) ;;
	*) case $first in '#!'*sh*) ;; *) continue ;; esac ;;
	esac
	case $first in
	*/sh|*'env sh'|*/openrc-run) sh=sh ;;
	*) sh=bash ;;
	esac
	[ "$sh" = sh ] && case $first in *openrc-run) continue ;; esac   # needs OpenRC's own shell
	$sh -n "$f" 2>/tmp/lint.err || bad "$f: $(cat /tmp/lint.err)"
	if command -v shellcheck >/dev/null; then
		shellcheck -S error -s "$sh" "$f" >/tmp/lint.err 2>&1 || bad "$f: shellcheck: $(head -n 20 /tmp/lint.err)"
	fi
done < <(git ls-files -z -- '*.sh' build.sh scripts rootfs web overlay)

while IFS= read -r -d '' f; do
	python3 -c 'import ast,sys; ast.parse(open(sys.argv[1],"rb").read(), sys.argv[1])' "$f" 2>/tmp/lint.err \
		|| bad "$f: $(tail -n 3 /tmp/lint.err)"
done < <(git ls-files -z -- '*.py'; git ls-files -z -- web rootfs | xargs -0 -r grep -lZ '^#!.*python' --)

while IFS= read -r -d '' f; do
	python3 -m json.tool "$f" >/dev/null 2>/tmp/lint.err || bad "$f: $(cat /tmp/lint.err)"
done < <(git ls-files -z -- '*.json')

# workflow files: a YAML error makes GitHub fail the run before any job starts
if python3 -c 'import yaml' 2>/dev/null; then
	while IFS= read -r -d '' f; do
		python3 -c 'import sys,yaml; yaml.safe_load(open(sys.argv[1]))' "$f" 2>/tmp/lint.err \
			|| bad "$f: $(tail -n 3 /tmp/lint.err)"
	done < <(git ls-files -z -- '.github/workflows/*.yml')
fi

# Every release's Pi 4 image also fits a Compute Module 4 (the HoloAudio Red): its USB port stays switched on
sed -n '/^\[cm4\]/,/^\[pi5\]/p' boot/config.txt | grep -qx 'otg_mode=1' || bad "boot/config.txt: [cm4] needs otg_mode=1"

[ "$fail" = 0 ] && echo "lint: all good"
exit "$fail"
