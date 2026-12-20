# ODE in detail

The technical guide: how ODE is built, how it runs, and every setting. New to Linux? Start with the [README](../README.md) instead.

ODE is a network audio endpoint OS for the Raspberry Pi 4 and 5, built on Gentoo. This project builds its SD card image from scratch: a Gentoo arm64 stage3 (OpenRC profile), a real-time (PREEMPT_RT) kernel built from the Raspberry Pi source, the Pi firmware, and these network audio endpoints:

**First release: ETA and AirPlay**, with btop and htop as system monitors. The other endpoints below are packaged and ready, and return by uncommenting their lines in `config/portage/sets/rpi4-audio`. The control panel shows only what's installed.

| Tile | Package | OpenRC service | Source |
|---|---|---|---|
| Roon | `media-sound/roonbridge` | `roonbridge` | Roon Labs binary |
| Lyrion | `media-sound/squeezelite` | `squeezelite` | this overlay |
| Music Assistant | Sendspin (`pip`, `/opt/sendspin`) | `sendspin` | PyPI `sendspin` |
| AirPlay 2 | `media-sound/shairport-sync` + `nqptp` | `shairport-sync`, `nqptp` | this overlay |
| Spotify Connect | `media-sound/librespot` | `librespot` | this overlay |
| HQPlayer NAA | `media-sound/networkaudiod` | `networkaudiod` | Signalyst binary |
| Tune (OAAT) | `media-sound/tune-bridge` | `tune-bridge` | this overlay, built from [Tune-Audio/oaat](https://github.com/Tune-Audio/oaat) |
| UPnP/DLNA & OpenHome | `media-sound/upmpdcli` + `mpd` | `upmpdcli`, `mpd` | `::gentoo` |
| ETA | `media-sound/eta-receiver::eta` | `eta-rx` | ETA's own overlay, from [etaaudio/ETA](https://github.com/etaaudio/ETA) |

On a fresh image ETA is on and ready, and the other installed endpoints are off; turn on the ones you use in the control panel. Only the base services start at boot: networking (dhcpcd), SSH, Avahi, chrony, syslog and the control panel. To have some endpoints on from the first boot, set `ENABLED_ENDPOINTS` (OpenRC service names, for example `eta-rx roonbridge`; the default is `eta-rx`) as a build variable. Each endpoint announces itself under the hostname (`ode` by default).

## Building it on GitHub

1. Push this folder to a GitHub repository.
2. Optional: add the repository **variables** `SSH_AUTHORIZED_KEY` (your public key) and `ENABLED_ENDPOINTS`, and the **secrets** `ADMIN_PASSWORD` and `WEB_PASSWORD`.
3. Under Actions, run **Build ODE images (Pi 4, Pi 5)**. Pushing a `v*` tag also builds both images and attaches them to a release.

The job runs on GitHub's native arm64 runner (`ubuntu-24.04-arm`), so nothing is emulated. Ubuntu is only the build host: the image itself is Gentoo, built in a chroot. Every package is compiled for the board's own CPU (`-mcpu=cortex-a72` on the Pi 4, `cortex-a76` on the Pi 5), with no generic binary packages; the compiled packages are cached between runs, and a build that runs out of time continues in a second and third pass. GitHub's free arm64 runners are for **public** repositories; a private repository needs a paid larger runner.

You can also build on any arm64 Linux machine with `sudo ./build.sh`. The environment variables are listed at the top of the script.

## First boot

1. Flash the image for your board, `ode-rpi4-*.img.xz` (Pi 4) or `ode-rpi5-*.img.xz` (Pi 5), with Raspberry Pi Imager or `xz -dc … | dd`. Each is compiled for its own CPU and has its own real-time kernel; they don't swap between boards.
2. Boot it on wired Ethernet. The settings partition grows to fill the card on first boot.
3. Log in with `ssh ode@ode.local`. The password is `audio` unless you set one, and you must change it at first login. Root is locked; use `sudo`.
4. ETA needs no setup: connect the Pi's Ethernet port toward the sender and plug in the DAC. Each time ETA starts, `eta-autoconfig` finds the port (eth0) and the DAC (a USB DAC, then a DAC HAT, else the Pi's own output) with ETA's own `eta-setup` detection and writes `/etc/eta-rx.conf`, so a DAC plugged in later is picked up when ETA restarts. To keep a hand-edited `/etc/eta-rx.conf`, delete its first line (the "automatic config" marker). `eta-setup check` over SSH says what is wrong if it doesn't play.

## Runs from RAM

At boot the whole system is copied into RAM and the SD card is no longer read. That is quieter for the audio path and much kinder to the card.

