# ETA's core collects the network packets

**Status: approved by the owner, 2026-12-24.** Nothing here is in a released ODE. For *Pure* first; *Smooth* only after Pure is measured.

## The problem

In Pure mode, on a real Pi 4, ODE counts about 3,600 interrupts a second. About 2,000 of them come from the network: one for
every packet of music. Core 2 takes them. ETA's core (3) takes none, and is 100% busy looking for work all the time anyway.

**The idea:** let ETA's core look into the network chip itself, so that the chip doesn't have to interrupt anyone.

**Not a goal:** better sound. Nobody expects to hear a difference, and there are no dropouts to fix today.

## How the other two do it

- **Lyte OS** uses two features Linux already has. The network port is told to hold back its interrupts, and the receiver's own
  connection empties the chip each time it reads ("busy polling"). On the same Pi 4 and network chip it measured **22 to 23
  network interrupts a second**, the same for every send cycle.
- **βETA OS** (FreeBSD) has only a plan: about 30 lines in the network driver. Not built yet, so it proves nothing for ODE.

Lyte OS's way carries over. FreeBSD's doesn't, as it is another kernel.

## No kernel patch, and no new kernel

- The Pi 4's network driver supports busy polling as it is.
- ODE's kernel has the feature on (`NET_RX_BUSY_POLL`). It was checked by running ODE's kernel settings through Linux 6.18.70's own
  configuration step, for the Pi 3, 4 and 5. It would only be lost if `NETCONSOLE` were built in; ODE has it as a module.
  First check on the Pi: the file `/proc/sys/net/core/busy_poll` must exist.

## The catch: raw Ethernet

ETA's packets can arrive two ways: as raw Ethernet, which ETA prefers on a cable, or as UDP. Lyte OS takes only UDP.
**Linux's busy polling can't be started from a raw Ethernet connection.**

There is a way around it. ETA's receiver has both connections open, and reads the UDP one whenever the raw one is empty. Busy
polling there empties the whole chip, the raw packets too. But Linux only knows which chip to look into after **one UDP packet has
arrived** on that connection. If the sender uses only raw Ethernet, that may never happen, and the interrupts would simply stay.

So the receiver must make sure of that first packet, or say honestly that collecting is off.

**Settled since (in `eta-receiver`):** the receiver asks the network which services there are (DNS-SD). Macs, printers and routers answer, by
UDP. If nobody does, everything stays as today and it asks again now and then. It says collecting is on only once it really is, so not in
the first moments after a start.

## What would change

| Where | Change |
|---|---|
| `eta-receiver` | A setting, `net_collect`, off by default. It turns busy polling on, only in busy mode, and reports whether it really works |
| `eta-receiver`, the port | Told to hold back its interrupts only once ETA really collects (held back earlier, the first try had 6 underruns). Undone at the next start. The receiver needs one more right for this (`CAP_NET_ADMIN`), which all of it but one short-lived part gives up |
| ODE | Pure turns the setting on, and puts back what was there when you leave. ETA's page says whether it is really on, and can turn it off. Never on Wi-Fi |

ODE uses `eta-receiver` only, nothing from the sender.

**How long the port may hold back:** Lyte OS uses 50 ms, as it looks every 10 ms. ETA in ODE looks all the time, so this proposes **2 ms**.
If ETA stops or hangs, the web page then gets its packets at most about 2 ms later than usual, not 50.

**Already written:** ODE's part is on the branch `net-collect`, made before this plan was asked for. It isn't merged, and has
only run against a pretend receiver. It turned the setting on in Smooth too; since this plan it is Pure only, until step 4 below.

## What happens to everything else

- **Web page, SSH, updates, discovery:** ETA's core empties the whole chip, so their packets pass through it too. The programs
  themselves stay on core 1. A big download is the worst case: many packets at once, handled between two pieces of music.
- **Sending:** packets the Pi sends still cause a few interrupts on core 2.
- **Core 2:** has almost nothing left to do, but stays reserved, ready to take over again.
- **No music:** nothing changes. ETA's core looks all the time, music or not.
- **ETA stopped or crashed:** nobody looks any more, so within about 2 ms Linux goes back to interrupts by itself.

**The web page, two ways. Settled 2026-12-24: the second.** In the emulator, page loads gave ETA's core about 12 interrupts a second, more than the
stop rule below allows, though no gap. So collecting starts when Hi-Fi closes the page (`net_collect = later`). After the next restart the page says whether it worked.

| | Always on in Pure | On when Hi-Fi closes the page |
|---|---|---|
| How | Page traffic passes through ETA's core until Hi-Fi closes the page after 5 minutes | Interrupts as today while the page is open; collecting starts when it closes |
| Good | Simplest, one state | Page traffic never touches ETA's core |
| Bad | A page load or an update could disturb the music | A switch while music plays; with *Keep everything on* it never starts; the page can't show that it works, as it is closed |
| Choose it if | Page loads cause no gap | They do |

## The risks for ETA's core

It has 0 interrupts today, and that could get worse:

