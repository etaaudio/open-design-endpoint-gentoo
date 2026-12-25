#!/bin/bash
# The real-time kernel, in the stage-1 chroot. Run by build-packages.sh (the last step of
# stage 1), and on its own by build.sh STAGE=kernel: a parallel CI job that compiles the
# kernel on a second runner while the first compiles the packages, then hands it over.
#
# Our own kernel: the Raspberry Pi Foundation's source ($DEFCONFIG for this board),
# fully preemptible (PREEMPT_RT, in mainline since 6.12) for steady audio latency,
# 1000 Hz tick (100 on the Pi 4: fewer interrupts), compiled for the board's CPU.
# The Pi 5 kernel uses 4K pages (its defconfig has 16K), which some closed-source endpoints still assume. Cached by source
# version and config (a tar in /var/cache/binpkgs/kernel), so a rebuild only recompiles it
# when one of those changes.
#
#   KERNEL_ONLY=1   build (or find) the cached tar and stop; don't install it (the side job)
#   KERNEL_WAIT=N   the side job is compiling it: wait up to N minutes for its tar to
#                   appear in /var/cache/binpkgs/kernel before compiling it here
#
# Other kernels (optional parts) are scripts/kernel.d/*.sh, sourced after this one with
# KSRC, KFRAG, KCFLAGS and the cache dir; they cache their own tars next to KCACHE, so
# the side job hands them over too.
set -euo pipefail
source /etc/profile
# /etc/profile resets PATH: put back the compiler folder that distcc or the native
# toolchain set up in stage 1 (packages.d), or the kernel compiles emulated
if [ -d /usr/lib/distcc/bin ]; then PATH=/usr/lib/distcc/bin:$PATH; fi
# "Linux version ... (user@host)": not the name of the machine that built it
export KBUILD_BUILD_USER=ode KBUILD_BUILD_HOST=ode
log() { printf '\n\033[1;34m--> %s\033[0m\n' "$*"; }
SIDE=/var/cache/binpkgs/.side
kernel_parts() { local f; for f in /root/kernel.d/*.sh; do [ -f "$f" ] && . "$f"; done; cd /; }

if [ "${KERNEL_ONLY:-0}" = 1 ] && [ ! -e /var/db/repos/gentoo/.ode-tree ]; then
	emerge-webrsync -q   # on its own (build.sh STAGE=kernel) without a pinned tree
fi

log "Building the real-time kernel"
emerge --noreplace --quiet-build sys-kernel/raspberrypi-sources sys-devel/bc app-alternatives/lex \
	app-alternatives/yacc dev-libs/elfutils
KSRC=$(ls -d /usr/src/linux-*raspberrypi* | sort -V | tail -n1)
[ -d "$KSRC" ] || { echo "no raspberrypi-sources tree in /usr/src" >&2; exit 1; }
case $BOARD in
	rpi4) KHZ=100; HZFRAG='-d HZ_1000 -d HZ_250 -d HZ_300 -e HZ_100 --set-val HZ 100' ;;
	*) KHZ=1000; HZFRAG='-d HZ_100 -d HZ_250 -d HZ_300 -e HZ_1000 --set-val HZ 1000' ;;
esac
KFRAG='
-d PREEMPT_NONE -d PREEMPT_VOLUNTARY -d PREEMPT -d PREEMPT_DYNAMIC -e EXPERT -e PREEMPT_RT
'"$HZFRAG"'
--set-str LOCALVERSION '"$KLOCAL"' -d LOCALVERSION_AUTO
-d ARM64_16K_PAGES -d ARM64_64K_PAGES -e ARM64_4K_PAGES
-d HZ_PERIODIC -d NO_HZ_IDLE -e NO_HZ_FULL -e RCU_NOCB_CPU
'
# (the last line: cores reserved with isolcpus= nohz_full= rcu_nocbs= get no timer ticks at all)
# USB DACs with feedback: 4 ms of sound and feedback per interrupt (snd_usb_audio.bundle_ms)
USB_PATCH=/root/kernel.d/usb-bundle.patch
usb_patch() { grep -q bundle_ms "$1/sound/usb/card.c" || patch -d "$1" -p1 --forward --batch < "$USB_PATCH"; }
KCFLAGS="-mcpu=$MCPU"
KEY=$({ printf '%s\n%s\n%s\n' "${KSRC##*/}" "$KFRAG" "$KCFLAGS"; cat "$USB_PATCH"; } | sha256sum | cut -c1-16)
KCACHE=/var/cache/binpkgs/kernel/ode-rt-$BOARD-$KEY.tar
echo "  ${KSRC##*/}, key $KEY"

