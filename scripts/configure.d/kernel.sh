# Kernel choices (System → Kernel): an initramfs for each, with its own modules (the
# boot partition and its update package get it in build.d/kernel.sh). docs/MODULES.md
for k in /boot/kernels/*/kernel.release; do
	[ -f "$k" ] || continue
	d=${k%/kernel.release}
	KV=$(cat "$k") /usr/share/rpi-audio/mkinitramfs-tree.sh "/var/tmp/initramfs-${d##*/}"
done
