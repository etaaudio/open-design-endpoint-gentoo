# ODE in detail

The technical guide: how ODE is built, how it runs, and every setting. New to Linux? Start with the [README](../README.md) instead.

ODE (Open Design Endpoint) is a network audio endpoint OS for the Raspberry Pi 3, 4 and 5, built on Gentoo. This project builds its SD card image from scratch: a Gentoo arm64 stage3 (OpenRC profile), a real-time (PREEMPT_RT) kernel built from the Raspberry Pi source, the Pi firmware, and these network audio endpoints:

**The image ships with ETA only**, with htop as the system monitor. Every other endpoint below is an add-on: the control panel lists it under *Not installed* with an *Install* button in the side menu, which downloads its signed module for this version and board (docs/ADDONS.md). Their sets are `config/portage/sets/ode-addon-<id>`.

| Tile | Package | OpenRC service | Source |
|---|---|---|---|
| Roon | `media-sound/roonbridge` | `roonbridge` | Roon Labs binary |
| Lyrion | `media-sound/squeezelite` | `squeezelite` | this overlay |
| Music Assistant | Sendspin (`pip`, `/opt/sendspin`) | `sendspin` | PyPI `sendspin` |
| AirPlay 2 | `media-sound/shairport-sync` + `nqptp` | `shairport-sync`, `nqptp` | this overlay |
| HQPlayer NAA | `media-sound/networkaudiod` | `networkaudiod` | Signalyst binary |
| Tune (OAAT) | `media-sound/tune-bridge` | `tune-bridge` | this overlay, built from [Tune-Audio/oaat](https://github.com/Tune-Audio/oaat) |
| UPnP/DLNA & OpenHome | `media-sound/upmpdcli` + `mpd` | `upmpdcli`, `mpd` | `::gentoo` |
| ETA | `media-sound/eta-receiver` | `eta-rx` | our overlay; source: [eta-receiver](https://github.com/etaaudio/eta-receiver), linked in this repository |

On a fresh image ETA is on and ready, and the other installed endpoints are off; turn on the ones you use in the control panel. Only the base services start at boot: networking (dhcpcd), SSH, Avahi, chrony, syslog and the control panel. To have some endpoints on from the first boot, set `ENABLED_ENDPOINTS` (OpenRC service names, for example `eta-rx roonbridge`; the default is `eta-rx`) as a build variable. Each endpoint announces itself under the hostname (`ode` by default).

## Building it on GitHub

1. Push this folder to a GitHub repository.
2. Optional: add the repository **variables** `SSH_AUTHORIZED_KEY` (your public key) and `ENABLED_ENDPOINTS`, and the **secrets** `ADMIN_PASSWORD` and `WEB_PASSWORD`.
3. Add the **secret** `UPDATE_SIGNING_KEY`: the Ed25519 private key (PEM) whose public half is `rootfs/usr/share/rpi-audio/update-key.pem`. Releases sign their update files with it, and a release build stops without it.
4. Push a `v*` tag (or run **Build ODE images (Pi 3, Pi 4, Pi 5)** under Actions): it builds the three images and attaches them, with the update files, to a release.

The build has two stages, so a release compiles nothing:

- **Stage 1, packages** (`scripts/build-packages.sh`, workflow **Build ODE packages**): a Gentoo stage3 in a chroot, every package compiled for the board's own CPU (`-mcpu=cortex-a53` on the Pi 3, `cortex-a72` on the Pi 4, `cortex-a76` on the Pi 5; no generic binary packages) plus the real-time kernel. The result is saved as a snapshot, and the compiled packages are kept, both in a pre-release named `packages-<board>` (release files don't expire). It runs only when its inputs change: Portage config, the overlay, the build script or the board's settings (`scripts/packages-key.sh` hashes them). Then only what changed is compiled. A first build from nothing takes longer than one 6-hour GitHub job, so it stops cleanly, stores its packages and continues in a second and third pass.
- **Stage 2, image** (`scripts/configure.sh`): unpacks the snapshot, installs the control panel from this checkout, sets up users and services, and writes the image and the update files. Minutes. A release whose packages are out of date waits for stage 1 first.

Run **Build ODE packages** by hand with *force* to pick up Gentoo's newest package versions when nothing here changed. Everything runs on GitHub's native arm64 runner (`ubuntu-24.04-arm`), so nothing is emulated; Ubuntu is only the build host. GitHub's free arm64 runners are for **public** repositories; a private repository needs a paid larger runner.

You can also build on any arm64 Linux machine: `git clone --recursive` this repository, then `sudo ./build.sh` (both stages; `STAGE=packages` or `STAGE=image` for one). The environment variables are listed at the top of the script.

## First boot

1. Flash the image for your board, `ode-rpi3-*.img.xz` (Pi 3), `ode-rpi4-*.img.xz` (Pi 4) or `ode-rpi5-*.img.xz` (Pi 5), with Raspberry Pi Imager or `xz -dc … | dd`. Each is compiled for its own CPU and has its own real-time kernel; they don't swap between boards.
2. Boot it on wired Ethernet. The settings partition grows to fill the card on first boot.
3. Log in with `ssh ode@ode.local`. The password is `audio` unless you set one, and you must change it at first login. Root is locked; use `sudo`.
4. ETA needs no setup: connect the Pi's Ethernet port toward the sender and plug in the DAC. Each time ETA starts, `eta-autoconfig` finds the port (eth0) and the DAC (a USB DAC, then a DAC HAT, else the Pi's own output) with ETA's own `eta-setup` detection and writes `/etc/eta-rx.conf`, so a DAC plugged in later is picked up when ETA restarts. To keep a hand-edited `/etc/eta-rx.conf`, delete its first line (the "automatic config" marker). `eta-setup check` over SSH says what is wrong if it doesn't play.

