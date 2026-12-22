# The native compilers inside the build root (docs/MODULES.md). distcc (build.d/distcc.sh)
# sends only compiling to the native GCC; preprocessing, assembling and linking stay
# emulated. This packages the same toolchain to run in the build root itself
# (scripts/native-host.sh) and mounts it at /usr/lib/ode-native before stage 1 starts, so
# every Portage sandbox sees it; packages.d/native.pre.sh checks it against the emulated
# GCC and puts it first on PATH. If anything doesn't match, distcc carries on, then
# emulation. The toolchain is unmounted when stage 1 ends and never reaches the image.
#
#   NATIVE_CC     auto (default: on when distcc's native system is up), 1, or 0
#   NATIVE_TOOLS  0 (default for now): compilers only; 1: the shell and text tools too, each
#                 checked (docs/LOCAL-BUILDS.md: on by default once proven on a full build)
NATIVE_CC=${NATIVE_CC:-auto}
NATIVE_TOOLS=${NATIVE_TOOLS:-0}
SQFS_EXCLUDE+=('usr/lib/ode-native')
native_setup() {
	[ "$NATIVE_CC" != 0 ] || return 0
	[ -f "$WORK/cross/.ode-cross" ] || { log "No native toolchain (needs distcc's native system)"; return 0; }
	log "Native toolchain inside the build root"
	if ! bash "$HERE/scripts/native-host.sh" "$WORK/cross" "$WORK/cross/ode-native" "$ROOT"; then
		log "WARNING: could not package the native toolchain: distcc only"
		return 0
	fi
	mkdir -p "$ROOT/usr/lib/ode-native"
	mount --bind "$WORK/cross/ode-native" "$ROOT/usr/lib/ode-native"
	mount -o remount,ro,bind "$ROOT/usr/lib/ode-native"
	MOUNTS+=("$ROOT/usr/lib/ode-native")   # unmounted with the rest when the chroot step ends
	CHROOT_ENV+=("ODE_NATIVE=/usr/lib/ode-native" "ODE_NATIVE_TOOLS=$NATIVE_TOOLS")
}
# Nothing in the finished system may name the PC that built it: its processor (a native
# program that asks the machine records it) or its hostname as root@host (the kernel).
native_leaks() {
	local cpu found
	cpu=$(sed -n 's/^model name[[:space:]]*: *//p' /proc/cpuinfo | head -n1 | cut -d' ' -f1-4)
	found=$(cd "$ROOT" && LC_ALL=C grep -rliF -e "${cpu:-no processor name}" -e "root@$(uname -n)" \
		boot etc lib/modules opt usr var/lib --exclude-dir=src --exclude-dir=ode-native 2>/dev/null | head -n 20) || true
	[ -z "$found" ] || die "these files name the PC that built them (rebuild their packages): $found"
}
native_tidy() { rmdir "$ROOT/usr/lib/ode-native" 2>/dev/null || true; }
HOOKS_compile+=(native_setup)   # after distcc_setup (build.d/ runs in name order)
HOOKS_prepare+=(native_tidy native_leaks)
