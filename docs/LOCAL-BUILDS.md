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

### Reusing an earlier build's packages

A new build in its own folder can take the saved packages of an earlier one that hold no
compiled code (scripts, data, fonts, docs, virtual and account packages: the same whatever
compiler built them); everything with machine code in it is compiled again:

    scripts/wsl/reuse-noarch.sh /root/ode/work/binpkgs/cortex-a72 work/binpkgs/cortex-a72

It opens every package and checks each file for ELF or static-library headers, copies
only the clean ones, and writes `reuse-noarch.list` (reused, compiled code, unreadable).
Copying is not enough on its own: Portage trusts its index (`Packages`,
FEATURES=pkgdir-index-trusted) and never looks for files it doesn't list, so build 3
compiled again every package that had been copied in. build-packages.sh now runs
`emaint binhost --fix` first whenever `reuse-noarch.list` is newer than the index (about a
minute, emulated; tested: 290 of 292 files indexed, and the copies then install as binaries).
Build 1's and 2's folders carry a `NOT-FOR-RELEASE` note: their compiled packages came
from the native compiler before its USE flags were fixed.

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

| Work | Build 1 | Build 2 | How |
|---|---|---|---|
| Compiling C and C++ (`cc1`, `cc1plus`) | native | native | toolchain in the build root |
| Preprocessing | native | native | same |
| Assembling, linking (`as`, `ld`, `collect2`) | native | native | same |
| `ar`, `ranlib`, `strip`, `objcopy`, ... | native | native | same |
| `make` | native | native | same (version checked) |
| The kernel compile | emulated (PATH bug) | native | `build-kernel.sh` keeps the folder on PATH |
| Configure scripts, Makefile recipes, libtool | emulated | native | `CONFIG_SHELL` = native bash |
| `sed`, `grep`, `awk`, coreutils, `find`, `diff`, `tar`, `gzip`, `xz`, `bzip2`, `zstd`, `m4` | emulated | native | shell and text tools, each version checked |
| Ebuild phases (`ebuild.sh`), `#!/bin/sh` scripts run by path | emulated | emulated | Portage calls `/bin/bash` by path |
| Portage itself, Python build scripts | emulated | emulated | see next steps |
| Rust (`rustc`, `cargo`) | emulated | emulated | see next steps |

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

### The shell and text tools (off by default: `NATIVE_TOOLS=1` to use them)

**Status:** on the m4 package they cut the build from 49 min 48 s to 4 min 49 s, and the
result is byte-for-byte the same as with the native compiler alone (configure results,
all 38 installed files). They stay off by default until a full build has used them.

`native-host.sh` copies the programs of the packages in `TOOLPKGS` from the native system,
at the very version installed in the build root (building that version in the native
system first if it has another), and writes `tools.list`: each program with its package,
version and USE flags. It also copies the build root's own names for them (`sed` → `gsed`,
`awk` → `gawk`, `unxz` → `xz`, ...). `native.pre.sh` then keeps a program only if the build
root has that same package version with the same USE flags; anything else stays emulated,
and the log says which. With bash among them, `CONFIG_SHELL` points at it: configure
scripts re-run themselves with it and write it into the Makefiles, so their recipes and
libtool run native too.

Left out on purpose: `install` (Portage's own wrapper keeps file attributes and has to come
first), `/bin/sh` itself (called by path: Portage's own phases stay emulated), wrapper
scripts such as `egrep` and `zcat`, and anything with data files of its own (`file`).

**Maintaining it**

- Add a tool: put its package in `TOOLPKGS` in `scripts/native-host.sh` and bump the
  `layout` number in the same file, so the next build repackages. Only packages whose
  programs give the same output on any CPU belong there (text and archive tools, not
  compilers or anything that probes the machine).
- A tool that stops matching (a new version in the tree, other USE flags) drops back to
  emulation by itself; the build log's "native shell and text tools" line names it.
- Only while compiling: the install phases (pkg_preinst, pkg_postinst, prerm, postrm,
  config) run against the installed system, so a hook in the build root's Portage
  `bashrc` takes the native tools off PATH there. Found in build 3: glibc's preinst runs
  `date`, `ls`... with its new loader to check them, and stopped the build when it found
  the PC's `date`. `kernel.d/zz-distcc.sh` removes the hook with the tools.
- Never `uname` or `arch`: they answer for the PC (`x86_64`). Found in build 4: the kernel
  looked for the Pi's config under `arch/x86` and stopped, and perl had recorded the PC's
  processor model in its `Config`. `native-host.sh` leaves them out, `native.pre.sh` stops at
  once if `uname -m` is wrong, and after stage 1 `build.d/native.sh` stops the build if any
  file names the PC's processor or hostname.
- Turn the tools on for a build: `NATIVE_TOOLS=1`; off (the default for now): `NATIVE_TOOLS=0`. Everything native: `NATIVE_CC=0`
  (distcc only) or `DISTCC=0 NATIVE_CC=0` (fully emulated, the reference).

### The compiler's own options must match (found in build 1)

The m4 test also showed that the native compiler did **not** make the same code as the
build root's emulated GCC: same version, but crossdev had built it without two of the
USE flags the build root's GCC has, `default-znow` (links with `-z now`, full RELRO) and
`default-stack-clash-protection` (stack probes in big functions). Nothing changes in how
programs behave, but everything builds 1 and 2 compiled natively is less hardened than
Gentoo's default, so their packages must not be released. The first check missed it: it
compared predefined macros and one small function, which these options don't touch.

Fixed in `distcc-host.sh`: the cross GCC and binutils get every USE flag of the build
root's own GCC and binutils, on or off (`/etc/portage/package.use/zz-ode-cross` in the
native system), and those flags are part of its stamp, so a change rebuilds them. And
`native.pre.sh` now compiles **and links** a test program with a big stack frame both
ways and compares the linked machine code and the hardening flags (`BIND_NOW`, PIE,
RELRO); any difference falls back to distcc or emulation.

