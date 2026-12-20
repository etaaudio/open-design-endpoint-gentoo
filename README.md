# ODE: Open Design Endpoint

ODE is a series of projects, physical and virtual. This is the ODE OS: a free audio player OS for the Raspberry Pi.

The ODE OS turns a Raspberry Pi 3, 4 or 5 into a network music player. Put it on an SD card, connect the Pi to your router and your DAC (or speakers), and play to it from your phone or computer. Everything is set up from a web page, so you never need to type a Linux command.

![The ODE control panel](docs/screenshots/airplay.png)

**What it plays:**

- **ETA**: on and ready from the first boot. It finds your DAC by itself.
- **AirPlay 2**: play from an iPhone, iPad or Mac. Switch it on in the control panel.

ODE is free. If you enjoy it, you can [support ODE](https://etaheadphones.com/products/support-ode).

## What you need

- A Raspberry Pi 3, 4 or 5, with its power supply
- A microSD card, 8 GB or bigger
- An Ethernet cable to your router
- A USB DAC or a DAC HAT (or your speakers' USB input)
- A computer to write the SD card

## Set it up

1. **Download** the image for your Pi from the [Releases page](https://github.com/etaaudio/open-design-endpoint-gentoo/releases):
   - Pi 3: `ode-rpi3-….img.xz`
   - Pi 4: `ode-rpi4-….img.xz`
   - Pi 5: `ode-rpi5-….img.xz`

   They are not interchangeable: use the one for your board.
2. **Write it to the SD card** with [Raspberry Pi Imager](https://www.raspberrypi.com/software/): choose your device, then *Choose OS → Use custom*, pick the file you downloaded, then your SD card. If Imager offers "OS customisation", skip it; ODE doesn't use it.
3. **Plug it in:** SD card into the Pi, Ethernet to your router, your DAC into a USB port, then the power. The first start can take a minute or two.
4. **Open the control panel:** on a phone or computer on the same network, go to **http://ode.local/** and log in with the password **`audio`**. The panel asks you to choose a new one.

That's it. ETA is ready to play; switch on AirPlay if you want it, and the Pi appears in your Apple devices' AirPlay list.

> **`ode.local` doesn't open?** Some Android phones and older Windows PCs can't find `.local` names. Look the Pi up in your router's list of devices and open `http://` followed by its address (for example `http://192.168.1.40/`).

## The control panel

Each player has its own tab with an on/off switch and its settings. Changes are saved straight away.

| | |
|---|---|
| ![ETA settings](docs/screenshots/eta.png) | ![Performance monitor](docs/screenshots/performance.png) |
| **ETA**: name, DAC, network port and buffer. "Automatic" is right for most people. | **Performance**: live CPU, temperature and memory, and what each player uses. |
| ![On a phone](docs/screenshots/phone.png) | |
| It works on a phone too. | |

## Good to know

- **Runs from memory.** ODE copies itself into the Pi's memory when it starts, so it's quiet and doesn't wear out your SD card. Settings you change in the panel are saved to the card right away, so unplugging the Pi is safe.
- **No browser warnings.** Your Pi can give the panel a secure `https://` address. Under *System → Secure connection* there's a certificate to install once on each device, with step-by-step instructions for iPhone, Mac, Windows, Android and Linux.
- **One player at a time** can use the DAC. If two fight over it, switch off the one you don't use.
- **Updates.** Under *System → Updates* the Pi checks once a day for a new version and shows it there; it installs only when you click *Install*. Every update is signed by ODE and checksummed, and the Pi checks both before installing. The old version stays on the card until the new one has started, so a failed update leaves your Pi as it was. You can switch the daily check off.
- **Other kernels** (Pi 4 and 5). Under *System → Kernel* you can switch from ODE's standard real-time kernel to one with the BORE scheduler, or one with fully tickless audio cores. It installs like an update and needs a restart. If the new kernel doesn't start, the Pi goes back to the one it had.
- **Renamed the Pi?** If you change its name under *System*, the panel moves to the new name, for example `http://livingroom.local/`.

## Something not working?

- **No sound:** check the DAC is plugged in and switched on, then press *Restart* on the ETA tab.
- **Can't find the panel:** make sure your phone or computer is on the same network as the Pi, and that the Pi's Ethernet cable is connected.
- **Forgot the panel password:** write the image to the card again. This also resets your other settings. (If you use SSH, see the [detailed guide](docs/GUIDE.md) for a way to keep them.)

## For advanced users

ODE is built on Gentoo Linux with a real-time kernel, and every package is compiled for the Pi's own CPU. Logging in over SSH, building the image yourself, how it runs from RAM, every setting and the project layout are in the **[detailed guide](docs/GUIDE.md)**.
