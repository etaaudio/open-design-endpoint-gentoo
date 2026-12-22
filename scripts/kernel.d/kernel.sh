# Kernel choices (System → Kernel, Pi 4 and 5): sourced by build-kernel.sh after the
# standard kernel, so the CI kernel runner builds them too. docs/MODULES.md
# Other kernels to switch to under System → Kernel, on the Pi 4 and 5 (their firmware's
# tryboot brings the previous kernel back if one doesn't start):
#   lowlatency  the standard kernel plus NO_HZ_FULL and RCU_NOCB_CPU, so cores reserved on
#               the Performance tab (isolcpus= nohz_full= rcu_nocbs=) get no timer ticks
#   bore        lowlatency plus the BORE scheduler (firelzrd/bore-scheduler), pinned to a commit
#   clto        lowlatency built with Clang and ThinLTO (experimental): the kernel is optimised
#               as a whole. On arm64 it also makes READ_ONCE a load-acquire, which costs a little
#   quiet       lowlatency with fewer interrupts on the other cores (experimental): a 100 Hz
#               clock, and quiet.patch, which lets USB DACs with feedback have 4 ms of sound
#               and of feedback per interrupt (snd_usb_audio.bundle_ms=0 turns that off)
# Each goes in /boot/kernels/<name>/ with its modules in /lib/modules/<release>; neither is
# part of the system in RAM (build.d/kernel.sh leaves them out of root.sqfs and packs each as
# ode-<board>-kernel-<name>.tar). A choice that fails to build is left out with a warning.
BORE_URL=https://raw.githubusercontent.com/firelzrd/bore-scheduler/84da188d86c5a055f6c913b737dec1093d93ae84/patches/stable/0001-linux6.18.62-bore-7.0.6.patch
LOWLAT='-d HZ_PERIODIC -d NO_HZ_IDLE -e NO_HZ_FULL -e RCU_NOCB_CPU'
LOWLAT_WANT='CONFIG_NO_HZ_FULL=y CONFIG_RCU_NOCB_CPU=y'

