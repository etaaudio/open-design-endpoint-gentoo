#!/usr/bin/env bash
# Native compilers for a build on an x86_64 host (scripts/build.d/distcc.sh): an amd64
# Gentoo system in <dir> with crossdev's aarch64-unknown-linux-gnu toolchain, the same
# GCC and binutils versions (and Gentoo patches) the arm64 build root uses, from the same
# Gentoo tree, and distccd serving it on 127.0.0.1. Under qemu the build's own compiler is
# emulated; through distcc only preprocessing and the build scripts are.
#
# Usage: distcc-host.sh <dir> <jobs> [<arm64 root, to borrow its Gentoo tree>]
# Prints the toolchain's GCC version (e.g. 16.2.1_p20260926) as its last line.
# Building the toolchain takes 30-60 minutes the first time; after that, seconds.
set -euo pipefail
X=$1 J=$2 ARM=${3:-}
T=aarch64-unknown-linux-gnu
MIRROR=${GENTOO_MIRROR:-https://distfiles.gentoo.org}
say() { printf '  [distcc] %s\n' "$*" >&2; }

# ---------------------------------------------------------------- amd64 Gentoo system
if [ ! -x "$X/usr/bin/emerge" ]; then
	base=$MIRROR/releases/amd64/autobuilds
	s=$(curl -fsSL "$base/latest-stage3-amd64-openrc.txt" | grep -m1 -E '^[0-9TZ]+/stage3-amd64-openrc-[0-9TZ]+\.tar\.xz' | cut -d' ' -f1)
	[ -n "$s" ] || { say "no amd64 stage3 found"; exit 1; }
	say "fetching the amd64 stage3 ($s) for the native compilers"
	mkdir -p "$X"
	curl -fsSL --retry 3 -o "$X.stage3.tar.xz" "$base/$s"
	curl -fsSL --retry 3 -o "$X.stage3.tar.xz.asc" "$base/$s.asc"
	export GNUPGHOME=$X.gnupg; mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
	gpg --batch -q --auto-key-locate=clear,nodefault,wkd --locate-keys releng@gentoo.org >/dev/null
	gpg --batch -q --verify "$X.stage3.tar.xz.asc" "$X.stage3.tar.xz" 2>/dev/null \
		|| { say "the amd64 stage3 signature does not verify"; exit 1; }
	unset GNUPGHOME
	tar xpf "$X.stage3.tar.xz" --xattrs-include='*.*' --numeric-owner -C "$X"
	rm -rf "$X.stage3.tar.xz" "$X.stage3.tar.xz.asc" "$X.gnupg"
	cat >> "$X/etc/portage/make.conf" <<-EOF

	# ODE's native compilers (scripts/distcc-host.sh)
	MAKEOPTS="-j$(nproc)"
	EMERGE_DEFAULT_OPTS="--jobs=4 --load-average=$(nproc) --quiet-build"
	FEATURES="-news parallel-fetch"
	EOF
fi

# rslave: unmounting these later must not take the host's own /dev/pts, /sys/... with them
mnt() {
	mountpoint -q "$2" && return 0
	mkdir -p "$2"; mount "${@:3}" "$1" "$2"
	case " ${*:3} " in *" --rbind "*) mount --make-rslave "$2" ;; esac
}
mnt proc "$X/proc" -t proc
mnt /sys "$X/sys" --rbind
mnt /dev "$X/dev" --rbind
cp -L /etc/resolv.conf "$X/etc/resolv.conf"
# the arm64 build's own Gentoo tree, so both pick the same versions
if [ -n "$ARM" ] && [ -d "$ARM/var/db/repos/gentoo/profiles" ]; then
	rm -rf "${X:?}/var/db/repos/gentoo"   # a hard-linked copy: no extra space, and the
	cp -al "$ARM/var/db/repos/gentoo" "$X/var/db/repos/gentoo"   # build may replace its own
elif [ ! -d "$X/var/db/repos/gentoo/profiles" ]; then
	say "syncing the Gentoo tree"
	chroot "$X" emerge-webrsync -q >&2
fi
c() { chroot "$X" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin "$@"; }

