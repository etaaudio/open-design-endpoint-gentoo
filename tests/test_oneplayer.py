"""One player at a time: who is switched off for whom (web/features/oneplayer.py).
    python -m unittest discover -s tests"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
from features import oneplayer


def ep(id, device=True):
    return {"id": id, "name": id, "services": [id], "settings": [{"key": "device", "var": "D", "type": "device"}] if device else []}


ALL = [ep("eta"), ep("airplay"), ep("lyrion"), ep("roon", device=False)]
CARDS = [{"value": "hw:CARD=E2,DEV=0"}, {"value": "hw:CARD=Hat,DEV=0"}]


class OnePlayer(unittest.TestCase):
    def rivals(self, me, on, devices=None):
        state = lambda s: {"enabled": s in on, "state": "active" if s in on else "inactive"}   # noqa: E731
        with mock.patch.object(oneplayer.host, "installed", lambda s: True), \
                mock.patch.object(oneplayer.host, "service_state", state), \
                mock.patch.object(oneplayer.audiosettings, "output_devices", lambda: CARDS), \
                mock.patch.object(oneplayer.audiosettings, "read_values", lambda e: {"device": (devices or {}).get(e["id"], "")}):
            return [e["id"] for e in oneplayer.rivals(next(e for e in ALL if e["id"] == me), ALL)]

    def test_same_dac(self):
        self.assertEqual(self.rivals("airplay", {"eta"}), ["eta"])
        self.assertEqual(self.rivals("eta", {"airplay", "lyrion"}), ["airplay", "lyrion"])
        self.assertEqual(self.rivals("eta", {"eta"}), [])
        self.assertEqual(self.rivals("airplay", {"eta"}, {"airplay": "hw:CARD=E2,DEV=0"}), ["eta"])   # the default is card 0

    def test_two_dacs(self):
        self.assertEqual(self.rivals("airplay", {"eta"}, {"airplay": "hw:CARD=Hat,DEV=0"}), [])
        self.assertEqual(self.rivals("airplay", {"eta", "roon"}, {"airplay": "hw:CARD=Hat,DEV=0"}), ["roon"])   # may be either
        self.assertEqual(self.rivals("roon", {"eta"}, {"eta": "hw:CARD=Hat,DEV=0"}), ["eta"])

    def test_setting(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(oneplayer, "SETTINGS", Path(d, "p.json")):
            self.assertTrue(oneplayer.read()["one"])            # on by default
            for text, one in (('{"one": false}', False), ('{"one": true}', True), ("[]", True), ("nonsense", True)):
                oneplayer.SETTINGS.write_text(text)
                self.assertIs(oneplayer.read()["one"], one)
            oneplayer.SETTINGS.write_text('{"one": false}')
            with mock.patch.object(oneplayer, "rivals", side_effect=AssertionError):
                self.assertEqual(oneplayer.before_enable(ALL[0], ALL), [])


if __name__ == "__main__":
    unittest.main()
