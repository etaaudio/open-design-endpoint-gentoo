#!/usr/bin/env bash
# The native compilers, packaged to run inside the arm64 build root (scripts/build.d/native.sh).
# distcc (scripts/distcc-host.sh) sends compiling to them, but preprocessing, assembling
# and linking stay emulated. This copies the same toolchain (crossdev's aarch64 GCC and
# binutils, x86_64 programs) into <cross>/ode-native, laid out to be mounted at
# /usr/lib/ode-native in the build root: its programs load their own x86_64 libraries from
# there (patchelf: interpreter and RUNPATH), and the compiler's sysroot is a link to /, so
# it reads the build root's own headers and libraries, as the emulated compiler does.
#
# Usage: native-host.sh <cross dir, from distcc-host.sh> [<output dir inside it>] [<arm64 root>]
set -euo pipefail
X=$1
T=aarch64-unknown-linux-gnu
P=/usr/lib/ode-native   # where the build root sees it
N=${2:-$X/ode-native}
ARM=${3:-}   # the build root: its installed versions are the ones to match
say() { printf '  [native] %s\n' "$*" >&2; }
c() { chroot "$X" /usr/bin/env -i HOME=/root PATH=/usr/sbin:/usr/bin:/sbin:/bin "$@"; }

want="$(cat "$X/.ode-cross") layout 5"   # bump the layout number when the contents change
[ "$(cat "$N/.ode-native" 2>/dev/null)" = "$want" ] && [ -L "$N/bin/gcc" ] && exit 0   # (its links resolve only in the build root)
say "packaging the native toolchain for the build root ($want)"
c emerge --noreplace --quiet-build dev-util/patchelf >&2
rm -rf "${N:?}"; mkdir -p "$N"

# the toolchain, at its own paths (GCC finds its parts relative to the driver)
for d in "/usr/x86_64-pc-linux-gnu/$T" "/usr/libexec/gcc/$T" "/usr/lib/gcc/$T" "/usr/lib64/binutils/$T"; do
	c cp -a --parents "$d" "${N#"$X"}/"
done
# absolute links point into the native system: make them point into $P
find "$N" -type l | while read -r l; do
	t=$(readlink "$l")
	case $t in /*) ln -sfn "$P$t" "$l" ;; esac
done
# the sysroot GCC and binutils were built for, relocated under $P: the build root itself
mkdir -p "$N/usr"; ln -sfn / "$N/usr/$T"
# GCC's own target files (crtbegin/crtend, libgcc, libatomic, libstdc++, its headers) are
# the build root's: the Pi built them with its CFLAGS (-mcpu, -O2), crossdev with generic
# ones, and a program linked with crossdev's came out different (found on build 3's
# check). Links into the build root's GCC folder; only the plugin folder (x86) stays.
if [ -n "$ARM" ]; then
	for g in "$N/usr/lib/gcc/$T"/*/; do
		v=$(basename "$g")
		[ -d "$ARM/usr/lib/gcc/$T/$v" ] || { say "the build root has no GCC $v runtime"; exit 1; }
		for f in "$ARM/usr/lib/gcc/$T/$v"/*; do
			b=$(basename "$f")
			[ "$b" = plugin ] && continue
			rm -rf "${g:?}$b"; ln -sfn "/usr/lib/gcc/$T/$v/$b" "$g$b"
		done
	done
fi

# GNU make (the same version as the build root's, checked in packages.d/native.pre.sh), and
# the sandbox library: Portage preloads libsandbox.so into everything it runs, and an x86
# program can't load the build root's ARM copy (a warning on every run, which configure
# scripts can read as a compiler failure). With an x86 copy of the same sandbox here,
# where the loader looks first, the native programs are sandboxed like the rest.
mkdir -p "$N/lib64" "$N/tools"
cp -L "$X/usr/lib64/libsandbox.so" "$N/lib64/"
cp -L "$X/usr/bin/make" "$N/tools/make"

# The shell and text tools that configure scripts, Makefiles and ebuilds run thousands of
# times (bash, sed, grep, awk, coreutils, ...): the very versions the build root uses
# (as installed there; without it, arm64's choice from the same tree; built here when
# missing), listed with their USE
# flags in tools.list for packages.d/native.pre.sh, which uses only the ones that match.
# Only real programs: wrapper scripts (egrep, zcat, ...) stay as they are. Not install:
# Portage's own install wrapper (it keeps file attributes) must stay first on PATH. Not
# uname or arch: they name the machine they run on, x86_64 (build 4: the kernel then looked
# for its config under arch/x86, and perl's Config recorded the PC's processor).
TOOLPKGS="app-shells/bash sys-apps/sed sys-apps/grep sys-apps/gawk sys-apps/coreutils
	sys-apps/findutils sys-apps/diffutils app-arch/tar app-arch/gzip app-arch/xz-utils
	app-arch/bzip2 app-arch/zstd sys-devel/m4"
: > "$N/tools.list"
for p in $TOOLPKGS; do
	v=
	if [ -n "$ARM" ]; then
		v=$(cd "$ARM/var/db/pkg" 2>/dev/null && ls -d "$p"-[0-9]* 2>/dev/null | tail -1)
	fi
	[ -n "$v" ] || v=$(c env ACCEPT_KEYWORDS="-* arm64" portageq best_visible / "$p" || true)
	[ -n "$v" ] || continue
	if [ ! -d "$X/var/db/pkg/$v" ]; then
		c env ACCEPT_KEYWORDS="**" emerge --oneshot --quiet-build "=$v" >&2 || { say "($v: not built, stays emulated)"; continue; }
	fi
	use=$(tr ' ' '\n' < "$X/var/db/pkg/$v/USE" | { grep -vE '^(abi_|amd64$|arm64$|elibc_|kernel_|userland_)' || true; } | sort | tr '\n' ' ')
	for f in $(awk '$1 == "obj" && $2 ~ /^\/(usr\/)?bin\/[^\/]+$/ { print $2 }' "$X/var/db/pkg/$v/CONTENTS"); do
		t=${f##*/}
		case $t in install|uname|arch) continue ;; esac
		[ "$(head -c 4 "$X$f" | od -An -tx1 | tr -d ' \n')" = 7f454c46 ] || continue
		cp -L "$X$f" "$N/tools/$t"
		echo "$t $p $v $use" >> "$N/tools.list"
	done
