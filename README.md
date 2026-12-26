<p align="center"><img src="web/ode-icon.svg" alt="ODE: Open Design Endpoint logo" width="128"></p>
<h1 align="center">ODE: Open Design Endpoint</h1>
<p align="center">Turn a Raspberry Pi into a network music player.</p>

<p align="center"><b><a href="https://github.com/etaaudio/open-design-endpoint-gentoo/releases/latest">Download ODE</a></b> (free)</p>

Put ODE on an SD card, connect the Pi to your router and your DAC (or speakers), and play to it from your phone or computer. Everything is set up from a web page, so you never need to type a Linux command.

![The ODE control panel](docs/screenshots/airplay.png)

**What it plays:**

- **ETA**: on and ready from the first boot. It finds your DAC by itself.
- **Every other player is one click away**: AirPlay 2, Roon, Lyrion (Squeezebox), Music Assistant, HQPlayer (NAA), Tune and UPnP/DLNA. Click *Install* next to it in the control panel's side menu. ODE stays small and quiet with only what you use.

ODE is free. If you enjoy it, you can [support ODE](https://etaheadphones.com/products/support-ode).

## What you need

- A Raspberry Pi 3, 4 or 5, with its power supply
- A **spare** microSD card, 8 GB or bigger: everything on it is erased
- An Ethernet cable to your router
- A USB DAC (or your speakers' USB input). A DAC HAT works too, but needs [a setting changed by hand](docs/GUIDE.md#one-dac-many-endpoints)
- A computer to write the SD card
- To play from a Mac or Windows PC: [ETA](https://github.com/etaaudio/ETA/releases/latest), on that computer

## Set it up

1. **Download** the image for your Pi from the [Releases page](https://github.com/etaaudio/open-design-endpoint-gentoo/releases):
   - Pi 3: `ode-rpi3-….img.xz`
   - Pi 4: `ode-rpi4-….img.xz`
   - Pi 5: `ode-rpi5-….img.xz`

   They are not interchangeable: use the one for your board.
2. **Write it to the SD card** with [Raspberry Pi Imager](https://www.raspberrypi.com/software/): choose your device, then *Choose OS → Use custom*, pick the file you downloaded, then your SD card. If Imager offers "OS customisation", skip it; ODE doesn't use it.
3. **Plug it in:** SD card into the Pi, Ethernet to your router, your DAC into a USB port, then the power. The first start can take a minute or two.
4. **Open the control panel:** on a phone or computer on the same network, go to **http://ode.local/** and log in with the password **`audio`**. The panel asks you to choose a new one.
5. **Turn your amp down**, open [ETA Player](https://github.com/etaaudio/ETA) on your computer and play. It plays at full level, so turn the amp up slowly.

Want another player, such as AirPlay? Click *Install* next to it in the side menu, then turn on its switch. The Pi then appears in your Apple devices' AirPlay list. ETA switches off, as one player uses the DAC at a time; switch it back on to use ETA.

> **`ode.local` doesn't open?** Some Android phones and older Windows PCs can't find `.local` names. Look the Pi up in your router's list of devices and open `http://` followed by its address (for example `http://192.168.1.40/`).

## The control panel

Each player has its own tab with an on/off switch and its settings. The switches work straight away. After changing other settings, press *Save*.

| | |
|---|---|
| ![ETA settings](docs/screenshots/eta.png) | ![Performance monitor](docs/screenshots/performance.png) |
| **ETA**: name, DAC, network port and buffer. "Automatic" is right for most people. | **Performance**: live CPU, temperature and memory, and what each player uses. |
| ![On a phone](docs/screenshots/phone.png) | ![ETA's modes](docs/screenshots/modes.png) |
| It works on a phone too. | **ETA's modes**: Standard, Smooth or Pure, and Hi-Fi, which stops everything the music doesn't need. That includes this control panel, after 5 minutes: restart the Pi to get it back. |

## Good to know

- **Runs from memory.** ODE copies itself into the Pi's memory when it starts, so it's quiet and doesn't wear out your SD card. Settings you change in the panel are saved to the card right away, so unplugging the Pi is safe.
- **No browser warnings.** Your Pi can give the panel a secure `https://` address. Under *System → Secure connection* there's a certificate to install once on each device, with step-by-step instructions for iPhone, Mac, Windows, Android and Linux.
- **One player at a time** can use the DAC. Switching one on switches off the others on that DAC. You can change this under *System → Players*.
- **Updates.** Under *System → Updates* the Pi checks once a day for a new version and shows it there; it installs only when you click *Install*. Every update is signed by ODE and checksummed, and the Pi checks both before installing. The old version stays on the card until the new one has started, so a failed update leaves your Pi as it was. You can switch the daily check off.
- **Renamed the Pi?** If you change its name under *System*, the panel moves to the new name, for example `http://livingroom.local/`.

## Something not working?

- **No sound:** check the DAC is plugged in and switched on, then press *Restart* on the ETA tab.
- **Can't find the panel:** make sure your phone or computer is on the same network as the Pi, and that the Pi's Ethernet cable is connected.
- **Forgot the panel password:** write the image to the card again. This also resets your other settings. (If you use SSH, see the [detailed guide](docs/GUIDE.md) for a way to keep them.)

## Licence

The [MIT licence](LICENSE) covers this repository's own code: the build scripts, the control panel and the ebuilds. The packages in the image keep their own licences, and so do the add-ons (Roon Bridge and HQPlayer NAA are their makers' closed-source programs) and `web/vendor/` (xterm.js, MIT).

Raspberry Pi is a trademark of Raspberry Pi Ltd. Gentoo is a trademark of the Gentoo Foundation, Inc. ODE is not made or endorsed by either.

---

**[Advanced](docs/GUIDE.md)**: SSH, every player and setting, how it works, how it fits with the other ETA projects, and building it yourself.
