"""ETA's modes (web/features/etamode.py): what they change, and that it all comes back.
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
from features import eta as eta_page, etamode, hifi
from test_eta_usb import DirectUsb  # noqa: F401  (runs with these: ci.yml needs no change)

EPS = json.loads((Path(__file__).parent.parent / "web/endpoints.json").read_text(encoding="utf-8"))


class Modes(unittest.TestCase):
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
        host = etamode.host
        self.cmdline, self.status, self.chip = [], {}, (57, 1)
        main = types.SimpleNamespace(edit_cmdline=self.cmdline.append, prepare=do("prepare"), pin=lambda e: None,
                                     auto_governor=lambda e, v: "", ENDPOINTS="")
        for p in (mock.patch.object(etamode, "SETTINGS", root / "pure.json"), mock.patch.object(audiosettings, "SETTINGS_DIR", root),
                  mock.patch.object(perfsettings, "SETTINGS", root / "performance.json"), mock.patch.object(perfsettings, "SYS", root / "sys"),
                  mock.patch.object(perfsettings, "PROC", root / "proc"), mock.patch.object(etamode, "_main", lambda: main),
                  mock.patch.object(host, "installed", lambda s: s != "roonbridge"), mock.patch.object(host, "started", lambda s: s in self.on),
                  mock.patch.object(host, "service_state", lambda s: {"enabled": s in self.on, "state": "active" if s in self.on else "inactive"}),
                  mock.patch.object(host, "service_pids", lambda s: set()), mock.patch.object(etamode, "RUN", root / "run"),
                  mock.patch.object(eta_page, "status", lambda: self.status), mock.patch.object(etamode, "coalesce", self.coalesce), mock.patch.object(hifi, "tuned", lambda e: None),
                  *(mock.patch.object(host, k, do(k)) for k in ("start", "stop", "restart", "enable", "disable"))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.d.cleanup)
        self.root = root
        self.eta = next(e for e in EPS if e["id"] == "eta")

    def coalesce(self, port, want=None):
        if port != "end0" or self.chip is None:
            return None
        if want:
            self.chip = (4005 if want[0] == 4000 else want[0], want[1])
        return self.chip

    def port(self):
        (self.root / "sys/class/net/end0").mkdir(parents=True)

    def test_smooth(self):
        self.port()
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "buffer": "20", "hog": "on"})
        perfsettings.write(perfsettings.validate({"affinity": {"airplay": "2-3", "lyrion": "0-1"}}, [e["id"] for e in EPS]))
        before = perfsettings.read_settings()
        self.assertEqual(etamode.switch("smooth", EPS, lambda: None), [])
        v, p = audiosettings.read_values(self.eta), perfsettings.read_settings()
        self.assertEqual((v["buffer"], v["hog"], v["usb"], p["isolated"], p["affinity"]), ("300", "on", "", "2-3", {"lyrion": "0-1"}))
        self.assertEqual(self.on, {"eta-rx", "shairport-sync", "nqptp"})                    # the others stay on
        self.assertEqual(self.chip, (4005, 4))
        self.assertEqual(etamode.before_enable(next(x for x in EPS if x["id"] == "airplay"), EPS), [])
        etamode.tuned(EPS)                                                                  # again: remembers what was first
        self.assertEqual(etamode.switch("", EPS, lambda: None), [])
        self.assertEqual((audiosettings.read_values(self.eta)["buffer"], audiosettings.read_values(self.eta)["hog"]), ("20", "on"))
        self.assertEqual((perfsettings.read_settings(), self.chip), (before, (57, 1)))

    def test_smooth_keeps_a_bigger_buffer(self):
        self.status = {"buffer_ms": 400}
        etamode.switch("smooth", EPS, lambda: None)
        self.assertEqual(audiosettings.read_values(self.eta)["buffer"], "")
        etamode.switch("", EPS, lambda: None)
        self.status = {"buffer_ms": 10}                                                     # chosen in eta-tui
        etamode.switch("smooth", EPS, lambda: None)
        self.assertEqual(audiosettings.read_values(self.eta)["buffer"], "300")

    def test_leaving_the_smooth_of_an_older_version(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "buffer": "50"})
        etamode.SETTINGS.write_text('{"mode": "smooth", "paused": [], "eta": {"buffer": "20"}, "perf": {}, "eta_on": true}')
        etamode.switch("", EPS, lambda: None)
        self.assertEqual(audiosettings.read_values(self.eta)["buffer"], "20")

    def test_tips(self):
        self.port()
        for cycle, tip in ((500, True), (4000, False)):
            self.status = {"realtime": True, "buffer_ms": 300, "stream": {"cycle_us": cycle}}
            for mode in ("smooth", "pure"):
                etamode.switch(mode, EPS, lambda: None)
                self.assertEqual(any("Smooth in eta-tui" in c["text"] for c in etamode.checks(mode, EPS, self.status)), tip)
        self.assertIn("other players", etamode.checks("pure", EPS, self.status)[-1]["text"])      # the page adds to the last line
        for release, tip in (("6.18.50-v8-ode-rt", False), ("6.18.50-v8-ode-rt-hz1000", True)):
            with mock.patch.object(etamode.os, "uname", return_value=mock.Mock(release=release)):
                self.assertEqual(any("slower clock" in c["text"] for c in etamode.checks("pure", EPS, self.status)), tip)

    def test_fetching_packets(self):
        own = lambda: audiosettings.read_values(self.eta)["net_collect"]      # noqa: E731
        says = lambda mode, st: [(c["ok"], c["text"]) for c in etamode.checks(mode, EPS, st) if "packets itself" in c["text"]]   # noqa: E731
        dev = self.root / "sys/class/net/end0/device"
        dev.mkdir(parents=True)
        (dev / "driver").symlink_to("../../../../bus/platform/drivers/bcmgenet")
        hifi_is = lambda **k: mock.patch.object(hifi, "view", lambda: {"enabled": True, "held": False, **k})   # noqa: E731
        off = {"realtime": True, "net_collect": False}
        for mode in ("smooth", "pure"):
            etamode.switch(mode, EPS, lambda: None)
            self.assertEqual(own(), "later" if mode == "pure" else "")                            # Smooth: not measured with other players
            self.assertEqual(says(mode, {"realtime": True}), [])                                  # an older receiver
            self.assertEqual(says(mode, {"realtime": False, "net_collect": False}), [])           # busy mode's line says it
            for state, ok, text in (({}, True, "once Hi-Fi has closed"), ({"held": True}, False, "until the next restart"), ({"enabled": False}, False, "Hi-Fi is off")):
                with hifi_is(**state):
                    said = says(mode, off)
                self.assertEqual([(o, text in t) for o, t in said], [(ok, True)] if mode == "pure" else [])
        (dev / "driver").rename(dev / "genet")
        self.assertEqual(says("pure", off), [])                                                   # not the Pi 4's port: eta-config leaves it off
        (dev / "genet").rename(dev / "driver")
        etamode.switch("smooth", EPS, lambda: None)
        self.assertEqual(own(), "")
        etamode.switch("", EPS, lambda: None)
        self.assertEqual(own(), "")
        # a mode chosen before this existed: it isn't on, the page says where; leaving it keeps a choice made since
        etamode.SETTINGS.write_text('{"mode": "pure", "own": {"hog": "on"}, "eta": {"hog": ""}, "perf": {}, "eta_on": true}')
        self.assertIn("below", says("pure", off)[0][1])
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "net_collect": "later"})
        etamode.switch("", EPS, lambda: None)
        self.assertEqual(own(), "later")

    def test_from_one_to_the_other(self):
        self.port()
        start = (audiosettings.read_values(self.eta), perfsettings.read_settings(), set(self.on))
        for path in (("pure", "smooth", ""), ("smooth", "pure", ""), ("pure", "smooth", "pure", "")):
            for mode in path:
                self.assertEqual(etamode.switch(mode, EPS, lambda: None), [])
                self.assertEqual(self.on, {"eta-rx"} if mode == "pure" else start[2])
                self.assertEqual(audiosettings.read_values(self.eta)["usb"], "on" if mode == "pure" else "")
                self.assertEqual(self.chip, (4005, 4) if mode else (57, 1))
            self.assertEqual((audiosettings.read_values(self.eta), perfsettings.read_settings(), self.on), start)

    def test_leaving_pure_with_direct_usb_chosen(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "hog": "on", "usb": "on"})
        etamode.switch("pure", EPS, lambda: None)
        self.calls.clear()
        conf = self.root / "applied.conf"          # not the panel's eta-rx.conf
        conf.write_text("usb_direct = on\n")
        with mock.patch.object(eta_page, "CONF", conf):
            etamode.switch("", EPS, lambda: None)
        i = self.calls.index
        self.assertLess(i(("enable", "shairport-sync")), len(self.calls) - 1 - self.calls[::-1].index(("restart", "eta-rx")))
        self.assertLess(len(self.calls) - 1 - self.calls[::-1].index(("restart", "eta-rx")), i(("start", "shairport-sync")))   # through ALSA first

    def test_small_buffer_is_not_bundled(self):
        self.port()
        self.status = {"buffer_ms": 10}
        etamode.switch("pure", EPS, lambda: None)
        self.assertEqual(self.chip, (57, 1))
        self.status = {"buffer_ms": 1.5}                                                    # under 10 ms: a fraction
        self.assertEqual(etamode.buffer_ms({}), 1.5)
        etamode.tuned(EPS)
        self.assertEqual(self.chip, (57, 1))
        self.assertTrue(any(c["text"].startswith("The buffer is 1.5 ms") for c in etamode.checks("smooth", EPS, self.status) if not c["ok"]))
        self.status = {"buffer_ms": 50}
        etamode.tuned(EPS)
        self.assertEqual(self.chip, (4005, 4))
        self.status = {"buffer_ms": 10, "realtime": True, "dac": {"output": "usb"}}           # changed in eta-tui since
        self.assertTrue(any("needs 40 ms" in c["text"] for c in etamode.checks("pure", EPS, self.status) if not c["ok"]))

    def test_beta5_file(self):
        etamode.SETTINGS.write_text('{"on": true, "paused": ["airplay"], "eta": {"hog": ""}, "perf": {}, "eta_on": true}')
        self.assertEqual((etamode.read()["mode"], etamode.read()["paused"]), ("pure", ["airplay"]))
        for text in ('{"on": false}', "[]", "x", '{"mode": "odd"}'):
            etamode.SETTINGS.write_text(text)
            self.assertEqual(etamode.read(), {"mode": ""})

    def test_chip_without_it(self):
        self.port()
        self.chip = None
        etamode.switch("smooth", EPS, lambda: None)
        self.status = {"realtime": True, "buffer_ms": 50, "stream": {"cycle_us": 1000}}
        bad = [c["text"] for c in etamode.checks("smooth", EPS, self.status) if not c["ok"]]
        self.assertTrue(any("send cycle to 4 ms" in t for t in bad))
        self.status["stream"]["cycle_us"] = 4000
        self.assertFalse(any("send cycle" in c["text"] and not c["ok"] for c in etamode.checks("smooth", EPS, self.status)))

    def test_round_trip(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "buffer": "30", "mode": "sleep"})
        before = perfsettings.validate({"governor": "ondemand", "isolated": "3", "irq_core": "1", "affinity": {"airplay": "2"}}, [e["id"] for e in EPS])
        perfsettings.write(before)
        self.assertEqual(etamode.switch("pure", EPS, lambda: None), [])
        v, p = audiosettings.read_values(self.eta), perfsettings.read_settings()
        self.assertEqual((v["hog"], v["usb"], v["mode"], v["buffer"]), ("on", "on", "", "30"))      # the buffer is the user's
        self.assertEqual((p["governor"], p["isolated"], p["irq_core"], p["affinity"]), ("", "2-3", "", {}))
        self.assertEqual(self.on, {"eta-rx"})
        self.assertEqual(self.cmdline[-1]["isolated"], "2-3")
        self.assertIn(("prepare", "eta-rx"), self.calls)
        with self.assertRaises(SystemExit) as e:                                                   # no other player meanwhile
            etamode.before_enable(next(x for x in EPS if x["id"] == "airplay"), EPS)
        self.assertIn("Pure mode is on", str(e.exception))
        self.assertEqual(etamode.before_enable(self.eta, EPS), [])
        self.assertEqual(etamode.switch("pure", EPS, lambda: None), [])                               # twice changes nothing
        self.assertEqual(etamode.read()["paused"], ["airplay"])
        self.calls.clear()
        self.assertEqual(etamode.switch("", EPS, lambda: None), [])
        v = audiosettings.read_values(self.eta)
        self.assertEqual((v["hog"], v["usb"], v["mode"], v["buffer"]), ("", "", "sleep", "30"))
        self.assertEqual(perfsettings.read_settings(), before)
        self.assertEqual(self.on, {"eta-rx", "shairport-sync", "nqptp"})
        self.assertLess(self.calls.index(("restart", "eta-rx")), self.calls.index(("start", "shairport-sync")))   # ETA lets go of the DAC first
        self.assertEqual(etamode.read()["mode"], "")

    def test_changed_meanwhile(self):
        """What the user changed while Pure mode was on is theirs: it stays."""
        etamode.switch("pure", EPS, lambda: None)
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "mode": "busy"})
        perfsettings.write({**perfsettings.read_settings(), "governor": "powersave"})
        etamode.switch("", EPS, lambda: None)
        self.assertEqual(audiosettings.read_values(self.eta)["mode"], "busy")
        self.assertEqual((perfsettings.read_settings()["governor"], perfsettings.read_settings()["isolated"]), ("powersave", ""))

    def test_wifi(self):
        audiosettings.write(self.eta, {**audiosettings.read_values(self.eta), "interface": "wlan0"})
        with self.assertRaises(SystemExit):
            etamode.switch("pure", EPS, lambda: None)
        self.assertEqual(etamode.read()["mode"], "")
        self.assertEqual(self.on, {"eta-rx", "shairport-sync", "nqptp"})

    def test_confine(self):
        for pid, cmd in (("1", "init"), ("20", ""), ("30", "eta-rx"), ("40", "sshd")):
            (self.root / "proc" / pid / "task" / pid).mkdir(parents=True)
            (self.root / "proc" / pid / "cmdline").write_text(cmd)
        moved = {}
        with mock.patch.object(etamode.os, "sched_setaffinity", moved.__setitem__, create=True), \
                mock.patch.object(etamode.host, "service_pids", lambda s: {30}):
            etamode._write_state({"mode": "pure"})
            etamode.tuned(EPS)                                # cores not reserved yet: leave them be
            self.assertEqual(moved, {})
            f = self.root / "sys/devices/system/cpu/isolated"
            f.parent.mkdir(parents=True)
            f.write_text("2-3\n")
            etamode.tuned(EPS)
        self.assertEqual(moved, {1: {1}, 40: {1}})            # not the kernel thread, not ETA

    def test_checks(self):
        etamode.switch("pure", EPS, lambda: None)
        texts = lambda st: [c["text"] for c in etamode.checks("pure", EPS, st) if not c["ok"]]   # noqa: E731
        self.assertTrue(any("restart the Pi" in t for t in texts({})))
        for name, text in (("isolated", "2-3"), ("cpu0/cpufreq/scaling_governor", "performance")):
            f = self.root / "sys/devices/system/cpu" / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        self.assertEqual(texts({"realtime": True, "dac": {"output": "usb"}}), [])
        self.assertEqual(len(texts({"realtime": True, "dac": {"output": "alsa"}})), 1)
        self.assertIn("needs its busy mode", " ".join(texts({"realtime": False, "dac": {"output": "alsa"}})))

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