Build 3's check then caught a second difference, at the link: GCC's own target files
(`crtbeginS.o`, `libgcc`, `libatomic`, libstdc++) came from crossdev, built with generic
flags, where the Pi's were built with its CFLAGS (`-mcpu`, `-O2`); a linked program's
`.text` came out 16 bytes longer. `native-host.sh` now links that folder
(`lib/gcc/aarch64-unknown-linux-gnu/16`) to the build root's own, as the sysroot already
was; only the x86 plugin folder stays. With both fixes, m4 built natively is **byte for
byte the same** as built emulated (all installed files; the `m4` program's sha256 equal),
in 364 s against 2,988 s: 8.2 times faster. One `config.h` line can still differ between
any two runs: gnulib's `PTHREAD_RWLOCK_BAD_WAITQUEUE` is a timing test of thread
scheduling, so CPU load decides it, not the compiler.

## Measurements (Pi 4, an 8-core desktop CPU with 16 threads, 12 GB for WSL)

| | Time |
|---|---|
| One 3000-function C file, emulated GCC | 6 min 5 s |
| The same through distcc | 43 s |
| The same, native in the build root (machine busy with a build) | 69–73 s |
| Setup before the first package (tree sync, Rust crate list) | about 7 min |
| glibc, emulated then distcc (cancelled) | over 44 min, unfinished |
| glibc, native toolchain (build 1) | 22 min, start to installed |
| Build 1: "Updating @world", 17 packages | about 2 h (one package at a time) |
| Build 1: whole system for the Cortex-A72, 284 packages | 11 h (18:35 → 05:32) |
| Build 1: firmware and audio endpoints, 87 packages | about 1 h 30 min |
| Build 1: kernel | emulated by mistake; fixed for build 2 |
| Build 2 | *to fill in* |

What build 1 showed: compiling stopped being the cost. Most of the 11 hours one package
was building and the CPUs were about 90% idle, in emulated configure scripts, `sed`,
`sort`, shell loops, and installing (ncurses spent half an hour generating its terminal
database; gettext's configure took 11 minutes). That is what build 2's shell and text
tools go after.

Per-package times: `scripts/wsl/times.sh "<start of the run>"`. With `emerge --jobs` a
package's time includes its wait to be installed, so compare runs by the clock of each
step (the `-->` lines in the log) as well.

## Next steps, by gain and risk

1. **Measure build 2** against build 1, step by step.
2. **Native Rust**: `rustc` targets aarch64 natively, so the x86 `rust-bin` with the aarch64
   standard library can replace the emulated one. This matters for the add-on players
   (librespot and others), which are hours under emulation. Check: same Rust version as
   the build root's `rust-bin`, and the same output for a test crate.
3. **Portage's own phases**: `ebuild.sh` runs under `/bin/bash` by path. Making that native
   means replacing the build root's `/bin/bash` during stage 1, which a package rebuilding
   bash would collide with. Only if build 2 shows it still dominating.
4. **Python under emulation** (Portage, meson, build scripts): a native Python can't safely
   replace the build root's, since packages install modules into it. Leave emulated.
5. **Fewer rebuilds**: binary packages in `$WORK/binpkgs` are reused across builds, so a
   rebuild only compiles what changed. Keep `$WORK` between runs; never delete it to
   "start clean" unless the tree or flags changed.

## The PC and WSL

- Keep everything on the NVMe drive (WSL's disk is on C:). Not the hard disk (D:).
- `.wslconfig`: 16 processors, 12 GB memory, 24 GB swap. The build uses `JOBS=12` by
  default, which leaves room for emulation and for using the PC; with nothing else
  running, `JOBS=16` uses every thread (build 3).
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
