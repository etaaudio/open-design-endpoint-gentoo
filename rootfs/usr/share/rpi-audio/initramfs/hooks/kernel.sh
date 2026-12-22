# Kernel choices (System → Kernel): a slot whose kernel isn't the standard one has that
# kernel's modules as <slot>/modules.sqfs, laid over the system as one more lower layer.
KM=
kernel_system() {
	[ -f "/system/$SLOT/modules.sqfs" ] || return 0
	if [ "$MODE" = ram ]; then
		cp "/system/$SLOT/modules.sqfs" /ram/modules.sqfs || { msg "copy of modules.sqfs into RAM failed"; return 1; }
		KM=/ram/modules.sqfs
	else
		KM=/system/$SLOT/modules.sqfs
	fi
}
kernel_lower() {
	[ -n "$KM" ] || return 0
	mkdir -p /kmod
	if mount -t squashfs -o loop,ro "$KM" /kmod; then
		LOWER=/kmod:$LOWER
		msg "kernel modules from $SLOT/modules.sqfs"
	else
		msg "cannot mount $SLOT/modules.sqfs: this kernel's modules are missing"
	fi
}
HOOKS_system="$HOOKS_system kernel_system"
HOOKS_lower="$HOOKS_lower kernel_lower"
