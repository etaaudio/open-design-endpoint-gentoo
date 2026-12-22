# Lean root, add-on sets and per-board CPU tuning

`root.sqfs` is copied whole into RAM at boot (1 GB on a Pi 3), so it holds only what the base system runs. The stage-1 snapshot keeps everything; the trimming works on the copy that becomes the image.

Files of this feature: `scripts/build.d/lean.sh` (the `LEAN_ROOT` option), `scripts/lean-root.sh`, `scripts/packages.d/addon-sets.sh`, `config/portage/sets/ode-addon-*`, `ode-addons`, `ode-lean-runtime`, `config/portage/package.use/lean`, `config/portage/package.env/lean`, `config/portage/env/o3-dsp.conf`. The per-board CPU flags are board config, in `build.sh`'s board case.

## The base

ETA is the image's only player. The base is:

- `@rpi4-audio` (ETA, the control panel, networking, SSH, Avahi, chrony, syslog, Wi-Fi, ALSA tools, btop, htop) and `@ode-lean-runtime` (tools the panel, updates and `rpi-persist` call: openssl, tar, zstd, xz, gzip, util-linux, coreutils, kmod, shadow, time zones, CA certificates);
- Gentoo's `@system` minus its toolchain and package manager;
- every `acct-user`/`acct-group` (so the add-ons' accounts exist in advance);
- the owners of every service in a runlevel and of the commands the panel, ETA's scripts and the init scripts call;
- what the add-on modules need from the system: the run-time dependencies of their binary packages that the root has (a module only holds what the root lacked);
- and everything all those need at run time (installed `RDEPEND`/`PDEPEND`).

Of GCC only `libstdc++`, `libgcc_s`, `libatomic` and `libgomp` stay. Everything else leaves the root: compilers, headers, Perl, Portage and its database, man/info/doc pages, static libraries, translations other than English, Python's test suite and its `-O`/`-OO` bytecode, the udev hardware database, rare terminal descriptions. The base's package list is in `/usr/share/rpi-audio/base-packages`.

`lean-root.sh` then checks that every program and library still finds its libraries (`ldd`, compared with before the trim), that the tools above still run and that the panel's Python modules load. Anything newly broken stops the build. `LEAN_ROOT=0` (or `KEEP_PORTAGE_TREE=1`) keeps everything.

It runs as a `HOOKS_configured` step after `build.d/addons.sh`'s (build.d runs in name order), so the add-on modules are built against the full system first.

## Add-on sets

One Portage set per add-on, `config/portage/sets/ode-addon-<id>` (ids from `web/endpoints.json`), all listed in `@ode-addons`:

| id | packages |
|---|---|
| `roon` | `media-sound/roonbridge` |
| `lyrion` | `media-sound/squeezelite` |
| `music-assistant` | `media-libs/portaudio` (the venv: `addons/music-assistant/`) |
| `airplay` | `media-sound/shairport-sync`, `media-sound/nqptp` |
| `spotify` | `media-sound/librespot` |
| `hqplayer` | `media-sound/networkaudiod` |
| `tune` | `media-sound/tune-bridge` |
| `upnp` | `media-sound/upmpdcli`, `media-sound/mpd` |

Stage 1 (`packages.d/addon-sets.sh`) compiles each set into binary packages, one at a time (one that fails leaves only itself out), then unmerges what they added, so the base stays as it was. `build-addons.sh` makes each module from those packages (`emerge --usepkgonly @ode-addon-<id>`, see [ADDONS.md](ADDONS.md)): a module is its set's run-time closure minus what the system already has.

## Compiled for each board's CPU

| Board | `-mcpu` | `CPU_FLAGS_ARM` beyond NEON, VFP, CRC32 | Also |
|---|---|---|---|
| Pi 3 (BCM2837, Cortex-A53 r0p4) | `cortex-a53` | none | errata 835769 and 843419 worked around (`-mfix-cortex-a53-835769`, `--fix-cortex-a53-843419`, the same for Rust) |
| Pi 4 (BCM2711, Cortex-A72) | `cortex-a72` | none | |
| Pi 5 (BCM2712, Cortex-A76) | `cortex-a76+crypto` | `aes sha1 sha2 asimddp asimdhp` | |

The arm64 profile sets no `CPU_FLAGS_ARM`, so before this packages left their NEON, CRC and crypto code off. The Pi 3's and Pi 4's chips have no ARMv8 crypto extension. The kernel keeps the board's plain `-mcpu`.

Everything is `-O2`, except the audio DSP libraries (soxr, libsamplerate, alsa-lib, FLAC): `-O3` (`package.env/lean`). Same arithmetic (no `-ffast-math`), no LTO, nothing that adds buffering or latency. `addon-sets.sh` rebuilds any of them whose installed copy or stored binary package was built at another `-O` level.

`package.use/lean` keeps libraries out of the base: sudo without a mail server, chrony without NTS (GnuTLS), Avahi without GLib, elfutils without debuginfod (curl), ffmpeg (AirPlay only) without video, fonts or subtitles, and no docs or examples.
