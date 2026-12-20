# Lean root (docs/LEAN.md, docs/MODULES.md): root.sqfs holds only what the base system
# runs. scripts/lean-root.sh trims the root after configure.sh and after the add-on
# modules are built (build.d/addons.sh registers first: build.d/ runs in name order).
#
#   LEAN_ROOT   1: no add-on players, toolchain, Portage, docs, headers or static libraries
#               in the image's root; 0 keeps the whole stage-1 system
#               (default: 1, or 0 with KEEP_PORTAGE_TREE=1)
[ "$KEEP_PORTAGE_TREE" = 1 ] && LEAN_ROOT=${LEAN_ROOT:-0}
LEAN_ROOT=${LEAN_ROOT:-1}
CHROOT_ENV+=(LEAN_ROOT="$LEAN_ROOT")

# lean-root.sh reads Gentoo's profile (@system), and configure.sh drops the Gentoo tree:
# keep a hard-linked copy (no extra space) to lend it
lean_keep_tree() {
	rm -rf "${WORK:?}/lean-tree"
	[ "$LEAN_ROOT" = 1 ] && [ -d "$ROOT/var/db/repos/gentoo/profiles" ] &&
		cp -al "$ROOT/var/db/repos/gentoo" "$WORK/lean-tree"
	return 0
}
lean_root() {
	[ "$LEAN_ROOT" = 1 ] || return 0
	log "Trimming the root to the base system (chroot)"
	if [ -d "$WORK/lean-tree/profiles" ] && [ ! -d "$ROOT/var/db/repos/gentoo/profiles" ]; then
		bind "$WORK/lean-tree" "$ROOT/var/db/repos/gentoo"   # in_chroot unmounts it
	fi
	in_chroot lean-root.sh
	rmdir "$ROOT/var/db/repos/gentoo" "$ROOT/var/db/repos" 2>/dev/null || true
	rm -rf "${WORK:?}/lean-tree"
}
HOOKS_prepare+=(lean_keep_tree)
HOOKS_configured+=(lean_root)
