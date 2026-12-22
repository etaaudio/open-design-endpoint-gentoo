# Add-ons

ODE's image ships one audio player, ETA. Every other player is an add-on that the user
installs from the control panel: click **Install** next to it in the side menu, under "Not installed".

| id | Player | Packages (fallback, `addons/catalog`) |
|---|---|---|
| airplay | AirPlay 2 | shairport-sync, nqptp |
| roon | Roon Bridge | roonbridge |
| lyrion | Squeezelite | squeezelite |
| music-assistant | Sendspin | portaudio + a pip venv in /opt/sendspin |
| spotify | Spotify Connect | librespot |
| hqplayer | HQPlayer NAA | networkaudiod |
| tune | Tune bridge | tune-bridge |
| upnp | UPnP / OpenHome | upmpdcli, mpd |

ETA always sorts first in the sidebar, then installed players, then the rest.

## Format: one squashfs per add-on, an extra lower layer of the root

An add-on module is a squashfs holding only the files that the player's packages add to
the base system. The release builds one module per add-on and board.

**On the card.** Modules live on ODE_DATA at `addons/<id>-<version>.sqfs`. They're listed
in `addons/installed`, one per line: `<id> <base version> <sha256> <size> <file>`.
ODE_DATA was chosen over ODE_SYSTEM for three reasons:
- ODE_DATA grows to fill the card. ODE_SYSTEM is sized for two root.sqfs copies only.
- System updates never touch ODE_DATA, so modules survive them.
- ODE_DATA already holds what's specific to this Pi.

**At boot**, the initramfs (`initramfs/hooks/addons.sh`) checks each recorded module. It uses
the module only if it was made for the running version and its SHA-256 still matches the
record. It then loop-mounts the module read-only, straight from the card, and stacks it
as one more lower layer of the root overlay:

    lowerdir = <addon>:<addon>:...:[kernel modules:]/lower (root.sqfs)

The module is never copied into RAM, so it costs only page cache, which the kernel can
reclaim. That matters on the 1 GB Pi 3. When a module is mounted, ODE_DATA stays mounted
read-only at `/mnt/rpi-ram/data`. `rpi-persist save` remounts it read-write while it saves
settings.

The initramfs also does two things when it stacks a module:
- **Accounts.** The module's users and groups are merged into the saved `/etc/passwd`,
  `group`, `shadow` and `gshadow`, the same way a new system's accounts are.
- **Old copies.** A live install copied some files into /etc and /var. If a saved copy
  matches the module's file exactly, it's dropped, so a newer module shows through. Files
  the user changed are kept.

**Without a restart.** The root overlay can't take a new layer while it's running. So
Install mounts the module at `/mnt/rpi-ram/addons/<id>` and links it into the live system:
- Under /etc, /var, /home and /root, which are saved with the settings, new files are
  copied and new directories are made.
- Anywhere else (usr, opt...), a missing path becomes a symlink into the module, a whole
  directory where possible.
- Nothing the system already has is changed.
- The module's accounts are merged into /etc, and `ldconfig` runs.

At the next boot the module is a lower layer instead. The symlinks lived only in RAM, and
the initramfs drops the copies that match the module.

**Why not other formats?**
- *Copy files into the overlay's upper layer.* That costs RAM for the whole player, and
  the files would be saved into persist.tar.
- *A tar unpacked on every boot.* That also costs RAM, plus boot time.
- *Binary packages emerged on the Pi.* That needs Portage, which the image doesn't carry.

A squashfs is compressed, read-only, mountable straight from the card, and its checksum
can be checked as one file.

## Trust: verified before use

Modules are trusted the same way as ODE's updates:

1. **The signed list.** The release publishes `ode-<board>-addons.json`. It lists, for one
   base version, each module's URL, size, SHA-256 and packages. It's signed with the
   update key (Ed25519) as `ode-<board>-addons.json.sig`.
2. **Where the Pi looks.** It fetches the list from the **running version's** release:
   `<releases>/download/<version>/…`, not `latest`, because modules must match the base
   they go on.
3. **Checks on the Pi.** It verifies the signature with `/usr/share/rpi-audio/update-key.pem`
   before reading the list. Then it checks the board, the base version and every entry.
