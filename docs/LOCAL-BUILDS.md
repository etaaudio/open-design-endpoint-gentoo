# Fast local builds on an x86 PC

How ODE builds its arm64 images on an ordinary Windows PC, how fast each part is, and the
plan for making it faster. The Pi 4 comes first; the Pi 3 and Pi 5 use the same machinery
with different CPU flags (see [Other boards](#other-boards)).

The build runs in WSL 2 (Ubuntu) on the PC. The Pi system is built in an arm64 chroot
that runs under qemu, so every arm64 program in it is emulated: roughly 5–10 times slower
than native. The goal is to run as little as possible under emulation, without changing
what ends up in the image.

## Running a build

In WSL, as root, with this repository checked out inside WSL's own disk (not under
`/mnt/c`, which is many times slower):

    scripts/wsl/build.sh            # the whole image; or preflight, packages, kernel, image
    scripts/wsl/status.sh           # where it is: steps, packages, errors, native compilers, CPU
    scripts/wsl/times.sh            # how long each package took, slowest first

`build.sh` takes `BOARD` (default `rpi4`), `JOBS` (default: CPUs minus 4) and `ADDONS`
(default `none`, ETA only) from the environment, and logs to `logs/`. With
`ODE_SYNC_FROM=<another checkout>` it first takes the newest commits of `integrate` (or
`ODE_SYNC_BRANCH`) from there, e.g. a checkout on the Windows side under `/mnt/c/...`.
`times.sh "<date>"` covers everything since that time, to compare runs.

From Windows, through WSL:

    wsl -d Ubuntu -u root -- bash -c 'cd ~/ode && scripts/wsl/build.sh'

## Rule: same output, faster

Every speed-up has to produce the same packages as the emulated build would. Each one
checks this before it is used and falls back to the slower path if anything differs:

    native toolchain in the build root  →  distcc  →  emulation
    (build.d/native.sh)                    (build.d/distcc.sh)

Both use crossdev's aarch64 GCC and binutils, built from the same Gentoo tree snapshot at
the same versions (GCC 16.2.1_p20260926, binutils 2.47), with the same Gentoo patches.

## What is native now

| Work | Before | Now | How |
|---|---|---|---|
| Compiling C and C++ (`cc1`, `cc1plus`) | emulated | native | toolchain in the build root |
| Preprocessing | emulated | native | same |
| Assembling, linking (`as`, `ld`, `collect2`) | emulated | native | same |
| `ar`, `ranlib`, `strip`, `objcopy`, ... | emulated | native | same |
| `make` | emulated | native | same (GNU make 4.4.1-r102, version checked) |
| Configure scripts, `/bin/sh`, `sed`, `grep`, `awk` | emulated | emulated | next steps |
| Portage itself, Python build scripts | emulated | emulated | next steps |
| Rust (`rustc`, `cargo`) | emulated | emulated | next steps |

How the native toolchain gets in (`scripts/native-host.sh`): the x86 toolchain is copied
from the native system, its programs patched to load their own x86 libraries from
`/usr/lib/ode-native`, and it is mounted there before stage 1. The compiler's sysroot is a
link to `/`, so it reads the build root's own headers and libraries, exactly as the
emulated compiler does. Portage reaches it through FEATURES=distcc's masquerade folder,
the one folder it puts first on PATH. An x86 copy of the sandbox library comes along, so
native programs are sandboxed like the rest.

Checked before use (`packages.d/native.pre.sh`): the same predefined macros for C and C++,
the same machine code for a test file with fortify on, a linked program runs, and `make`
reports the same version. Checked by hand on the Pi 4 build root: PIE and SSP as before,
C and C++ link and run, a native program writing outside the sandbox is denied.

## Measurements so far (Pi 4, an 8-core desktop CPU with 16 threads, 12 GB for WSL)

| | Time |
|---|---|
| One 3000-function C file, emulated GCC | 6 min 5 s |
| The same through distcc | 43 s |
| The same, native in the build root (machine busy with a build) | 69–73 s |
| Setup before the first package (tree sync, Rust crate list) | about 7 min, unchanged |
| glibc, emulated then distcc (cancelled) | over 44 min, unfinished |
| glibc, native toolchain | *to fill in* |
| Stage 1, full | *to fill in* |

Fill these in from `emerge.log` (start and finish of each package) once a full run is done.

## Next steps, by gain and risk

1. **Measure a full Pi 4 stage 1** with the native toolchain and `make`: per-package
   times from `emerge.log`, and where the emulated time goes (`top` by program). Everything
   below is ranked on guesses until this exists.
2. **Native shell and text tools** (`bash` as `/bin/sh`, `sed`, `grep`, `gawk`, `coreutils`):
   likely the largest remaining cost, since every configure script and Makefile recipe runs
   them thousands of times. Harder than the compiler: packages call `/bin/sh` by full path,
   so it has to replace the build root's shell for stage 1 and be put back after, and each
   tool's version must match the build root's exactly. Plan: same packaging as the
   toolchain, a version check per tool, bind-mounted over the build root's copies only
   while stage 1 runs, never in the image.
3. **Native Rust**: `rustc` targets aarch64 natively, so the x86 `rust-bin` with the aarch64
   standard library can replace the emulated one. This matters for the add-on players
   (librespot and others), which are hours under emulation. Check: same Rust version as
   the build root's `rust-bin`, and the same output for a test crate.
4. **Python under emulation** (Portage, meson, build scripts): a native Python can't safely
   replace the build root's, since packages install modules into it. Leave emulated; look
   only if measurements show it dominating.
5. **Fewer rebuilds**: binary packages in `$WORK/binpkgs` are reused across builds, so a
   rebuild only compiles what changed. Keep `$WORK` between runs; never delete it to
   "start clean" unless the tree or flags changed.

## The PC and WSL

- Keep everything on the NVMe drive (WSL's disk is on C:). Not the hard disk (D:).
- `.wslconfig`: 16 processors, 12 GB memory, 24 GB swap. The build uses `JOBS=12`, which
  leaves room for emulation overhead; revisit once compiling is fully native.
- The Microsoft Store updates WSL in the background, which shuts its VM down and kills a
  running build (seen: 3.0.1 → 3.0.5 mid-build). Turn off automatic app updates while a
  build runs.
- Leave the build's terminal tab open: closing it ends the build.
- Optional: exclude WSL's disk file from Windows Defender real-time scanning, which scans
  every write the build makes. A security setting: the PC owner's call.

## Other boards

All three boards are arm64 and share one toolchain: GCC tunes for a board with `-mcpu`,
not with a different compiler.

| Board | `MCPU` | Kernel config | Notes |
|---|---|---|---|
| Pi 3 | cortex-a53 | bcm2711_defconfig | adds the Cortex-A53 erratum workarounds (compiler, linker, Rust flags) |
| Pi 4 | cortex-a72 | bcm2711_defconfig | |
| Pi 5 | cortex-a76 | bcm2712_defconfig | |

What carries over unchanged: the native system and its toolchain, distcc, the native
toolchain packaging, the checks (they compile with the board's own `-mcpu`).

What to change before building a second board on the same PC:

- **One `WORK` folder per board** (`work-rpi3`, `work-rpi4`, `work-rpi5`): each has its own
  build root and binary packages, which are compiled for that board's CPU.
- **Share the native system between them**: today it lives in `$WORK/cross`, so each board
  would build its own (about 50 minutes, once). Move it to one folder all boards use
  (a `CROSS` setting for `build.d/distcc.sh`), and share `distfiles/` the same way.
- **Check the Pi 3 flags on the native toolchain**: its erratum workarounds are compiler
  and linker options, so the macro and machine-code checks cover them, but run them with
  the Pi 3's full `COMMON_FLAGS` and `LDFLAGS`, not just `-mcpu`.

## Where things are

| Piece | File |
|---|---|
| Native system, its toolchain, distccd | `scripts/distcc-host.sh`, `scripts/build.d/distcc.sh` |
| distcc in the build root | `scripts/packages.d/distcc.pre.sh` |
| Native toolchain packaging and mount | `scripts/native-host.sh`, `scripts/build.d/native.sh` |
| Its checks, and routing through Portage | `scripts/packages.d/native.pre.sh` |
| Removed before the image | `scripts/kernel.d/zz-distcc.sh`, `SQFS_EXCLUDE` in `build.d/native.sh` |
| Settings | `DISTCC=auto\|1\|0`, `NATIVE_CC=auto\|1\|0`, `ADDONS=none\|all\|<ids>` |
