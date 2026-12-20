# Sourced by build-packages.sh, in the stage-1 chroot (docs/LEAN.md, docs/MODULES.md).
#
# 1. package.env flags: packages with their own -O level (package.env/lean: -O3 for the
#    audio DSP) are rebuilt from source when their installed copy or their stored binary
#    package was built at another level (a cached binary keeps its old flags).
# 2. Add-on sets: every sets/ode-addon-<id> (listed in sets/ode-addons) is compiled into
#    binary packages, one set at a time (one that fails leaves only itself out), then the
#    packages that weren't installed before are unmerged again: the base system stays as
#    it was, and scripts/build-addons.sh makes each module from the binary packages
#    (emerge --usepkgonly @ode-addon-<id>).

log "Checking the package.env flags"
# lines: "installed =cat/pkg-ver" or "stored cat/pkg"
ode_opt_drift() {
	python3 - <<'PYEOF'
import glob, re
import portage
from portage.dep import Atom
settings = portage.config(clone=portage.settings)
vdb = portage.db[portage.root]["vartree"].dbapi
bt = portage.db[portage.root]["bintree"]
try:
    bt.populate()
except Exception:
    pass
atoms = set()
for f in glob.glob("/etc/portage/package.env/*") + glob.glob("/etc/portage/package.env"):
    try:
        lines = open(f).read().splitlines()
    except OSError:   # a directory
        continue
    for line in lines:
        w = line.split("#", 1)[0].split()
        if w:
            atoms.add(w[0])
def last_o(flags):
    o = re.findall(r"(?<!\S)-O\S*", flags)
    return o[-1] if o else "-O2"
def drifted(cpv, db):
    settings.setcpv(cpv, mydb=db)
    return last_o(settings.get("CFLAGS", "")) != last_o(db.aux_get(cpv, ["CFLAGS"])[0])
for a in sorted(atoms):
    atom = Atom(a)
    inst = vdb.match(atom)
    for cpv in inst:
        if drifted(cpv, vdb):
            print(f"installed ={cpv}")
    if not inst:
        stored = bt.dbapi.match(atom)
        if stored and drifted(stored[-1], bt.dbapi):
            print(f"stored {atom.cp}")
PYEOF
}
ode_drift=$(ode_opt_drift) || { log "WARNING: could not check the package.env flags"; ode_drift=""; }
ode_rebuild=$(printf '%s\n' "$ode_drift" | awk '$1 == "installed" { print $2 }')
ode_exclude=$(printf '%s\n' "$ode_drift" | awk '$1 == "stored" { printf " --usepkg-exclude %s", $2 }')
if [ -n "$ode_rebuild" ]; then
	echo "  rebuilding for their package.env flags:" $ode_rebuild
	# shellcheck disable=SC2086
	emerge --oneshot --usepkg=n --quiet-build $ode_rebuild
fi
[ -z "$ode_exclude" ] || echo "  compiled again, not from their stored packages:$ode_exclude"

# ADDONS (build.d/addons.sh): all, none, or ids. "none" builds ETA and the base only; the
# players can be compiled by a later build, which reuses everything else from binpkgs.
ode_sets=$(grep -oE '^@ode-addon-[a-z0-9-]+' /etc/portage/sets/ode-addons)
case ${ADDONS:-all} in
	all) ;;
	none) ode_sets= ;;
	*) ode_sets=$(for i in $ADDONS; do printf '%s\n' "$ode_sets" | grep -x "@ode-addon-$i"; done) ;;
esac
if [ -z "$ode_sets" ]; then
	log "No add-on sets to compile (ADDONS=${ADDONS:-all})"
else
log "Compiling the add-on sets into binary packages:" $ode_sets
ode_installed() { ls -d /var/db/pkg/*/* | sed 's|^/var/db/pkg/||' | sort; }
ode_installed > /tmp/ode-before
for s in $ode_sets; do
	# shellcheck disable=SC2086
	emerge --noreplace --quiet-build $ode_exclude "$s" ||
		log "WARNING: add-on ${s#@ode-addon-} did not build; left out"
done
# what the add-ons added: unmerge it again (a package that was there before, maybe at
# another version, stays)
ode_new=$(ode_installed | comm -13 /tmp/ode-before - | while read -r cpv; do
	cp=$(python3 -c 'import sys, portage; print(portage.cpv_getkey(sys.argv[1]))' "$cpv")
	grep -q "^${cp}-[0-9]" /tmp/ode-before || echo "=$cpv"
done)
if [ -n "$ode_new" ]; then
	echo "  binary packages made; taking them out of the system again:" $ode_new
	# shellcheck disable=SC2086
	emerge --unmerge --quiet $ode_new
fi
rm -f /tmp/ode-before
fi
unset ode_drift ode_rebuild ode_exclude ode_new ode_sets
