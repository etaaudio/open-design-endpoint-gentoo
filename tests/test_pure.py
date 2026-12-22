"""Pure mode (web/features/etapure.py): what it changes, and that it all comes back.
    python -m unittest discover -s tests"""
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
import audiosettings
import perfsettings
from features import etapure

EPS = json.loads((Path(__file__).parent.parent / "web/endpoints.json").read_text(encoding="utf-8"))


class Pure(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        root = Path(self.d.name)
        self.on, self.calls = {"eta-rx", "shairport-sync", "nqptp"}, []
        def do(what):
            def f(s):
                self.calls.append((what, s))
                {"enable": self.on.add, "disable": self.on.discard}.get(what, lambda s: None)(s)
                return 0
            return f
        host = etapure.host
        self.cmdline = []
        main = types.SimpleNamespace(edit_cmdline=self.cmdline.append, prepare=do("prepare"), pin=lambda e: None,
                                     auto_governor=lambda e, v: "", ENDPOINTS="")
        for p in (mock.patch.object(etapure, "SETTINGS", root / "pure.json"), mock.patch.object(audiosettings, "SETTINGS_DIR", root),
                  mock.patch.object(perfsettings, "SETTINGS", root / "performance.json"), mock.patch.object(perfsettings, "SYS", root / "sys"),
                  mock.patch.object(perfsettings, "PROC", root / "proc"), mock.patch.object(etapure, "_main", lambda: main),
                  mock.patch.object(host, "installed", lambda s: s != "roonbridge"), mock.patch.object(host, "started", lambda s: s in self.on),
                  mock.patch.object(host, "service_state", lambda s: {"enabled": s in self.on, "state": "active" if s in self.on else "inactive"}),
                  mock.patch.object(host, "service_pids", lambda s: set()),
                  *(mock.patch.object(host, k, do(k)) for k in ("start", "stop", "restart", "enable", "disable"))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.d.cleanup)
        self.root = root
        self.eta = next(e for e in EPS if e["id"] == "eta")

    def test_round_trip(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "buffer": "30", "mode": "sleep"})
        before = perfsettings.validate({"governor": "ondemand", "isolated": "3", "irq_core": "1", "affinity": {"airplay": "2"}}, [e["id"] for e in EPS])
        perfsettings.write(before)
        self.assertEqual(etapure.switch(True, EPS, lambda: None), [])
        v, p = audiosettings.read_values(self.eta), perfsettings.read_settings()
        self.assertEqual((v["hog"], v["usb"], v["mode"], v["buffer"]), ("on", "on", "", "30"))      # the buffer is the user's
        self.assertEqual((p["governor"], p["isolated"], p["irq_core"], p["affinity"]), ("", "2-3", "", {}))
        self.assertEqual(self.on, {"eta-rx"})
        self.assertEqual(self.cmdline[-1]["isolated"], "2-3")
        self.assertIn(("prepare", "eta-rx"), self.calls)
        with self.assertRaises(SystemExit) as e:                                                   # no other player meanwhile
            etapure.before_enable(next(x for x in EPS if x["id"] == "airplay"), EPS)
        self.assertIn("Pure mode is on", str(e.exception))
        self.assertEqual(etapure.before_enable(self.eta, EPS), [])
        self.assertEqual(etapure.switch(True, EPS, lambda: None), [])                               # twice changes nothing
        self.assertEqual(etapure.read()["paused"], ["airplay"])
        self.calls.clear()
        self.assertEqual(etapure.switch(False, EPS, lambda: None), [])
        v = audiosettings.read_values(self.eta)
        self.assertEqual((v["hog"], v["usb"], v["mode"], v["buffer"]), ("", "", "sleep", "30"))
        self.assertEqual(perfsettings.read_settings(), before)
        self.assertEqual(self.on, {"eta-rx", "shairport-sync", "nqptp"})
        self.assertLess(self.calls.index(("restart", "eta-rx")), self.calls.index(("start", "shairport-sync")))   # ETA lets go of the DAC first
        self.assertFalse(etapure.read()["on"])

    def test_changed_meanwhile(self):
        """What the user changed while Pure mode was on is theirs: it stays."""
        etapure.switch(True, EPS, lambda: None)
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "mode": "busy"})
        perfsettings.write({**perfsettings.read_settings(), "governor": "powersave"})
        etapure.switch(False, EPS, lambda: None)
        self.assertEqual(audiosettings.read_values(self.eta)["mode"], "busy")
        self.assertEqual((perfsettings.read_settings()["governor"], perfsettings.read_settings()["isolated"]), ("powersave", ""))

    def test_wifi(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "interface": "wlan0"})
        with self.assertRaises(SystemExit):
            etapure.switch(True, EPS, lambda: None)
        self.assertFalse(etapure.read()["on"])
        self.assertEqual(self.on, {"eta-rx", "shairport-sync", "nqptp"})

    def test_confine(self):
        for pid, cmd in (("1", "init"), ("20", ""), ("30", "eta-rx"), ("40", "sshd")):
            (self.root / "proc" / pid / "task" / pid).mkdir(parents=True)
            (self.root / "proc" / pid / "cmdline").write_text(cmd)
        moved = {}
        with mock.patch.object(etapure.os, "sched_setaffinity", moved.__setitem__, create=True), \
                mock.patch.object(etapure.host, "service_pids", lambda s: {30}):
            etapure._write_state({"on": True})
            etapure.tuned(EPS)                                # cores not reserved yet: leave them be
            self.assertEqual(moved, {})
            f = self.root / "sys/devices/system/cpu/isolated"
            f.parent.mkdir(parents=True)
            f.write_text("2-3\n")
            etapure.tuned(EPS)
        self.assertEqual(moved, {1: {1}, 40: {1}})            # not the kernel thread, not ETA

    def test_checks(self):
        etapure.switch(True, EPS, lambda: None)
        texts = lambda st: [c["text"] for c in etapure.checks(EPS, st) if not c["ok"]]   # noqa: E731
        self.assertTrue(any("restart the Pi" in t for t in texts({})))
        for name, text in (("isolated", "2-3"), ("cpu0/cpufreq/scaling_governor", "performance")):
            f = self.root / "sys/devices/system/cpu" / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        self.assertEqual(texts({"realtime": True, "dac": {"output": "usb"}}), [])
        self.assertEqual(len(texts({"realtime": True, "dac": {"output": "alsa"}})), 1)

    def test_held_dac_is_listed(self):
        from features import eta
        with mock.patch.object(audiosettings, "ASOUND", self.root / "none"), \
                mock.patch.object(eta, "status", lambda: {"dac": {"output": "usb", "name": "Eitr 2"}, "dacs": [{"id": "hw:CARD=E2,DEV=0"}]}):
            self.assertEqual(audiosettings.held_device(), {"value": "hw:CARD=E2,DEV=0", "label": "Eitr 2"})
        with mock.patch.object(eta, "status", lambda: {"dac": {"output": "alsa"}, "dacs": [{"id": "hw:0"}]}):
            self.assertIsNone(audiosettings.held_device())

    def test_usb_bundle(self):
        f = self.root / "sys/module/snd_usb_audio/parameters/bundle_ms"
        self.assertEqual(perfsettings.apply_usb_bundle(""), [])        # a kernel without it
        f.parent.mkdir(parents=True)
        for model, choice, want in (("Raspberry Pi 4 Model B", "", "4"), ("Raspberry Pi 3 Model B", "", "0"),
                                    ("Raspberry Pi 3 Model B", "on", "4"), ("Raspberry Pi 4 Model B", "off", "0")):
            f.write_text("9")
            m = self.root / "proc/device-tree/model"
            m.parent.mkdir(parents=True, exist_ok=True)
            m.write_text(model)
            perfsettings.apply_usb_bundle(choice)
            self.assertEqual(f.read_text(), want)


if __name__ == "__main__":
    unittest.main()
