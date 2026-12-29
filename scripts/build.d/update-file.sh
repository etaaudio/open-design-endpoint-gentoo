# The whole update in one file, to drop on ETA Player (docs/GUIDE.md, Updates): ode-<board>-<version>.update.
# ETA's header (eta-protocol/docs/update.md), then a tar with the signed manifest and the files it lists,
# in the order web/updates.py reads them. Signed with the key that signs the manifest. Not for the Pi 3:
# it can't go back by itself.
update_file() {
	[ -n "$UPDATE_SIGNING_KEY" ] && [ "$BOARD" != rpi3 ] || return 0
	case $ODE_VERSION in v[0-9]*) ;; *) return 0 ;; esac   # a development build: no Pi would take it
	log "Writing the update file for ETA Player"
	local U=ode-$BOARD d f
	d=$(mktemp -d); f=$OUT/$U-${ODE_VERSION#v}.update
	tar --format=ustar --owner=0 --group=0 --numeric-owner -C "$OUT" --transform "s/^$U-//" -cf "$d/tar" \
		"$U-update.json" "$U-update.json.sig" "$U-boot.tar" "$U-root.sqfs"
	python3 "$HERE/scripts/update-header.py" "$BOARD" "$ODE_VERSION" "$ROOT/usr/share/rpi-audio/update-key.pem" "$d/tar" > "$d/header"
	sign_file "$d/header"
	cat "$d/header" "$d/header.sig" "$d/tar" > "$f"
	[ "$(stat -c %s "$f")" -eq $((180 + $(stat -c %s "$d/tar"))) ] || die "${f##*/}: its header isn't 180 bytes"
	rm -rf "$d"
}
HOOKS_release+=(update_file)