# ---------------------------------------------------------------- the cross toolchain
# the versions the arm64 build will use: its best stable (arm64) ones in this tree
want() { c env ACCEPT_KEYWORDS="-* arm64" portageq best_visible / "$1" | sed "s|^$1-||"; }
gcc_v=$(want sys-devel/gcc) bin_v=$(want sys-devel/binutils)
libc_v=$(want sys-libs/glibc) kern_v=$(want sys-kernel/linux-headers)
[ -n "$gcc_v" ] && [ -n "$bin_v" ] || { say "could not tell which GCC the arm64 build uses"; exit 1; }
# built with the very USE flags of the arm64 build's own GCC and binutils (every flag of
# theirs, on or off): GCC's defaults come from them (default-znow links with -z now,
# default-stack-clash-protection adds stack probes), and a cross GCC without them made
# different, less hardened code than the build root's GCC (found on m4)
usefile=$X/etc/portage/package.use/zz-ode-cross
if [ -n "$ARM" ]; then
	mkdir -p "${usefile%/*}"
	for p in gcc binutils; do
		d=$(ls -d "$ARM/var/db/pkg/sys-devel/$p"-[0-9]* 2>/dev/null | tail -1)
		[ -n "$d" ] || continue
		on=" $(cat "$d/USE") " fl=
		for f in $(cat "$d/IUSE"); do
			f=${f#[+-]}
			case $on in *" $f "*) fl="$fl $f" ;; *) fl="$fl -$f" ;; esac
		done
		echo "cross-$T/$p$fl"
	done > "$usefile"
fi
usesum=$(cksum < "$usefile" 2>/dev/null | cut -d' ' -f1 || true)
stamp="$gcc_v $bin_v${usesum:+ use $usesum}"
have=$(cat "$X/.ode-cross" 2>/dev/null || true)
# (checked inside: gcc-config's links are absolute, so they only resolve in there)
if [ "$have" != "$stamp" ] || ! c test -x "/usr/bin/$T-gcc"; then
	say "building the native $T toolchain: gcc $gcc_v, binutils $bin_v, the arm64 build's USE flags (30-60 minutes, once)"
	c emerge --noreplace sys-devel/crossdev sys-devel/distcc >&2
	mkdir -p "$X/var/db/repos/crossdev/profiles" "$X/var/db/repos/crossdev/metadata" "$X/etc/portage/repos.conf"
	echo crossdev > "$X/var/db/repos/crossdev/profiles/repo_name"
	printf 'masters = gentoo\nthin-manifests = true\n' > "$X/var/db/repos/crossdev/metadata/layout.conf"
	printf '[crossdev]\nlocation = /var/db/repos/crossdev\npriority = 10\nmasters = gentoo\nauto-sync = no\n' \
		> "$X/etc/portage/repos.conf/crossdev.conf"
	if [ "${have%% use *}" != "$gcc_v $bin_v" ] || ! c test -x "/usr/bin/$T-gcc"; then
		c crossdev --target "$T" --gcc "$gcc_v" --binutils "$bin_v" --libc "$libc_v" \
			--kernel "$kern_v" --ov-output /var/db/repos/crossdev --show-fail-log >&2
	fi
	# the same versions already built with other flags: crossdev leaves them, so rebuild
	c emerge --oneshot --newuse --quiet-build "cross-$T/binutils" "cross-$T/gcc" >&2
	c distcc-config --update-masquerade-with-crossdev >&2 || true
	echo "$stamp" > "$X/.ode-cross"
fi
c "$T-gcc" --version | head -1 >&2

# ---------------------------------------------------------------- distccd on 127.0.0.1
# restarted every build, on this run's mounts (build.d/distcc.sh unmounts them at the end):
# any distccd running from this system goes first, pid file or not
xr=$(realpath "$X")
for p in $(pgrep -x distccd || true); do
	[ "$(readlink "/proc/$p/root" 2>/dev/null)" = "$xr" ] && kill "$p" 2>/dev/null || true
done
sleep 1
mkdir -p "$X/run/distccd" "$X/var/log"   # distccd writes both as distcc, not root
touch "$X/var/log/distccd.log"; c chown distcc /var/log/distccd.log /run/distccd
c /usr/bin/distccd --daemon --user distcc --listen 127.0.0.1 --port "${DISTCC_PORT:-3633}" --allow 127.0.0.1 \
	--jobs "$J" --nice 5 --pid-file /run/distccd/distccd.pid --log-file /var/log/distccd.log
sleep 1
kill -0 "$(cat "$X/run/distccd/distccd.pid" 2>/dev/null)" 2>/dev/null || { say "distccd did not start"; exit 1; }
say "distccd serving $T-gcc on 127.0.0.1:${DISTCC_PORT:-3633} ($J jobs)"
echo "$gcc_v"