# Clang, LLD and LLVM's tools, ready-made from Gentoo's binary host: they only build this
# kernel, so they needn't be made for the board, and clang_off takes them out again.
clang_on() {
	ls -d /var/db/pkg/*/* | sort > /tmp/before-clang
	command -v getuto >/dev/null && getuto >/dev/null 2>&1
	PKGDIR=/var/tmp/clang-pkgs emerge --oneshot --noreplace --quiet --getbinpkgonly --binpkg-respect-use=n \
		llvm-core/llvm llvm-core/clang llvm-core/lld || return 1
	LLVM_BIN=$(ls -d /usr/lib/llvm/*/bin | sort -V | tail -n1)/
	[ -x "${LLVM_BIN}clang" ] && [ -x "${LLVM_BIN}ld.lld" ] || { echo "  no clang and lld in $LLVM_BIN" >&2; return 1; }
	"${LLVM_BIN}clang" --version | head -n1
}
clang_off() {
	local new
	new=$(ls -d /var/db/pkg/*/* | sort | comm -13 /tmp/before-clang - | sed 's|^/var/db/pkg/|=|')
	# shellcheck disable=SC2086
	[ -z "$new" ] || emerge --unmerge --quiet $new >/dev/null 2>&1 || true
	rm -rf /tmp/before-clang /var/tmp/clang-pkgs
}
kernel_choice() {   # <name> <extra scripts/config args> <CONFIG_ that must be =y> [patch url or file] [clang] [HZ]
	local name=$1 frag="$KFRAG --set-str LOCALVERSION $KLOCAL-$1 $2" want=$3 url=${4:-} hz=${6:-1000}
	local key cache src krel mk=()
	key=$({ printf '%s\n%s\n%s\n%s\n' "${KSRC##*/}" "$frag" "$KCFLAGS" "$url"; [ -z "${5:-}" ] || echo "$5"; [ ! -f "$url" ] || cat "$url"; } | sha256sum | cut -c1-16)
	cache=/var/cache/binpkgs/kernel/ode-$name-$BOARD-$key.tar
	if [ -f "$cache" ]; then
		echo "  cached: $name ($key)"
		tar -C / -xpf "$cache" || return 1
		return 0
	fi
	if [ "${5:-}" = clang ]; then   # the build's own programs still come from GCC
		clang_on || { clang_off; return 1; }
		mk=("LLVM=$LLVM_BIN" LLVM_IAS=1 HOSTCC=gcc HOSTCXX=g++ HOSTLD=ld HOSTAR=ar)
	fi
	src=/var/tmp/kernel-$name
	rm -rf "${src:?}" && cp -a "$KSRC" "$src" || return 1
	cd "$src" || return 1
	if [ -f "$url" ]; then
		patch -p1 --forward --batch < "$url" || { cd /; rm -rf "${src:?}"; return 1; }
	elif [ -n "$url" ]; then
		curl -fsSL --retry 3 "$url" | patch -p1 --forward --batch || { cd /; rm -rf "${src:?}"; return 1; }
	fi
	make -s "${mk[@]}" mrproper && make -s "${mk[@]}" "$DEFCONFIG" || return 1
	# shellcheck disable=SC2086
	./scripts/config $frag && make -s "${mk[@]}" olddefconfig || return 1
	for w in CONFIG_PREEMPT_RT=y "CONFIG_HZ_$hz=y" CONFIG_ARM64_4K_PAGES=y $want; do
		grep -qx "$w" .config || { echo "  $name: config lacks $w" >&2; cd /; rm -rf "${src:?}"; return 1; }
	done
	make "${mk[@]}" -j"$JOBS" KCFLAGS="$KCFLAGS" Image modules dtbs || { cd /; rm -rf "${src:?}"; return 1; }
	krel=$(make -s "${mk[@]}" kernelrelease)
	rm -rf "/lib/modules/$krel" "/boot/kernels/$name"
	make -s "${mk[@]}" -j"$JOBS" INSTALL_MOD_STRIP=1 modules_install || return 1
	rm -f "/lib/modules/$krel/build" "/lib/modules/$krel/source"
	depmod "$krel"
	mkdir -p "/boot/kernels/$name/overlays"
	cp arch/arm64/boot/Image "/boot/kernels/$name/$KIMG"
	cp arch/arm64/boot/dts/broadcom/"$DTB"-*.dtb "/boot/kernels/$name/"
	cp arch/arm64/boot/dts/overlays/*.dtbo "/boot/kernels/$name/overlays/"
	cp .config "/boot/kernels/$name/config"
	echo "$krel" > "/boot/kernels/$name/kernel.release"
	cd /
	rm -rf "${src:?}"
	rm -f /var/cache/binpkgs/kernel/ode-"$name"-"$BOARD"-*.tar
	tar -C / -cpf "$cache" "boot/kernels/$name" "lib/modules/$krel"
	[ "${5:-}" != clang ] || clang_off
	echo "  kernel choice $name: $krel"
}
# KERNEL_CHOICES (build.d/kernel.sh): which to build, e.g. "bore lowlatency". Empty: images
# ship the standard kernel only, and System → Kernel stays hidden.
if [ -z "${KERNEL_CHOICES:-}" ]; then
	log "No kernel choices (KERNEL_CHOICES is empty): the standard kernel only"
elif [ "$BOARD" = rpi4 ] || [ "$BOARD" = rpi5 ]; then
	log "Building the kernel choices ($KERNEL_CHOICES)"
	for choice in $KERNEL_CHOICES; do
		case $choice in
			bore) kernel_choice bore "$LOWLAT -e SCHED_BORE" "$LOWLAT_WANT CONFIG_SCHED_BORE=y" "$BORE_URL" \
				|| log "WARNING: the bore kernel did not build (does BORE's 6.18 patch still apply?); left out" ;;
			lowlatency) kernel_choice lowlatency "$LOWLAT" "$LOWLAT_WANT" \
				|| log "WARNING: the lowlatency kernel did not build; left out" ;;
			clto) kernel_choice clto "$LOWLAT -d LTO_NONE -e LTO_CLANG_THIN" "$LOWLAT_WANT CONFIG_CC_IS_CLANG=y CONFIG_LTO_CLANG_THIN=y" "" clang \
				|| log "WARNING: the clto kernel did not build; left out" ;;
			quiet) kernel_choice quiet "$LOWLAT -d HZ_1000 -e HZ_100 --set-val HZ 100" "$LOWLAT_WANT" /root/kernel.d/quiet.patch "" 100 \
				|| log "WARNING: the quiet kernel did not build (does quiet.patch still apply?); left out" ;;
			*) log "WARNING: unknown kernel choice $choice; left out" ;;
		esac
	done
	cd /
fi
