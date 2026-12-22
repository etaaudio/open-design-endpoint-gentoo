# Adding to ODE without merge conflicts

ODE is built so that a new feature is **new files**, not edits to shared ones. Two
branches that add different features then never touch the same lines, and merge cleanly.

The core files (`build.sh`, the chroot scripts, the initramfs `init`, `server.py`,
`svcctl`, `app.js`, `index.html`, `app.css`, the panel's ebuild) each load whatever is in
their folder below. A feature drops its pieces in, one file per place, named after the
feature (`kernel`, `addons`, ...):

| Where | Folder | What a file there does |
|---|---|---|
| Build options and image steps | `scripts/build.d/<name>.sh` | Sourced by `build.sh` after its own options. Sets its options (documented at its top), `CHROOT_ENV+=(NAME=value)` for the chroot, `SQFS_EXCLUDE+=('pattern')`, and adds functions to `HOOKS_compile` (before stage 1 or the kernel compiles), `HOOKS_prepare` (before `configure.sh`), `HOOKS_configured`, `HOOKS_boot` or `HOOKS_release`. `file_json`, `sign_file` and `$WORK/manifest.d/<key>.json` extend the signed update manifest. |
| Stage 1 (packages) | `scripts/packages.d/<name>.sh` | Sourced in the chroot at the end of `build-packages.sh`, before the kernel; `<name>.pre.sh` before anything compiles. Part of the packages cache key. |
| Kernels | `scripts/kernel.d/<name>.sh` | Sourced by `build-kernel.sh` after the standard kernel, on the kernel runner too. Caches its own tars in `/var/cache/binpkgs/kernel/`. Part of the cache key. |
| System setup | `scripts/configure.d/<name>.sh` | Sourced at the end of `configure.sh` (after the initramfs is assembled). |
| Boot | `rootfs/usr/share/rpi-audio/initramfs/hooks/<name>.sh` | Sourced by the initramfs `init`. Adds functions to `HOOKS_system`, `HOOKS_lower`, `HOOKS_data` or `HOOKS_accounts` (see the top of `init`). |
| Panel, server side | `web/features/<name>.py` | `ROUTES`, `COMMANDS` (svcctl), `endpoint_view`, `installed`, `before_restart`: see `web/features/__init__.py`. |
| Panel, page | `web/features/<name>.js` and `.css` | Served together as `/features.js` and `/features.css`. Hooks in with `ODE.on("system-build" \| "system-open" \| "endpoint-build" \| "endpoint-update" \| "render" \| "updates", ...)`: see the end of `app.js`. A System section goes in the box `system-build` passes. |
| Panel, the system under it | `web/host.py` | Services, the boot partition and applying network changes: all the panel knows about OpenRC and dhcpcd. [eta-pi-image](https://github.com/etaaudio/eta-pi-image) (Debian) runs this same panel, at a pinned commit, with its own `host.py` in place of ours; so nothing else in `web/` may call `rc-service` and the like, and its function names stay as they are. |
| Docs | `docs/<NAME>.md` | One file per feature; `GUIDE.md` links to it in one line. |

Rules that keep it that way:

- **Don't edit a core file to add a feature.** If a feature needs a hook that isn't
  there, add the hook point to the core in its own small commit on `main` first, then
  build the feature on it.
- **No lists of files in core files.** The ebuild installs `*.py`, `features/*` and so
  on by glob; the workflows' path filters use folders.
- **One feature, one name.** All its files share it, so a reviewer sees the whole
  feature by name, and removing it is deleting those files.
- **A new system account gets a fixed number:** a line in
  `rootfs/usr/share/rpi-audio/accounts`. Saved settings keep owners as numbers.
- **Shared data files are append-only by line** (sets, `package.use/*`): add a file of
  your own (`config/portage/package.use/<name>`) rather than editing someone else's.
- **Branch from the latest `main`, merge `main` in often,** and keep a feature branch to
  one feature.