if [ "${KERNEL_ONLY:-0}" = 1 ] && grep -qx "kernel/${KCACHE##*/}" "$SIDE/index.txt" 2>/dev/null; then
	echo "  already among the stored packages: nothing to compile"
	kernel_parts
	exit 0
fi

if [ ! -f "$KCACHE" ] && [ "${KERNEL_WAIT:-0}" -gt 0 ]; then
	log "Waiting for the kernel from the parallel job (up to $KERNEL_WAIT min)"
	for ((i = 0; i < KERNEL_WAIT * 2; i++)); do
		[ -f "$KCACHE" ] || [ -e "$SIDE/kernel.failed" ] || [ -e "$SIDE/kernel.done" ] && break
		sleep 30
	done
	if [ -f "$KCACHE" ]; then echo "  handed over after $((i / 2)) min"
	else echo "  not handed over (${KCACHE##*/} missing); compiling it here"; fi
fi

if [ -f "$KCACHE" ]; then
	echo "  cached: ${KSRC##*/} ($KEY)"
	[ "${KERNEL_ONLY:-0}" = 1 ] && { kernel_parts; exit 0; }
	tar -C / -xpf "$KCACHE"
else
	mkdir -p /usr/share/rpi-audio
	cd "$KSRC"
	usb_patch "$KSRC" || { echo "usb-bundle.patch no longer applies to ${KSRC##*/}" >&2; exit 1; }
	make -s mrproper
	make -s "$DEFCONFIG"
	# shellcheck disable=SC2086
	./scripts/config $KFRAG
	make -s olddefconfig
	for want in CONFIG_PREEMPT_RT=y "CONFIG_HZ_$KHZ=y" CONFIG_ARM64_4K_PAGES=y CONFIG_NO_HZ_FULL=y CONFIG_RCU_NOCB_CPU=y CONFIG_USB_XHCI_PLATFORM=y CONFIG_NET_RX_BUSY_POLL=y; do   # the last two: otg_mode=1 in boot/config.txt, ETA's net_collect
		grep -qx "$want" .config || { echo "kernel config lacks $want" >&2; exit 1; }
	done
	make -j"$JOBS" KCFLAGS="$KCFLAGS" Image modules dtbs
	KREL=$(make -s kernelrelease)
	rm -rf "/lib/modules/$KREL"
	make -s -j"$JOBS" INSTALL_MOD_STRIP=1 modules_install   # one core took 18 min emulated (build 4)
	rm -f "/lib/modules/$KREL/build" "/lib/modules/$KREL/source"
	cp arch/arm64/boot/Image "/boot/$KIMG"
	cp arch/arm64/boot/dts/broadcom/"$DTB"-*.dtb /boot/
	mkdir -p /boot/overlays
	cp arch/arm64/boot/dts/overlays/*.dtbo /boot/overlays/
	[ -f arch/arm64/boot/dts/overlays/README ] && cp arch/arm64/boot/dts/overlays/README /boot/overlays/
	cp .config "/boot/config-$KREL"
	echo "$KREL" > /usr/share/rpi-audio/kernel.release
	mkdir -p "${KCACHE%/*}"
	rm -f "${KCACHE%/*}"/ode-rt-"$BOARD"-*.tar
	# shellcheck disable=SC2046
	tar -C / -cpf "$KCACHE.tmp" "boot/$KIMG" boot/overlays "lib/modules/$KREL" \
		usr/share/rpi-audio/kernel.release "boot/config-$KREL" $(cd / && ls boot/"$DTB"-*.dtb)
	mv "$KCACHE.tmp" "$KCACHE"
	make -s clean
	cd /
	[ "${KERNEL_ONLY:-0}" = 1 ] && { kernel_parts; exit 0; }
fi
KREL=$(cat /usr/share/rpi-audio/kernel.release)
grep -qx CONFIG_PREEMPT_RT=y "/boot/config-$KREL" || { echo "kernel $KREL is not PREEMPT_RT" >&2; exit 1; }
depmod "$KREL"
echo "  kernel $KREL: PREEMPT_RT, HZ=$KHZ, NO_HZ_FULL, $KCFLAGS"
kernel_parts