done

# the x86_64 libraries they need, with the loader
mkdir -p "$N/lib64"
elves=$(find "$N" -type f \( -perm -u+x -o -name '*.so*' \) -exec sh -c \
	'for f; do head -c 20 "$f" | od -An -tx1 | tr -d " \n" | grep -q "^7f454c46020101.\{22\}3e00" && echo "$f"; done; true' _ {} +)
for f in $elves; do c ldd "${f#"$X"}" 2>/dev/null | awk '$3 ~ /^\// { print $3 } $1 ~ /^\/.*ld-linux/ { print $1 }'; done |
	sort -u | while read -r lib; do cp -L "$X$lib" "$N/lib64/"; done
LDSO=$P/lib64/ld-linux-x86-64.so.2
for f in $elves $(find "$N/lib64" -type f); do
	in=${f#"$X"}   # the file as the native system sees it
	case $f in */ld-linux-x86-64.so.2) continue ;; esac
	if c patchelf --print-interpreter "$in" >/dev/null 2>&1; then
		c patchelf --set-interpreter "$LDSO" "$in"
	fi
	c patchelf --set-rpath "$P/lib64" "$in"
done

# one folder for PATH: the compilers and binutils, by plain and by target name
mkdir -p "$N/bin"
G=/usr/x86_64-pc-linux-gnu/$T/gcc-bin/16 B=/usr/x86_64-pc-linux-gnu/$T/binutils-bin/$(ls "$X/usr/x86_64-pc-linux-gnu/$T/binutils-bin" | grep -m1 '^[0-9]')
for t in gcc g++ c++ cpp gcc-ar gcc-nm gcc-ranlib; do
	[ -e "$X$G/$T-$t" ] || continue
	ln -sfn "$P$G/$T-$t" "$N/bin/$T-$t"; ln -sfn "$P$G/$T-$t" "$N/bin/$t"
done
ln -sfn "$P$G/$T-gcc" "$N/bin/cc"; ln -sfn "$P$G/$T-gcc" "$N/bin/$T-cc"
for t in gcc g++ c++; do ln -sfn "$P$G/$T-$t" "$N/bin/$t-16"; ln -sfn "$P$G/$T-$t" "$N/bin/$T-$t-16"; done
for t in ar as ld ld.bfd nm objcopy objdump ranlib readelf size strings strip addr2line c++filt elfedit; do
	[ -e "$X$B/$t" ] || continue
	ln -sfn "$P$B/$t" "$N/bin/$t"; ln -sfn "$P$B/$t" "$N/bin/$T-$t"
done
ln -sfn "$P/tools/make" "$N/bin/make"; ln -sfn "$P/tools/make" "$N/bin/gmake"
while read -r t _; do ln -sfn "$P/tools/$t" "$N/bin/$t"; done < "$N/tools.list"
# and the names the build root gives them (sed -> gsed, tar -> gtar, awk -> gawk, unxz -> xz,
# ...: its app-alternatives choices), copied from its own links
if [ -n "$ARM" ]; then
	for l in "$ARM"/bin/* "$ARM"/usr/bin/*; do
		[ -L "$l" ] || continue
		t=$(basename "$(readlink "$l")"); n=${l##*/}
		case $n in install|sh) continue ;; esac   # Portage's install wrapper; /bin/sh by name only
		[ -e "$N/tools/$t" ] && [ ! -e "$N/bin/$n" ] && ln -sfn "$P/tools/$t" "$N/bin/$n"
	done
fi
# GCC looks for as and ld in its own folder first; without these it went on to its tool
# folder, which (the sysroot being /) is the build root's emulated binutils
for t in as ld ld.bfd; do ln -sfn "$P$B/$t" "$N/usr/libexec/gcc/$T/16/$t"; done
echo "$want" > "$N/.ode-native"
say "native toolchain ready: $(du -sh "$N" | cut -f1)"
