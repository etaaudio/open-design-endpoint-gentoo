# Native compilers on an x86_64 host (docs/MODULES.md). Under qemu every compiler runs
# emulated; with this, compile jobs go to a native aarch64 cross-compiler of the same GCC
# version, built from the same Gentoo tree (scripts/distcc-host.sh), through distcc on
# 127.0.0.1:$DISTCC_PORT (3633: not distcc's usual 3632, which a host distccd may hold;
# another port lets two builds run side by side). Only preprocessing and the build scripts stay emulated: several times faster.
# Stage 1 and the kernel use it (scripts/packages.d/distcc.pre.sh); the packages come out
# the same. If the versions ever differ, the build compiles the slow way, with a warning.
#
#   DISTCC   auto (default: on when the host isn't arm64), 1, or 0
DISTCC=${DISTCC:-auto}
DISTCC_PORT=${DISTCC_PORT:-3633}
if [ "$DISTCC" = auto ]; then
	[ "$(uname -m)" = aarch64 ] && DISTCC=0 || DISTCC=1
fi
distcc_setup() {
	[ "$DISTCC" = 1 ] || return 0
	log "Native compilers for the emulated build (distcc)"
	local v
	v=$(DISTCC_PORT=$DISTCC_PORT bash "$HERE/scripts/distcc-host.sh" "$WORK/cross" "$JOBS" "$ROOT" | tail -n 1) || v=
	# build.sh's cleanup takes the native system's mounts down with its own, when the
	# stage-1 chroot step ends or the build stops. Never rm -rf $WORK/cross while mounted.
	MOUNTS+=("$WORK/cross/proc" "$WORK/cross/sys" "$WORK/cross/dev")
	if [ -n "$v" ]; then
		CHROOT_ENV+=("ODE_DISTCC=127.0.0.1:$DISTCC_PORT/$JOBS" "ODE_DISTCC_GCC=$v")
	else
		log "WARNING: no native compilers (scripts/distcc-host.sh failed): compiling under emulation"
	fi
}
HOOKS_compile+=(distcc_setup)
