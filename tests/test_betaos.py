"""ODE beside βETA OS (web/features/betaos.py), with folders in place of the card."""
import os
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
T = Path(tempfile.mkdtemp())
os.environ.update(ODE_UPDATE_RUN=str(T / "run"), AUDIO_WEB_SYS=str(T / "sys"))
import updates  # noqa: E402
from features import betaos  # noqa: E402


def part(name, number):
    d = T / "sys/devices" / name.rsplit("p", 1)[0] / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "partition").write_text(f"{number}\n")
    (T / "sys/class/block").mkdir(parents=True, exist_ok=True)
    link = T / "sys/class/block" / name
    if not link.exists():
        link.symlink_to(d)


class BetaOS(unittest.TestCase):
    def setUp(self):
        for n in (1, 3):
            part(f"mmcblk0p{n}", n)
        part("sda1", 1)
        self.card = T / "card"
        self.card.mkdir(exist_ok=True)
        (T / "run").mkdir(exist_ok=True)
        for f in [*self.card.iterdir(), *(T / "run").iterdir()]:
            f.unlink()
        self.labels = {"BETA-OS": "/dev/mmcblk0p1", "BOOT": "/dev/mmcblk0p3"}
        self.started = []

        def run(cmd, **_):
            dev = self.labels.get(cmd[1].split("=")[1], "")
            return mock.Mock(returncode=0 if dev else 1, stdout=dev + "\n")
        for p in (mock.patch.object(betaos.subprocess, "run", run),
                  mock.patch.object(betaos.subprocess, "Popen", lambda cmd, **_: self.started.append(cmd)),
                  mock.patch.object(updates, "Mounted", lambda *a: nullcontext(self.card)),
                  mock.patch.object(updates, "_panel_up", lambda: True),
                  mock.patch.object(betaos.time, "sleep", lambda s: self.net("up"))):
            p.start()
            self.addCleanup(p.stop)

    def net(self, state):
        for name, s in (("lo", "unknown"), ("eth0", state)):
            d = T / "sys/class/net" / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "operstate").write_text(s + "\n")

    def test_stays_and_goes_back(self):
        betaos.tuned([])
        self.assertEqual(self.started[0][-1], "betaos-stay")
        self.assertEqual(betaos.STATE.read_text(), "once")
        betaos.tuned([])                                    # after a change of the settings: not again
        self.assertEqual(len(self.started), 1)
        self.net("down")
        betaos._stay([], None)                              # waits for the network (sleep plugs it in)
        self.assertEqual((self.card / "autoboot.txt").read_text(), "[all]\nboot_partition=3\n")
        self.assertEqual(betaos.STATE.read_text(), "stays")
        self.assertEqual(updates._tryboot_arg(), b"3 tryboot")
        betaos._back([], None)
        self.assertFalse((self.card / "autoboot.txt").exists())
        self.assertEqual(self.started[-1], ["reboot"])

    def test_a_card_of_its_own(self):
        for labels in ({"BOOT": "/dev/mmcblk0p1"}, {"BOOT": "/dev/mmcblk0p3", "BETA-OS": "/dev/sda1"}):   # alone; βETA OS on another card
            self.labels = labels
            betaos.STATE.unlink(missing_ok=True)
            betaos.tuned([])
            betaos._stay([], None)
            self.assertRaises(SystemExit, betaos._back, [], None)
        self.assertEqual((self.started, list(self.card.iterdir()), betaos.STATE.read_text()), ([], [], ""))
        self.assertEqual(updates._tryboot_arg(), b"0 tryboot")


if __name__ == "__main__":
    unittest.main()