| Partition | Contents |
|---|---|
| `BOOT` (FAT32, 256 MB) | firmware, kernel, `initramfs8`, `config.txt` |
| `ODE_SYSTEM` (ext4) | `root.sqfs`: the whole system, compressed (xz) and read-only, plus its checksum |
| `ODE_DATA` (ext4) | `persist.tar` (and `persist.tar.old`): your settings; grows to fill the card on first boot |

1. The initramfs copies `root.sqfs` into RAM, checks it against `root.sqfs.sha256`, and unmounts the card. If the Pi doesn't have enough free RAM for the image plus at least 256 MB (or a third of RAM), it runs the image from the card instead and says so on the console.
2. It unpacks your saved settings into a RAM layer on top of the image (overlayfs), then starts the system from that.
3. Everything written while running stays in RAM. `rpi-persist` writes your settings back to `ODE_DATA`: right after a change in the control panel (switches, settings, password), every 10 minutes if anything else changed, and at shutdown. It writes only when something really changed, as one file plus the previous copy.

What is kept: `/etc`, `/var/lib`, `/home`, `/root`, Roon's `/var/roon` and librespot's cache, minus things that are not settings (DHCP leases, clock drift, logs, caches). What is not kept: logs (capped at 4 MB in RAM), and anything installed with `emerge`: the system is an appliance, so new packages go into the next image.

- `rpi-persist status` shows the boot mode and when settings were last saved; `sudo rpi-persist save` saves now.
- After changing your SSH password, run `sudo rpi-persist save` (or wait 10 minutes) before pulling the power.
- `/boot` is not mounted. To edit `config.txt`: `sudo mount /boot`, edit, `sudo umount /boot`.
- Kernel command line: `ode.mode=disk` runs the image from the card; `ode.shell` stops in a shell just before the system starts.
- The image size (and so the RAM it takes) is printed at the end of the build. The Gentoo package tree is left out by default; `KEEP_PORTAGE_TREE=1` keeps it, in RAM.

## Control panel