4. **The download.** The module streams onto ODE_DATA as `<file>.part` while it's hashed.
   It gets its final name and a record only if the size and SHA-256 match the signed list.
   Otherwise the `.part` file is deleted, and nothing is mounted, linked or recorded. (Like
   updates, the download streams to the card rather than RAM. Nothing the system uses is
   written before the check.)
5. **At every boot.** The initramfs checks the SHA-256 again before mounting.

A dev build (`dev-…`) has no release. Its add-ons can come from `ODE_ADDONS_URL`, a
directory holding a list signed with the matching key.

## Across ODE updates

A module only goes on the base version it was built for.

- **Before restarting**, `updates.py` calls `addons.prefetch(<new version>)`. That
  downloads and verifies the new version's module for every add-on installed here. The new
  system's first boot then stacks them. The old version's modules stay, so going back to
  the old slot still works.
- **At boot**, the `ode-addons` service (`svcctl addon-refresh`) looks for installed
  add-ons that weren't stacked: an update that came offline, or a module that failed its
  check. It fetches them for this version and brings them in live. It retries for about
  10 minutes while the network comes up.
- **Cleanup.** Once no update is waiting to be settled, modules made for other versions
  are deleted.
- If a release doesn't publish an add-on any more, its tab says so and the player stays off.

## Removing

Remove (on an installed add-on's tab, two clicks):
1. Stops the player's services and takes them out of the runlevel. Its settings in
   /etc/rpi-audio stay, for a reinstall.
2. Deletes its modules and records from ODE_DATA.

If it was installed live, its links and unchanged copies go, and it's unmounted. If the
initramfs stacked it, its files stay in the running system until the restart, and the
panel already shows it as not installed (`/run/ode-addons/removed`).

## Building (scripts/build-addons.sh)

`scripts/build.d/addons.sh` runs `scripts/build-addons.sh` in STAGE=image (and all), after the system is
final. It needs the stage-1 binary packages in `$WORK/binpkgs`. For each id in
`addons/catalog`:

1. Overlay-mount a writable layer over the finished `$ROOT`, which stays read-only.
2. In a chroot there, `emerge --usepkgonly --noreplace @ode-addon-<id>`. The set comes
   from `config/portage/sets/ode-addon-<id>`; until that exists, the catalog's fallback
   atoms are used. Then copy in `addons/<id>/rootfs/` and run
   `addons/<id>/post-install.sh`.
3. The upper layer is the difference. These are pruned from it:
   - overlay whiteouts and `trusted.*` xattrs;
   - build leftovers (portage config, logs, caches, ld.so.cache, env-update output);
   - every file the base already has, except the account files.
4. `mksquashfs` (xz) writes it as `$OUT/ode-<board>-addon-<id>.sqfs`.

At the end it writes the list `ode-<board>-addons.json`, signs it if `UPDATE_SIGNING_KEY`
is set, and checks the signature against the key in the image. An add-on that can't be
built (no binary package) is left out with a warning, and the release still goes out.
`ADDONS=none|all|"<ids>"` chooses what to build, in stage 1 (which players are compiled) and after it (which modules are made). `ADDONS=none` makes an ETA-only image fast; a later build with the default compiles the players and reuses everything else from the binary packages.

The Gentoo tree is needed for the profile, and configure.sh deletes it. So `scripts/build.d/addons.sh` keeps
a hard-linked copy in `$WORK/addon-tree` while the add-ons build.

## On the Pi

- `svcctl addon-install <id>` and `svcctl addon-remove <id>` run as root, in the
  background. Progress goes to `/run/ode-addons/<id>.json`.
- `svcctl addon-refresh` runs at boot.
- `POST /api/endpoints/<id>/install` and `POST /api/endpoints/<id>/remove` start a job.
- `GET /api/endpoints` carries each add-on's `addon: true` and its `job` (state, progress,
  message). While a job runs, the panel polls every 1.5 s.

## Where the add-on code lives

As a feature in its own files (docs/MODULES.md): `web/addons.py` (the work),
`web/features/addons.{py,js,css}` (routes, svcctl commands, the page),
`rootfs/usr/share/rpi-audio/initramfs/hooks/addons.sh` (boot),
`scripts/build.d/addons.sh` and `scripts/configure.d/addons.sh` (build), plus
`scripts/build-addons.sh`, `addons/` and `rootfs/etc/init.d/ode-addons`.
