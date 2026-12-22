# Add-on players (docs/ADDONS.md): every player but ETA, one signed squashfs module each,
# made from the stage-1 packages by scripts/build-addons.sh and listed in the signed
# ode-$BOARD-addons.json, right after configure.sh, while the system still has Portage.
# docs/MODULES.md
#
#   ADDONS   add-on modules to build: all (default), none, or ids from addons/catalog
ADDONS=${ADDONS:-all}
CHROOT_ENV+=("ADDONS=$ADDONS")   # stage 1 compiles only these (packages.d/addon-sets.sh)

# add-ons are emerged on top of the finished system, which no longer has the Gentoo tree
# (configure.sh drops it): keep a hard-linked copy (no extra space) for build-addons.sh
addons_keep_tree() {
	rm -rf "${WORK:?}/addon-tree"
	[ "$ADDONS" = none ] || [ ! -d "$ROOT/var/db/repos/gentoo/profiles" ] ||
		cp -al "$ROOT/var/db/repos/gentoo" "$WORK/addon-tree"
}
addons_build() {
	log "Building the add-on modules"
	ROOT=$ROOT WORK=$WORK OUT=$OUT BOARD=$BOARD ODE_VERSION=$ODE_VERSION RELEASES_URL=$RELEASES_URL \
		UPDATE_SIGNING_KEY=$UPDATE_SIGNING_KEY JOBS=$JOBS ADDONS=$ADDONS \
		bash "$HERE/scripts/build-addons.sh"
	rm -rf "${WORK:?}/addon-tree"
}
HOOKS_prepare+=(addons_keep_tree)
HOOKS_configured+=(addons_build)   # before anything trims the system (build.d/ runs in name order)
