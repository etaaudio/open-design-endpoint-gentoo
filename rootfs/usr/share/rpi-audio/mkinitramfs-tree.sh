#!/bin/sh
# Assemble the RAM-boot initramfs tree in $1 (default /var/tmp/initramfs).
# Run inside the build chroot; build.sh packs the tree into /boot/initramfs8.
set -eu
OUT=${1:-/var/tmp/initramfs}
SRC=/usr/share/rpi-audio/initramfs

# the kernel the build made (build-kernel.sh), or KV=<release> for another one
KV=${KV:-$(cat /usr/share/rpi-audio/kernel.release 2>/dev/null || true)}
[ -n "$KV" ] && [ -d "/lib/modules/$KV" ] || { echo "no modules for kernel '$KV' in /lib/modules" >&2; exit 1; }

# a dynamic binary asks for a program interpreter (static glibc ones still contain the
# loader's name as a string, so don't grep for that)
if readelf -l /bin/busybox | grep -q 'program interpreter'; then
	echo "/bin/busybox is not static (emerge sys-apps/busybox with USE=static)" >&2; exit 1
fi

rm -rf "$OUT"
mkdir -p "$OUT"/bin "$OUT"/proc "$OUT"/sys "$OUT"/dev "$OUT"/lib/modules
cp /bin/busybox "$OUT"/bin/busybox
ln -s busybox "$OUT"/bin/sh
install -m 0755 "$SRC"/init "$OUT"/init
mkdir -p "$OUT"/hooks     # optional parts' boot hooks (init, docs/MODULES.md)
for h in "$SRC"/hooks/*.sh; do [ -f "$h" ] && install -m 0644 "$h" "$OUT"/hooks/; done

# filesystems the init needs; built-in ones show up as "builtin" and are skipped
: > "$OUT"/lib/modules/order
for mod in loop squashfs overlay ext4; do
	modprobe -S "$KV" --show-depends "$mod" 2>/dev/null | while read -r kind path _; do
		[ "$kind" = insmod ] || continue
		name=$(basename "$path"); base=${name%.ko*}.ko
		[ -e "$OUT/lib/modules/$base" ] && continue
		case $name in
		*.ko.xz) xz -dc "$path" > "$OUT/lib/modules/$base" ;;
		*.ko.zst) zstd -qdc "$path" > "$OUT/lib/modules/$base" ;;
		*.ko.gz) gzip -dc "$path" > "$OUT/lib/modules/$base" ;;
		*) cp "$path" "$OUT/lib/modules/$base" ;;
		esac
		echo "$base" >> "$OUT"/lib/modules/order
	done
done
echo "initramfs for $KV: $(tr '\n' ' ' < "$OUT"/lib/modules/order)"