Open `http://ode.local/` (or the Pi's IP address) from any device on your network. A sidebar on the left lists every endpoint with its status and its own on/off switch, plus System at the bottom. Selecting one opens all of its options in one panel on the right, with its status, Restart, and a Save / Undo bar. A gold dot next to a name means unsaved changes. On means the OpenRC service is in the default runlevel and running now; off stops it and takes it out of the runlevel. If an endpoint fails to start, the switch goes back to off and the page shows the error.

Nothing loads before you log in: the panel serves only its login page (the terminal's files and every setting need a login). After that, each tab reads its settings only when you open it, or when its endpoint is on; the 5-second refresh re-reads only the tab that's open, and the monitor, network status and terminal run only while their tab is open. Endpoints you switched on still start at boot, so they play without anyone logged in.

The **Performance** tab has a live monitor (CPU per core with clock speed, temperature, throttling, memory, how much of the RAM system has changed, load, uptime, and the busiest processes with the endpoint each belongs to; it updates every 2 seconds, only while the tab is open) and these settings:

- **CPU governor** (performance, on demand, scheduler-guided, power save) and the **core for network and USB interrupts**: applied at once and at every boot by `rpi-tune`. On a Pi 4 the USB interrupts can't move (they sit behind the PCIe bridge); Ethernet's can.
- **Cores in use** (core parking, `maxcpus=`) and **reserved cores** (`isolcpus= nohz_full= rcu_nocbs=`, for ETA's busy mode): written to `/boot/cmdline.txt` (only those keys; the old file is kept as `cmdline.txt.bak`), so they need a restart of the Pi. The tab says so and has a Restart button.
- **Affinity**: the cores each endpoint runs on, set on every thread of the service (its OpenRC cgroup) and kept across restarts and respawns. ETA isn't in this list: it places itself.
- **Monitors**: btop (C++) and htop (C, with a CGROUP column, which on OpenRC is the service, e.g. `openrc.shairport-sync`) in the first release. bottom, nethogs, bandwhich and below are packaged too and return by uncommenting them in the package set (bandwhich and below sit behind `OPTIONAL_MONITORS=1`, as they have no arm64 keyword in Gentoo); the panel only offers what's installed. The two network monitors carry capabilities (`cap_net_raw,cap_net_admin,cap_sys_ptrace,cap_dac_read_search`) instead of running as root, and only the `rpi-netmon` group may run them.
- **Terminals**: at the top of the tab, a button per monitor opens it right in the browser (xterm.js, served by the Pi itself), on a pseudo-terminal over a WebSocket. Each program gets a tab of its own, like a console: open several, switch between them, and **closing a tab ends that program** on the Pi, as does closing the browser tab or losing the connection (hang-up, then kill). They run as the panel's own unprivileged user, and only those programs, never a shell. Up to 6 at once.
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
  | Spotify | device name, output, quality (96/160/320), volume control (log, linear, fixed), starting volume, normalisation |
  | Tune | bridge name, output, native DSD |
  | UPnP | renderer name, OpenHome on/off, UPnP-AV on/off |
  | ETA | receiver name, DAC (automatic by default), network port (automatic, Ethernet or Wi-Fi), buffer, remote control from senders |
  | Roon, HQPlayer | set in Roon and in HQPlayer; the tab says where |

  Saving writes `/etc/rpi-audio/<service>.conf`, which the service's init script reads. A running player restarts to apply it. Every value is checked against the schema in `endpoints.json` by the server and again by the root helper, and none can contain quotes, `$`, backticks or backslashes. You can edit those files over SSH too.
- **Discovery:** Avahi announces it as `_http._tcp`, so it also shows up in Bonjour browsers.

The panel shows the ODE wordmark (`web/ode-lockup.svg`, `web/ode-icon.svg`) in ETA's colours (indigo, lavender and gold, from [etaaudio/ETA](https://github.com/etaaudio/ETA)); ETA remains the name of the receiver and protocol it ships. `/etc/os-release` names the system ODE (`ID=ode`, `ID_LIKE=gentoo`). The console login screen (`/etc/issue`, with the Pi's IP address) and the SSH welcome (`/etc/motd`) show the ODE wordmark too; `/usr/share/rpi-audio/make-banners.sh` rewrites them if you change the hostname.

The page's source is in `web/`. `build.sh` copies it into the overlay package at build time.

## Kernel: real-time, built per board

The build compiles its own kernel from Gentoo's `sys-kernel/raspberrypi-sources` (the Raspberry Pi Foundation's tree, `bcm2711_defconfig` for the Pi 4 and `bcm2712_defconfig` for the Pi 5) with:

- `PREEMPT_RT`: fully preemptible, for steady audio latency (in mainline since 6.12, no outside patch). The build stops if the finished config isn't `PREEMPT_RT`.
- a 1000 Hz tick, and `-mcpu` for the board's CPU.

It's named `<version>-v8-ode-rt` on the Pi 4 and `<version>-2712-ode-rt` on the Pi 5; `uname -a` shows `PREEMPT_RT`, and its config is at `/boot/config-<version>` on the boot partition. Built once and cached by source version and config.

Everything else is compiled for the board's CPU too (no generic binary packages); see `config/portage/make.conf`.

## Time

The Pi 5 has a real time clock, and ODE uses it. The Pi 4 has none: at shutdown `rpi-persist` saves the time with your settings, and at boot the clock starts from there (or from the image's build date, whichever is later); chrony then sets it from the network. Without a network it runs from that saved time.

## One DAC, many endpoints

Every endpoint plays to ALSA `default`, which is card 0. Onboard audio and HDMI audio are disabled, so card 0 is your USB DAC or I2S HAT. For a HAT, uncomment its overlay in `/boot/config.txt`.

Only one endpoint can hold the DAC at a time. Squeezelite (`-C 5`), shairport-sync and mpd release it when idle, and Roon, NAA, ETA and OAAT open it per stream. If two endpoints fight over it, switch off the ones you don't use in the control panel, or over SSH:

```
sudo rc-service librespot stop && sudo rc-update del librespot   # for example
```

Per-endpoint options are in `/etc/conf.d/{squeezelite,librespot,tune-bridge}`, `/etc/shairport-sync.conf`, `/etc/networkaudiod/networkaudiod.xml`, `/etc/upmpdcli.conf` and `/etc/mpd.conf`. Logs go to syslog: `/var/log/messages`.

## Layout

```
build.sh                    host driver: stage3 → chroot build → boot files → .img.xz
scripts/chroot-build.sh     runs inside the chroot: sync, emerge, users, services
config/portage/             make.conf, USE, keywords, licenses, binhost, the @rpi4-audio set
overlay/                    ::rpi4-audio ebuilds for packages not in ::gentoo
rootfs/                     files copied into / (chrony config, initramfs, rpi-persist, banners, Sendspin init script)
web/                        the control panel (server.py, svcctl, page, init script, sudoers)
boot/                       config.txt and cmdline.txt for the FAT partition (initramfs8 is built)
.github/workflows/          the image build
```

Notes:
- `librespot` and `tune-bridge` are templates. The build fills their `CRATES` with pycargoebuild. OAAT doesn't commit a `Cargo.lock`, so one is generated at build time.
- Roon publishes a single unversioned tarball, so its Manifest is regenerated on every build. Roon Bridge updates itself after install.
