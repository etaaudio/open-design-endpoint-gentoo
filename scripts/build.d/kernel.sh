# Kernel choices (System → Kernel, Pi 4 and 5): what System → Kernel installs is one tar
# per kernel, holding what goes in a boot slot (a/: kernel, device trees, overlays,
# initramfs) and, for the choices, their modules as modules.sqfs, which the initramfs
# lays over the system (initramfs/hooks/kernel.sh). "standard" is this image's own
# kernel, for going back. Listed, with checksums, in the signed update manifest under
# "kernels". Built in scripts/kernel.d/kernel.sh. docs/MODULES.md
#
#   KERNEL_CHOICES   kernels to build besides the standard one, "lowlatency quiet", or empty
#                    for the standard kernel only (default: lowlatency, and on the Pi 4 the
#                    experimental quiet too, until it has proved itself or not). kernel.d can
#                    also build bore and clto, left out since they measured no better there
case $BOARD in rpi4) KERNEL_CHOICES=${KERNEL_CHOICES-lowlatency quiet} ;; *) KERNEL_CHOICES=${KERNEL_CHOICES-lowlatency} ;; esac
CHROOT_ENV+=("KERNEL_CHOICES=$KERNEL_CHOICES")
SQFS_EXCLUDE+=('usr/lib/modules/*-ode-rt-*')   # the choices' modules: in their own packages

kernel_pack() {
	local KP name kd kr krel U=ode-$BOARD KERNELS=()
	ls "$ROOT"/boot/kernels/*/kernel.release >/dev/null 2>&1 || return 0
	log "Packing the kernel choices"
	KP=$WORK/kernels
	rm -rf "${KP:?}"; mkdir -p "$KP/standard/a"
	cp -a "$BOOTFS/a/." "$KP/standard/a/"
	rm -f "$KP/standard/a/cmdline.txt"
	cat "$ROOT/usr/share/rpi-audio/kernel.release" > "$KP/standard/kernel.release"
	KERNELS+=(standard)
	for kr in "$ROOT"/boot/kernels/*/kernel.release; do
		kd=${kr%/kernel.release}; name=${kd##*/}; krel=$(cat "$kr")
		[ -d "$ROOT/var/tmp/initramfs-$name" ] || die "no initramfs for the $name kernel"
		mkdir -p "$KP/$name/a/overlays" "$KP/$name/mods/usr/lib/modules"
		cp "$kd/$KIMG" "$kd/$DTB"-*.dtb "$KP/$name/a/"
		cp -a "$kd/overlays/." "$KP/$name/a/overlays/"
		echo "Device tree overlays for ODE" > "$KP/$name/a/overlays/README"
		( cd "$ROOT/var/tmp/initramfs-$name" &&
			find . -print0 | cpio --null -o -H newc --owner=0:0 --quiet | gzip -9 ) > "$KP/$name/a/initramfs8"
		cp -a "$ROOT/usr/lib/modules/$krel" "$KP/$name/mods/usr/lib/modules/"
		mksquashfs "$KP/$name/mods" "$KP/$name/modules.sqfs" -noappend -comp xz -all-root -no-progress >/dev/null
		rm -rf "${KP:?}/${name:?}/mods"
		echo "$krel" > "$KP/$name/kernel.release"
		KERNELS+=("$name")
	done
	local sep=
	for name in "${KERNELS[@]}"; do
		tar -C "$KP/$name" --owner=0 --group=0 --numeric-owner --sort=name \
			-cf "$OUT/$U-kernel-$name.tar" .
		echo "  $U-kernel-$name.tar: $(cat "$KP/$name/kernel.release"), $(( $(stat -c %s "$OUT/$U-kernel-$name.tar") / 1048576 )) MB"
	done
	{
		printf '{'
		for name in "${KERNELS[@]}"; do
			printf '%s\n    %s' "$sep" "$(file_json "$name" "$OUT/$U-kernel-$name.tar")"
			sep=,
		done
		printf '\n  }'
	} > "$WORK/manifest.d/kernels.json"
	rm -rf "${KP:?}"
}
HOOKS_boot+=(kernel_pack)