## Runs from RAM

At boot the whole system is copied into RAM and the SD card is no longer read. That is quieter for the audio path and much kinder to the card.

| Partition | Contents |
|---|---|
| `BOOT` (FAT32, 256 MB) | firmware and `config.txt`; the kernel, `initramfs8`, device trees, overlays and `cmdline.txt` in a slot, `a/` or `b/` (`os_prefix=` in `config.txt` picks it) |
| `ODE_SYSTEM` (ext4) | `<slot>/root.sqfs`: the whole system, compressed (xz) and read-only, plus its checksum |
| `ODE_DATA` (ext4) | `persist.tar` (and `persist.tar.old`): your settings; grows to fill the card on first boot |

1. The initramfs copies the slot's `root.sqfs` (`ode.slot=` on the kernel command line) into RAM, checks it against `root.sqfs.sha256`, and unmounts the card. If the Pi doesn't have enough free RAM for the image plus at least 256 MB (or a third of RAM), it runs the image from the card instead and says so on the console.
2. It unpacks your saved settings into a RAM layer on top of the image (overlayfs), then starts the system from that.
3. Everything written while running stays in RAM. `rpi-persist` writes your settings back to `ODE_DATA`: right after a change in the control panel (switches, settings, password), every 10 minutes if anything else changed, and at shutdown. It writes only when something really changed, as one file plus the previous copy.

What is kept: `/etc`, `/var/lib`, `/home`, `/root` and Roon's `/var/roon`, minus things that are not settings (DHCP leases, clock drift, logs, caches). What is not kept: logs (capped at 4 MB in RAM), and anything installed with `emerge`: the system is an appliance, so new packages go into the next image.

- `rpi-persist status` shows the boot mode and when settings were last saved; `sudo rpi-persist save` saves now.
- After changing your SSH password, run `sudo rpi-persist save` (or wait 10 minutes) before pulling the power.
- `/boot` is not mounted. To edit `config.txt`: `sudo mount /boot`, edit, `sudo umount /boot`. The running slot's files are in `/boot/a/` or `/boot/b/` (`cat /mnt/rpi-ram/slot`).
- Kernel command line: `ode.mode=disk` runs the image from the card; `ode.shell` stops in a shell just before the system starts.
- The image size (and so the RAM it takes) is printed at the end of the build. The Gentoo package tree is left out by default; `KEEP_PORTAGE_TREE=1` keeps it, in RAM.

## Control panel