1. **More work.** It would run Linux's network code between looks at the music. A burst could make it late.
2. **A timer of its own.** Each look restarts the 2 ms limit, which is a timer on core 3. It should never run out, but if it does, core 3
   gets an interrupt. ETA looks far more often than Lyte OS, so this is new ground.
3. **Waiting for a lock.** ETA's core could wait for another core inside Linux's network code.
4. **A bug could make the Pi unreachable**, as all network traffic depends on this.

**First sign, from the emulator:** no interrupts on ETA's core without page loads, about 12 a second while a page loaded four times a second, with
no gap. One run, on another network chip. That settled the choice above.

**Stop rule:** if core 3 takes more than 1 interrupt a second, or there is one new gap or underrun, it isn't released.

**Going back:** turn off *Network packets* on ETA's page, or choose *Standard*. If the page can't be reached, restart the Pi: the page
is open for the first 5 minutes. For the first trial that isn't enough, so it runs from a settings file in memory only: pulling the
power brings the old settings back.

## Expected interrupts

Measured on 2026-12-24, ODE 0.3.1-beta.3, Pi 4, Schiit Eitr 2, 44.1 kHz, quiet kernel, direct USB, two runs of 20 s each. The 3,600
and 2,000 agree with these records. **The last two columns are estimates.**

| Per second, in Pure | 20 ms buffer, 0.5 ms sends | 300 ms, 4 ms sends | Estimate, 20 ms / 0.5 ms | Estimate, 300 ms / 4 ms |
|---|---|---|---|---|
| Network | 2,013 and 2,014 | 269 and 265 | 15 to 50 | 15 to 50 |
| USB | 750 | 500 | 750 | 500 |
| Timer | 306 and 307 | 307 and 306 | about 310 | about 310 |
| Between cores, and the rest | about 530 | about 535 | about 530 | about 535 |
| **All** | **3,591 and 3,606** | **1,615 and 1,606** | **about 1,600 to 1,650** | **about 1,350 to 1,400** |
| ETA's core | 0 | 0 | 0, to be proven | 0, to be proven |

It gains a lot with 0.5 ms sends, and little with 4 ms sends. Smooth mode itself hasn't been measured.

## The other ways

- **Bundling, which ODE has:** the Pi 4's network chip hands over 4 packets at a time, from 40 ms of buffer. Allowing it at 20 ms would
  leave about 500 of the 2,000 (estimate), about 2,100 in all, for one changed number and no risk to core 3. It adds up to 1.5 ms of
  waiting at 0.5 ms sends. **This is the fallback if collecting fails.**
- **UDP only, as in Lyte OS:** removes the raw Ethernet catch, but changes how senders reach the Pi.
- **A patch to the network driver:** more control, but ours to keep up with every kernel. Only if Linux's own way fails.

## Tests

**1. In the emulator** (it has another network chip, so its interrupt counts mean nothing for the Pi):
- Raw packets arrive while only the UDP connection does the collecting. With no UDP packet at first, the page must say it is off.
- Turning it off, stopping ETA and killing ETA each bring normal networking back.
- Sound data stays bit-perfect while a large download runs. It is off on Wi-Fi. ODE's and the receiver's own tests pass.

**2. On the real Pi 4, 10 minutes at most, from the settings file in memory (`eta-tune` and the receiver both get it):**

| Minutes | What | Passes if |
|---|---|---|
| 0 to 2 | Safe preset (20 ms, 0.5 ms), the page closed, collecting off | At most about 3,600 |
| 2 to 5 | The same, collecting on | Network under 100, core 3 at most 1, no new gap or underrun |
| 5 to 7 | Pause, play, next track, another sample rate | No new gap or underrun |
| 7 to 9 | Unplugging the network cable and plugging it in; then collecting off again | Music comes back; interrupts as at the start |

**The safe preset decides.** Other settings are only noted, in a later run.

**Result, 24 December 2026: passed** on a Pi 4 with ODE 0.3.1, a test receiver (`01ce97c`) run from memory, 44.1 kHz 16-bit straight over USB.

| Per second | Off | On | On, after the cable |
|---|---|---|---|
| All | 1,674 to 1,776 | 1,165 to 1,268 | 1,196 |
| Network | 523 to 535 | 23 | 23 |
| ETA's core | 0 | 0.3 at most | 0.3 |

No new gap or underrun in any reading, during the switch or while songs were changed. Off is already lower than the 3,600 above.
A first run with the cable missed the limit: 1.0 before the cable (and 1,515 in all), then 1.3 on ETA's core after it, in 20-second
readings while someone was logged in over SSH. The repeat, with longer readings and nobody logged in, gave the last column.
Not tried on the Pi yet: another sample rate, Hi-Fi itself closing the page and starting it, and hours of play.

**3. Only the real Pi can show** the interrupt counts, whether its network driver behaves, how late core 3 gets, and the effect of a real
download. The Pi 3 and 5 have other network chips and stay off until someone has tried them.

**4. Smooth, later, in a run of its own:** the same with AirPlay or Roon playing, as their packets would pass through ETA's core as well.

## After approval

The ETA session finishes `net_collect`, ODE's branch follows this plan, the two are tested together, then the 10 minutes on your Pi.
A beta or a release is asked for separately.
