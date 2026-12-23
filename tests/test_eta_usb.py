"""Direct USB gives way to ALSA while another player is on (web/features/eta.py).
    python -m unittest discover -s tests"""
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
import addons
import audiosettings
import features
import host
from features import eta

EPS = json.loads((Path(__file__).parent.parent / "web/endpoints.json").read_text(encoding="utf-8"))
ETA = next(e for e in EPS if e["id"] == "eta")


class DirectUsb(unittest.TestCase):
    def restarted(self, on, used, usb="on", hog="on"):
        """The calls after players changed: `on` are enabled, eta-rx runs with usb_direct = `used`."""
        calls = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(eta, "CONF", Path(d, "eta-rx.conf")), \
                mock.patch.object(audiosettings, "SETTINGS_DIR", Path(d, "panel")), \
                mock.patch.object(host, "started", lambda s: s in on), \
                mock.patch.object(host, "service_state", lambda s: {"enabled": s in on}), \
                mock.patch.object(host, "restart", lambda s: calls.append(("restart", s))):
            Path(d, "panel").mkdir()
            audiosettings.write(ETA, {**audiosettings.read_values(ETA), "usb": usb, "hog": hog})
            eta.CONF.write_text(f"# usb_direct = off\nhog = {hog or 'off'}\nusb_direct = {used}\n")
            eta.players_changed(EPS, lambda s: calls.append(("prepare", s)))
            self.assertEqual(audiosettings.read_values(ETA)["usb"], usb)      # the choice is kept
        return calls

    def test_gives_way_and_comes_back(self):
        again = [("prepare", "eta-rx"), ("restart", "eta-rx")]
        self.assertEqual(self.restarted({"eta-rx", "shairport-sync"}, "on"), again)
        self.assertEqual(self.restarted({"eta-rx"}, "off"), again)

    def test_music_goes_on_when_nothing_changes(self):
        self.assertEqual(self.restarted({"eta-rx"}, "on"), [])
        self.assertEqual(self.restarted({"eta-rx", "shairport-sync", "roonbridge"}, "off"), [])
        self.assertEqual(self.restarted({"eta-rx", "shairport-sync"}, "off", usb=""), [])
        self.assertEqual(self.restarted({"eta-rx", "shairport-sync"}, "on", hog=""), [])
        self.assertEqual(self.restarted({"shairport-sync"}, "on"), [])                      # ETA is off

    def test_every_way_a_player_goes_on_or_off(self):
        web = Path(__file__).parent.parent / "web"
        loader = importlib.machinery.SourceFileLoader("svcctl", str(web / "svcctl"))
        svcctl = importlib.util.module_from_spec(importlib.util.spec_from_loader("svcctl", loader))
        loader.exec_module(svcctl)
        svcctl.ENDPOINTS = str(web / "endpoints.json")

        each = features.each

        def run(*args, start=0):
            calls = []
            do = lambda what, rc=0: lambda s: calls.append(f"{what} {s}") or rc   # noqa: E731
            with mock.patch.multiple(svcctl.host, enable=do("enable"), disable=do("disable"), stop=do("stop"), start=do("start", start)), \
                    mock.patch.multiple(svcctl, prepare=lambda s: None, persist=lambda: None, pin=lambda e: None), \
                    mock.patch.object(features, "each", lambda name: each(name) if name == "COMMANDS" else []), mock.patch.multiple(addons, remove=lambda *a, **k: None, known_ids=lambda: ["airplay"]), \
                    mock.patch.object(features, "call", lambda name, *a: calls.append(name)), \
                    mock.patch.dict(sys.modules, {"__main__": svcctl}), mock.patch.object(sys, "argv", ["svcctl", *args]):
                try:
                    svcctl.main()
                except SystemExit:
                    pass
            return calls

        on = run("enable", "airplay")
        self.assertLess(on.index("players_changed"), on.index("start shairport-sync"))      # ETA lets go first
        self.assertGreater(on.index("players_changed"), on.index("enable shairport-sync"))
        self.assertEqual(run("enable", "airplay", start=1)[-1], "players_changed")          # it didn't start: back
        self.assertEqual(run("disable", "airplay")[-1], "players_changed")
        self.assertEqual(run("addon-run", "remove", "airplay"), ["players_changed"])

    def test_page_says_what_is_used(self):
        st = {"realtime": True, "dac": {"output": "usb"}}
        self.assertIn("directly over USB", eta.timing(st))
        st["dac"]["output"] = "alsa"
        self.assertIn("(ALSA)", eta.timing(st))
        self.assertNotIn("USB", eta.timing(st))
        self.assertIn("(ALSA)", eta.timing({"realtime": False, "mode": "sleep", "dac": {"output": "alsa"}}))
        self.assertEqual(eta.timing({"realtime": True}), "Busy mode: ETA polls the network on a core of its own.")


if __name__ == "__main__":
    unittest.main()