Open `http://ode.local/` (or the Pi's IP address) from any device on your network. A sidebar on the left lists every endpoint with its status and its own on/off switch, plus System at the bottom. Selecting one opens all of its options in one panel on the right, with its status, Restart, and a Save / Undo bar. A gold dot next to a name means unsaved changes. On means the OpenRC service is in the default runlevel and running now; off stops it and takes it out of the runlevel. If an endpoint fails to start, the switch goes back to off and the page shows the error.

Nothing loads before you log in: the panel serves only its login page (the terminal's files and every setting need a login). After that, each tab reads its settings only when you open it, or when its endpoint is on; the 5-second refresh re-reads only the tab that's open, and the monitor, network status and terminal run only while their tab is open. Endpoints you switched on still start at boot, so they play without anyone logged in.

The **Performance** tab has a live monitor (CPU per core with clock speed, temperature, throttling, memory, how much of the RAM system has changed, load, uptime, and the busiest processes with the endpoint each belongs to; it updates every 2 seconds, only while the tab is open) and these settings:

- **Mode** (top of ETA's page): *Standard*, *Smooth* or *Pure*. Going back to Standard, or to the other one, puts your earlier settings back.
  - **Smooth**: the fewest interrupts, with the other players still there. Cores 2 and 3 are reserved (the network on 2, ETA on 3), the processor runs at full speed, the buffer is at least 300 ms (play and pause answer 0.3 s later), and the Pi 4's network chip hands over 4 packets at a time (in Pure too, from 40 ms of buffer). The Pi 3's and 5's can't. On any Pi, choose *Smooth* in `eta-tui` on the computer too (key `d`): it sends every 4 ms, which only the computer can set. In Pure on a Pi 4 at 44.1 kHz, that took all interrupts from about 3,600 to 1,610 a second. Not for several rooms playing in sync, whose timing is read from when packets arrive.
  - **Pure**: the Pi plays ETA and nothing else. ETA keeps the DAC and drives a USB DAC directly, without Linux's sound system (experimental; it needs ETA's busy mode and a DAC with USB Audio 2 and feedback, otherwise ETA plays as before), and every other program runs on core 1. Outside Pure, *Way to a USB DAC* chooses the direct output too, but it is untested next to other players: while one is on, ETA goes through ALSA, and its page says so. The other players stay off meanwhile.
  - **Network packets**, in Pure (experimental, only on the Pi 4's own network port, and only in ETA's busy mode): once Hi-Fi (below) has closed the web page, ETA's core fetches the packets from the network card itself, so the card interrupts far less. Not before, as the page's own traffic would pass through ETA's core too, and not with *Keep everything on until the next restart*. After the next restart ETA's page says whether it worked. *Network packets* on ETA's page turns it on or off; Smooth leaves it off, as it hasn't been measured with other players on.
  - **Hi-Fi**, in both: 5 minutes after the start, or after choosing the mode, everything the music doesn't need stops: the control panel, updates, SSH, clock sync and the log. ETA keeps playing and can still be controlled from the sender; in Smooth the players that are on keep running. Restarting the Pi (unplugging it is fine) brings it all back for 5 minutes. It waits for updates and add-ons being installed. *Keep everything on until the next restart* and the switch are on ETA's page.
- **USB DAC interrupts** (Performance): ODE's kernel gives a USB DAC with feedback 4 ms of sound per interrupt instead of a fraction of one. *One by one* is standard Linux, for a DAC that clicks or drops out. Automatic is bundled, except on a Pi 3.
- **CPU governor** (automatic, performance, on demand, scheduler-guided, power save; automatic is full speed while ETA has a reserved core, because on demand interrupts that core to see how busy it is) and the **core for network and USB interrupts**: applied at once and at every boot by `rpi-tune`. On a Pi 4 the USB interrupts can't move (they sit behind the PCIe bridge); Ethernet's can.
- **Cores in use** (core parking, `maxcpus=`) and **reserved cores** (`isolcpus= nohz_full= rcu_nocbs=`, for ETA's busy mode): written to the running slot's `cmdline.txt` (`/boot/a/` or `/boot/b/`; only those keys; the old file is kept as `cmdline.txt.bak`), so they need a restart of the Pi. The tab says so and has a Restart button.
- **Combinations that can't work are refused**, from this tab and from ETA's (`web/coreplan.py`): ETA's Busy timing mode without its core reserved, and anything else (interrupts, a pinned endpoint) on the core ETA polls on. The message says what to change. Before ETA starts, `eta-config` also raises the kernel's own threads on that core above it, or uses sleep mode if it can't: starved, they freeze every command that waits for the kernel's RCU.
- **Affinity**: the cores each endpoint runs on, set on every thread of the service (its OpenRC cgroup) and kept across restarts and respawns. ETA isn't in this list: it places itself.
- **Monitors**: htop (C, with a CGROUP column, which on OpenRC is the service, e.g. `openrc.shairport-sync`) in the first release. btop left after v0.3.0-beta.1; bottom, nethogs, bandwhich and below are packaged and return by uncommenting them in the package set (bandwhich and below sit behind `OPTIONAL_MONITORS=1`, as they have no arm64 keyword in Gentoo); the panel only offers what's installed. The two network monitors carry capabilities (`cap_net_raw,cap_net_admin,cap_sys_ptrace,cap_dac_read_search`) instead of running as root, and only the `rpi-netmon` group may run them.
- **Terminals**: at the top of the tab, a button per monitor opens it right in the browser (xterm.js, served by the Pi itself), on a pseudo-terminal over a WebSocket. Each program gets a tab of its own, like a console: open several, switch between them, and **closing a tab ends that program** on the Pi, as does closing the browser tab or losing the connection (hang-up, then kill). ETA's page has one too, **eta-tui**, ETA's own live view of the receiver; the panel's user is in group `eta` for it. They run as the panel's own unprivileged user, and only those programs, never a shell. Up to 6 at once.
- **Nothing on the Pi's own screen**: the monitors run only in the browser terminals, never on the HDMI output.
- **Warnings**: the tab warns when endpoints that are on are pinned to the same core, pinned to a single core, or left with few cores next to reserved ones, and when ETA's busy mode takes a core from the others. ETA's timing mode shows the same warning when you pick busy.

ETA's tab has its **timing mode** (auto, busy, sleep) and the polling and interrupt cores. Busy mode needs its polling core reserved and a PREEMPT_RT kernel, which ODE has.

The **System** tab shows the network as it is now (each port's address, link speed or Wi-Fi signal, MAC, the router and DNS) and lets you change:

- **Hostname**: the `.local` name the panel and every endpoint use. The page follows it to the new name.
- **Ethernet**: automatic (DHCP, the default) or a fixed address with subnet mask, router and DNS servers. Written as a marked block in `/etc/dhcpcd.conf`. Pick an address that is free on your network: if you get it wrong, the panel is only reachable over Wi-Fi (if on) until you fix it.
- **Wi-Fi**: off by default. Network name, password and country; `rpi-wifi` (wpa_supplicant) joins it and dhcpcd gives `wlan0` an address. The password is stored only as its WPA hash, in `/etc/wpa_supplicant/wpa_supplicant.conf` (root only), and never sent back to the page.
- The control panel password.

- **Login:** the password is `WEB_PASSWORD` from the build, or `ADMIN_PASSWORD` if that isn't set, so `audio` by default. A banner asks you to change it, which you can do at the bottom of the page or over SSH with `sudo rpi-audio-web-passwd`. Five wrong tries lock that address out for a minute.
- **HTTPS without warnings:** on its first start each Pi makes its own certificate authority (`/etc/rpi-audio-web/tls/`, kept with your settings; the key never leaves the Pi) and signs the panel's certificate for `<hostname>.local` and its home-network addresses, issued again when they change. Download the CA from System → Secure connection (or the login page), trust it once per device (steps for iPhone, Mac, Windows, Android and Linux are on that page, with its SHA-256 fingerprint to compare), and `https://ode.local/` opens with no warnings. The CA carries name constraints: it can only vouch for `.local` names and private addresses, never for another website. Plain `http://` keeps working and moves to HTTPS by itself on a device that trusts the Pi.
- **Local network only:** it answers only clients on private, link-local or loopback addresses, and only requests whose host name is an IP address, a `.local` name or the Pi's own name.
- **Privileges:** the server is `www-apps/rpi-audio-web`. It starts as root only to bind port 80, then drops to the unprivileged user `rpi-audio-web`. It reads service state from OpenRC without privileges. To switch an endpoint or save its settings it calls `sudo /usr/lib/rpi-audio-web/svcctl enable|disable|set <endpoint>`, a root-owned helper that only runs `rc-update`/`rc-service` on the services listed for that endpoint in `/usr/share/rpi-audio-web/endpoints.json`.
- **Settings:** each card has a Settings section with the options that matter for that player. The output DAC is picked from the sound cards that are connected, as `hw:CARD=…` (bit-perfect, no mixing).

  | Endpoint | Settings |
  |---|---|
  | Lyrion | player name, output, highest sample rate, DSD (off, DoP, native U32 BE/LE), release the DAC after N idle seconds |
  | Music Assistant | player name, output, hardware or software volume, extra output delay |
  | AirPlay | speaker name, output |
  | Tune | bridge name, output, native DSD |
  | UPnP | renderer name, OpenHome on/off, UPnP-AV on/off |
  | ETA | receiver name, DAC (automatic by default), network port (automatic, Ethernet or Wi-Fi), buffer, remote control from senders, pairing new senders by themselves |
  | Roon, HQPlayer | set in Roon and in HQPlayer; the tab says where |

  Saving writes `/etc/rpi-audio/<service>.conf`, which the service's init script reads. A running player restarts to apply it. Every value is checked against the schema in `endpoints.json` by the server and again by the root helper, and none can contain quotes, `$`, backticks or backslashes. You can edit those files over SSH too.
- **Discovery:** Avahi announces it as `_http._tcp`, so it also shows up in Bonjour browsers.

The panel's header shows the name, ODE · Open Design Endpoint, in plain type until ODE has a new logo; the browser tab icon (`web/ode-icon.svg`) and the console and SSH banners show it in plain type too; ETA remains the name of the receiver and protocol it ships. `/etc/os-release` names the system ODE (`ID=ode`, `ID_LIKE=gentoo`). The console login screen (`/etc/issue`, with the Pi's IP address) and the SSH welcome (`/etc/motd`) show the ODE wordmark too; `/usr/share/rpi-audio/make-banners.sh` rewrites them if you change the hostname.

## Appearance

*System → Appearance* picks how the control panel looks: **Wireframe** (the default; ETA's site: black, cream and bronze line work), **ODE violet** (the same wireframe in indigo and lavender), **Walnut** (warm minimal browns) or **Studio** (brass on a dotted grid). The choice is saved on the Pi (`/var/lib/rpi-audio-web/theme`), so every device that opens the panel sees it. The themes are in `web/app.css`.

## Updates

*System → Updates* in the control panel. With **Check for updates once a day** on (the default), the panel fetches the newest release's manifest for this board, `ode-<board>-update.json`, and its signature. It shows a newer version when there is one. Nothing is downloaded or installed until you click **Install and restart**. With it off, the Pi doesn't contact the update server.

- **Signed.** The manifest is signed with the project's Ed25519 key. The Pi checks the signature against the public key built into it (`/usr/share/rpi-audio/update-key.pem`) before it trusts anything in the manifest, and refuses an unsigned or altered one.
- **Checksummed.** The manifest lists each file (`root.sqfs`, the system; `boot.tar`, the kernel, firmware and boot files) with its size and SHA-256. Each download is checked against them, and a mismatch stops the update with nothing changed.
- **A/B slots.** The update is written to the slot that isn't running, `a/` or `b/`, on both `BOOT` and `ODE_SYSTEM`. The running system is never touched, so a failed download or a power cut leaves the Pi as it was. Your settings and the core settings on the kernel command line carry over.
- **Pi 4 and 5: tried once first.** The Pi restarts into the new slot with the firmware's *tryboot* (`tryboot.txt`, one boot only). `ode-update-commit` makes it the default only once the control panel is up. If it doesn't come up, it restarts back. If the new system hangs, power-cycle the Pi: it starts the old one, and the panel says the update didn't start.
- **Pi 3:** its firmware has no tryboot, so the update switches `config.txt` to the new slot and restarts. If the new version doesn't start, put the card in a computer and change `os_prefix=` at the end of `config.txt` on the `BOOT` partition back to the other slot (`a/` ↔ `b/`).
- New accounts that a new version brings are merged into your saved `/etc/passwd`, `group`, `shadow` and `gshadow` at boot. If an account has a different number in the new version, your saved files move with it.
- Updates come from `https://github.com/etaaudio/open-design-endpoint-gentoo/releases/latest/download/` (`RELEASES_URL` at build time). The repository must be public for Pis to download from it.

**Try beta versions** (off by default) offers new versions before their public release. Betas are signed and checked the same way. How releases and betas are made: [RELEASES.md](RELEASES.md).

**Beside βETA OS (Pi 4).** βETA OS can put ODE on its own card, from a file dropped on ETA Player. It starts ODE once. When ODE is up and has a network, it stays: the Pi starts ODE from then on. If it doesn't get that far, switch the Pi off and on, and βETA OS is back. *System → βETA OS → Go back to βETA OS* returns to it any time; ODE stays on the card. If ODE has stayed and doesn't start any more, delete `autoboot.txt` from the card's `BETA-OS` drive on a computer. ([web/features/betaos.py](../web/features/betaos.py))

**From ETA Player, without internet on the Pi (Pi 4 and 5).** Download `ode-<board>-<version>.update` from the [releases](https://github.com/etaaudio/open-design-endpoint-gentoo/releases) (`rpi4` or `rpi5`) and drop it on ETA Player's window. It asks first, then the music stops, the file goes to the Pi, and the Pi restarts. ODE checks it exactly like an update from the internet: signature, board, version and checksums. It is tried once in the same way too. The file holds the standard kernel. With another one chosen under *System → Kernel*, the Pi fetches that from the internet, and goes on with the standard kernel if it can't. Switching off *Remote control* in ETA's settings switches this off as well.

Over SSH: `sudo /usr/lib/rpi-audio-web/svcctl update-install` installs the newest version; progress is in `/run/ode-update/status.json`.

The page's source is in `web/`. `build.sh` copies it into the overlay package at build time.

## Kernel: real-time, built per board

The build compiles its own kernel from Gentoo's `sys-kernel/raspberrypi-sources` (the Raspberry Pi Foundation's tree, `bcm2711_defconfig` for the Pi 3 and 4 and `bcm2712_defconfig` for the Pi 5) with:

- `PREEMPT_RT`: fully preemptible, for steady audio latency (in mainline since 6.12, no outside patch). The build stops if the finished config isn't `PREEMPT_RT`.
- a 100 Hz tick on the Pi 4, 1000 Hz on the Pi 3 and 5, and `-mcpu` for the board's CPU. The slower tick interrupts the cores that aren't reserved less often. The Pi 4 can go back to 1000 Hz with *System → Kernel*, `hz1000`.

It's named `<version>-v8-a53-ode-rt` on the Pi 3, `<version>-v8-ode-rt` on the Pi 4 and `<version>-2712-ode-rt` on the Pi 5; `uname -a` shows `PREEMPT_RT`. Built once and cached by source version and config.

Everything else is compiled for the board's CPU too (no generic binary packages); see `config/portage/make.conf`.

## Time

The Pi 5 has a real time clock, and ODE uses it. The Pi 3 and 4 have none: at shutdown `rpi-persist` saves the time with your settings, and at boot the clock starts from there (or from the image's build date, whichever is later); chrony then sets it from the network. Without a network it runs from that saved time.

## One DAC, many endpoints

Every endpoint plays to ALSA `default`, which is card 0. Onboard audio and HDMI audio are disabled, so card 0 is your USB DAC or I2S HAT. For a HAT, uncomment its overlay in `/boot/config.txt`.

**Compute Module 4:** its own USB port is switched on, so a device built around one can find a DAC behind it. Not tried on a real one. An update keeps the card's `config.txt`, so a card written with 1.1.0 or older needs writing again, or these two lines above `[pi5]`: `[cm4]` and `otg_mode=1`.

Only one endpoint can hold the DAC at a time. By default, switching one on in the control panel switches off the others that use the same DAC (System → Players, *One player at a time*). With that off, they share: squeezelite (`-C 5`), shairport-sync, mpd and ETA let go of the DAC a few seconds after they stop (ETA's page can keep it instead), and Roon, NAA and OAAT open it per stream. Over SSH, to switch one off:

```
sudo rc-service squeezelite stop && sudo rc-update del squeezelite   # for example
```

Per-endpoint options are in `/etc/conf.d/{squeezelite,tune-bridge}`, `/etc/shairport-sync.conf`, `/etc/networkaudiod/networkaudiod.xml`, `/etc/upmpdcli.conf` and `/etc/mpd.conf`. Their messages, and the control panel's, go to `/var/log/syslog`; other notices to `/var/log/messages`.

**Spotify:** ODE has no Spotify Connect player. The open-source one, librespot, was an add-on up to v0.3.0-beta.1; Spotify is phasing such players out and refuses them for a growing number of Premium accounts ([librespot #1649](https://github.com/librespot-org/librespot/issues/1649)). Play from the Spotify app on an iPhone, iPad or Mac over AirPlay instead.

## Layout

```
build.sh                    host driver: stage 1 (packages, snapshot), stage 2 (image, update files)
scripts/build-packages.sh   stage 1, in the chroot: sync, compile everything for the CPU, kernel
scripts/configure.sh        stage 2, in the chroot: control panel, users, services, initramfs
scripts/packages-key.sh     what stage 1 depends on (same key: nothing to compile)
scripts/ci-store.sh         the build cache in GitHub releases (packages-<board>)
config/portage/             make.conf, USE, keywords, licenses, binhost, the @rpi4-audio set
overlay/                    ::rpi4-audio ebuilds for packages not in ::gentoo
rootfs/                     files copied into / (chrony config, initramfs, rpi-persist, update key and commit service, banners)
web/                        the control panel (server.py, svcctl, page, init script, sudoers)
boot/                       config.txt and cmdline.txt for the FAT partition (slots and initramfs8 are built)
.github/workflows/          build-packages (stage 1, when its inputs change), build-image (releases)
```

Notes:
- `eta-tui` and `tune-bridge` are templates. The build fills their `CRATES` with pycargoebuild. OAAT doesn't commit a `Cargo.lock`, so one is generated at build time.
- Roon publishes a single unversioned tarball, so its Manifest is regenerated on every build. Roon Bridge updates itself after install.
- Lean root, add-on package sets and per-board CPU tuning: [LEAN.md](LEAN.md).

## Add-on players

Each one installs from the side menu, signed and checksummed like ODE's updates, and stays on the card across restarts and updates. *Remove* takes it off again.

| | |
|---|---|
| ![AirPlay](screenshots/apps/airplay.png) | ![Roon](screenshots/apps/roon.png) |
| **AirPlay 2**: speaker name and output. | **Roon**: a Roon Bridge; everything else is set in the Roon app. |
| ![Lyrion](screenshots/apps/lyrion.png) | ![Music Assistant](screenshots/apps/music-assistant.png) |
| **Lyrion**: a Squeezebox player, with sample-rate limit, native DSD and DAC release. | **Music Assistant**: a Sendspin player, with volume control and a delay to line rooms up. |
| ![HQPlayer](screenshots/apps/hqplayer.png) | ![Tune](screenshots/apps/tune.png) |
| **HQPlayer**: a Network Audio Adapter; pick it as the backend in HQPlayer. | **Tune**: a bridge for the Tune music server, with native DSD. |
| ![UPnP](screenshots/apps/upnp.png) | |
| **UPnP/DLNA**: a renderer, with OpenHome for Linn Kazoo, BubbleUPnP and Lumin. | |

## The ETA system

ODE is one part of a set. **ODE uses ETA's receiver**, from [eta-receiver](https://github.com/etaaudio/eta-receiver), linked here at the exact version it's built from. The sender goes on your computer; it isn't part of ODE.

| Step | Project | What you download |
|---|---|---|
| Play and send | [ETA](https://github.com/etaaudio/ETA) | [ETA for Mac and Windows](https://github.com/etaaudio/ETA/releases/latest), with ETA Player |
| Play and send, with tone controls | [BAE Sender](https://github.com/etaaudio/bae-sender) | [BAE for Mac](https://github.com/etaaudio/bae-sender/releases/latest), next to ETA |
| Network | [The ETA protocol](https://github.com/etaaudio/ETA/blob/main/docs/SPEC.md) | nothing: it's what they all speak |
| Receive, on your own Linux | [ETA](https://github.com/etaaudio/ETA) | [The receiver](https://github.com/etaaudio/ETA/releases/latest) |
| Receive, a whole system | **ODE** (this one) | [An SD card image](https://github.com/etaaudio/open-design-endpoint-gentoo/releases): ETA, AirPlay and others, with a web page |
| Receive, ETA only | [Lyte OS](https://github.com/etaaudio/lyte-os) (experimental) | [An SD card image](https://github.com/etaaudio/lyte-os/releases) for a Raspberry Pi 4 and a direct cable |
