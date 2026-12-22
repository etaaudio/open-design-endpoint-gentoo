# Kernel choices (System → Kernel, Pi 4 and 5): sourced by build-kernel.sh after the
# standard kernel, so the CI kernel runner builds them too. docs/MODULES.md
# Other kernels to switch to under System → Kernel, on the Pi 4 and 5 (their firmware's
# tryboot brings the previous kernel back if one doesn't start). Each is the standard kernel
# plus one thing:
#   bore        the BORE scheduler (firelzrd/bore-scheduler), pinned to a commit
#   lowlatency  NO_HZ_FULL and RCU_NOCB_CPU, so cores reserved on the Performance tab
#               (isolcpus= nohz_full= rcu_nocbs=) get no timer ticks at all
# Each goes in /boot/kernels/<name>/ with its modules in /lib/modules/<release>; neither is
# part of the system in RAM (build.d/kernel.sh leaves them out of root.sqfs and packs each as
# ode-<board>-kernel-<name>.tar). A choice that fails to build is left out with a warning.
BORE_URL=https://raw.githubusercontent.com/firelzrd/bore-scheduler/19cfa07068e359e7c0b00fd12b1738f1416a0e5d/patches/stable/0001-linux6.18.62-bore-7.0.4.patch
kernel_choice() {   # <name> <extra scripts/config args> <CONFIG_ that must be =y> [patch url]
	local name=$1 frag="$KFRAG --set-str LOCALVERSION $KLOCAL-$1 $2" want=$3 url=${4:-}
	local key cache src krel
	key=$(printf '%s\n%s\n%s\n%s\n' "${KSRC##*/}" "$frag" "$KCFLAGS" "$url" | sha256sum | cut -c1-16)
	cache=/var/cache/binpkgs/kernel/ode-$name-$BOARD-$key.tar
	if [ -f "$cache" ]; then
		echo "  cached: $name ($key)"
		tar -C / -xpf "$cache" || return 1
		return 0
	fi
	src=/var/tmp/kernel-$name
	rm -rf "${src:?}" && cp -a "$KSRC" "$src" || return 1
	cd "$src" || return 1
	if [ -n "$url" ]; then
		curl -fsSL --retry 3 "$url" | patch -p1 --forward --batch || { cd /; rm -rf "${src:?}"; return 1; }
	fi
	make -s mrproper && make -s "$DEFCONFIG" || return 1
	# shellcheck disable=SC2086
	./scripts/config $frag && make -s olddefconfig || return 1
	for w in CONFIG_PREEMPT_RT=y CONFIG_HZ_1000=y CONFIG_ARM64_4K_PAGES=y $want; do
		grep -qx "$w" .config || { echo "  $name: config lacks $w" >&2; cd /; rm -rf "${src:?}"; return 1; }
	done
	make -j"$JOBS" KCFLAGS="$KCFLAGS" Image modules dtbs || { cd /; rm -rf "${src:?}"; return 1; }
	krel=$(make -s kernelrelease)
	rm -rf "/lib/modules/$krel" "/boot/kernels/$name"
	make -s -j"$JOBS" INSTALL_MOD_STRIP=1 modules_install || return 1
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
	echo "  kernel choice $name: $krel"
}
# KERNEL_CHOICES (build.d/kernel.sh): which to build, e.g. "bore lowlatency". Empty, the
# default for now: images ship the standard kernel only, and System → Kernel stays hidden.
if [ -z "${KERNEL_CHOICES:-}" ]; then
	log "No kernel choices (KERNEL_CHOICES is empty): the standard kernel only"
elif [ "$BOARD" = rpi4 ] || [ "$BOARD" = rpi5 ]; then
	log "Building the kernel choices ($KERNEL_CHOICES)"
	for choice in $KERNEL_CHOICES; do
		case $choice in
			bore) kernel_choice bore '-e SCHED_BORE' CONFIG_SCHED_BORE=y "$BORE_URL" \
				|| log "WARNING: the bore kernel did not build (does BORE's 6.18 patch still apply?); left out" ;;
			lowlatency) kernel_choice lowlatency '-d HZ_PERIODIC -d NO_HZ_IDLE -e NO_HZ_FULL -e RCU_NOCB_CPU' \
				'CONFIG_NO_HZ_FULL=y CONFIG_RCU_NOCB_CPU=y' \
				|| log "WARNING: the lowlatency kernel did not build; left out" ;;
			*) log "WARNING: unknown kernel choice $choice; left out" ;;
		esac
	done
	cd /
fi
