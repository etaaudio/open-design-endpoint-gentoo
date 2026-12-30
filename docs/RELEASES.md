# Maintaining releases

A Pi doesn't update single packages. Each ODE version is one tested, signed system that it
takes whole, and it goes back to the old one if the new one doesn't start. So maintaining ODE
means making releases: gather what's new, try it as a beta, publish it.

| Version | Made by | Who is offered it |
|---|---|---|
| `v0.3.0-beta.1`, `-beta.2`, ... | every push to the `beta` branch | Pis with *System → Updates → Try beta versions* on (on by itself on a Pi running a beta) |
| `v0.3.0` | the tag `v0.3.0` | every Pi |

`VERSION` holds the number of the **next** release. A release counts as newer than its own betas,
so beta testers move on to it by themselves. A Pi never goes back to an older version.

## The routine

1. **Every Monday** the workflow *Check for updates* compares the players' versions with their
   makers' newest, and looks for Gentoo security advisories for packages ODE builds. What's
   behind goes in one issue, *Updates to take in*. By hand: `python3 scripts/check-updates.py`.
2. **About once a month**, take them in on `integrate`:
   - **Players:** the issue says which file. After renaming an ebuild, check that its source still
     has the options the ebuild uses.
   - **Gentoo's packages, the kernel source included:** Actions → *Build ODE packages* → Run
     workflow, on `integrate`, with **force**. From any branch but `main` the packages go to
     `packages-test-<board>`, never to the ones releases use.
3. **Make a beta:** merge `integrate` into `beta` and push. It builds what changed, then
   publishes the next beta. Your Pi offers it under *System → Updates*.
4. **Try it on a real Pi:** sound from the DAC, settings kept over a restart, the same network
   address, one add-on installed and removed. Fix, push to `beta` again, repeat.
5. **Release it:** merge `beta` into `main`, and tag that commit `v<VERSION>`. Its packages are
   already built, so this takes minutes. Then put the next number in `VERSION`.

The HoloAudio Red goes with every release: the Pi 4 image carries its USB setting (`scripts/lint.sh` checks it).
Say in each release's notes which image it needs, and whether anyone has tried a real one.

To refresh Gentoo's packages for the beta itself, run *Build ODE packages* with **force** on
`main` first: betas and releases share those packages, so that they are the same ones you tried.

## A newer ETA receiver comes in by itself

Once an hour, and as soon as [eta-receiver](https://github.com/etaaudio/eta-receiver) changes, *Update parts* looks
for a newer one. It puts it on the branch `update-parts` and opens a pull request to the branch named in the repository
variable `UPDATE_BRANCH`: set it to `integrate`, so `main` stays what was last released. The pull request runs ODE's
tests (`ci.yml`).

- **If every test passes**, it is merged by itself with a merge commit. Then *Make a beta* (`beta.yml`) moves `beta`
  there too and builds the next beta, so whatever else is on `integrate` goes with it. Releasing it stays your decision
  (step 5).
- **If a test fails**, the pull request is closed and nothing changes. A newer eta-receiver is tried by itself. To try
  the same one again, run *Update parts* by hand.
- **To refuse an update**, close its pull request.

The pull request is opened and merged by the GitHub App `etaaudio-parts`. It needs *Contents* and *Pull requests*, both
*Read and write*. Without them the job *Land the parts* fails with "The permissions requested are not granted to this
installation".

GitHub reads the schedule from `main`, so `update-parts.yml` and `beta.yml` have to be there. The tests are those of
`integrate`, so merge `main` into it when they change. GitHub also refuses a workflow's push that changes workflow files:
after such a change, bring `beta` up to `integrate` by hand once.

## Security fixes don't wait for the month

For OpenSSL, OpenSSH, the kernel, wpa_supplicant, Python or a player that listens on the network:
take in just that, make a beta, try it briefly, release it as the number in `VERSION`.

## If something goes wrong

- **A beta is bad:** push a fix; the next beta replaces it. To take it back at once, delete its
  release and the files in the `beta-channel` release.
- **A release is bad:** don't delete it or move its tag. Release a higher version with the fix, as
  Pis never go back. Pis whose new version doesn't start have already gone back by themselves
  (Pi 4 and 5).
- **The signing key** (`UPDATE_SIGNING_KEY`) is what every Pi trusts. It lives only in GitHub's
  secrets and a password manager; if it's lost, Pis can't be updated and need a new card image.
