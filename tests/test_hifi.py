"""The Hi-Fi step of Smooth and Pure (web/features/hifi.py).
    python -m unittest discover -s tests"""
import io
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
import perfsettings
from features import eta, etamode, hifi


class HiFi(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = root = Path(d.name)
        self.mode, self.up, self.killed, self.started, self.busy = "pure", 40.0, [], [], {}
        self.on = {"rpi-audio-web", "sshd", "chronyd", "sysklogd", "eta-rx", "avahi-daemon", "dhcpcd"}
        (root / "proc").mkdir()

        def popen(cmd, **kw):
            pid = 100 + len(self.started)
            self.started.append(cmd)
            (root / f"proc/{pid}").mkdir()
            (root / f"proc/{pid}/cmdline").write_text("\0".join(str(c) for c in cmd))
            return types.SimpleNamespace(pid=pid)

        def kill(pid, sig):
            self.killed.append(pid)
            (root / f"proc/{pid}/cmdline").write_text("")

        def run(*cmd):
            self.assertEqual((cmd[0], cmd[1], cmd[3]), ("rc-service", "--nodeps", "stop"))
            self.on.discard(cmd[2])
            return 0
        self.given = []
        (root / "eta-rx.conf").write_text("interface = end0\n# net_collect = later\n")
        for p in (mock.patch.object(eta, "CONF", root / "eta-rx.conf"), mock.patch.object(hifi.shutil, "chown", lambda f, user: self.given.append((f.parent.name, f.name, user))),
                  mock.patch.object(hifi, "SETTINGS", root / "hifi.json"), mock.patch.object(hifi, "LAST", root / "last.json"),
                  mock.patch.object(hifi, "RUN", root / "run"), mock.patch.object(perfsettings, "PROC", root / "proc"),
                  mock.patch.object(etamode, "read", lambda: {"mode": self.mode}), mock.patch.object(hifi, "uptime", lambda: self.up),
                  mock.patch.object(hifi.subprocess, "Popen", popen), mock.patch.object(hifi.os, "kill", kill),
                  mock.patch.object(hifi.host, "installed", lambda s: s != "chronyd"), mock.patch.object(hifi.host, "started", lambda s: s in self.on),
                  mock.patch.object(hifi.host, "_run", run), mock.patch.object(hifi.updates, "status", lambda: self.busy),
                  mock.patch.object(hifi.addons, "known_ids", lambda: ["roon"]), mock.patch.object(hifi.addons, "get_status", lambda i: None)):
            p.start()
            self.addCleanup(p.stop)

    def send(self, what):
        with mock.patch.object(hifi.sys, "stdin", io.StringIO(json.dumps(what))):
            hifi._hifi([], lambda: None)

    def test_countdown(self):
        hifi.tuned([])
        self.assertEqual((len(self.started), hifi.view()["left"]), (1, 300))
        self.up += 100
        hifi.tuned([])                                      # settings saved meanwhile: the same countdown goes on
        self.assertEqual((len(self.started), hifi.view()["left"]), (1, 200))
        self.mode = "smooth"
        hifi.tuned([])                                      # another mode: from the start
        self.assertEqual((self.killed, len(self.started), hifi.view()["left"]), ([100], 2, 300))
        self.mode = ""
        hifi.tuned([])
        self.assertEqual((self.killed, hifi.view()["left"]), ([100, 101], None))

    def test_standard_never(self):
        self.mode = ""
        hifi.tuned([])
        self.assertEqual(self.started, [])

    def test_hold_and_off(self):
        hifi.tuned([])
        self.send({"hold": True})
        self.assertEqual((self.killed, hifi.view()["left"], hifi.view()["held"]), ([100], None, True))
        hifi.tuned([])
        self.assertEqual(len(self.started), 1)
        self.send({"hold": False})
        self.assertEqual((len(self.started), hifi.view()["left"]), (2, 300))
        self.send({"enabled": False})
        self.assertEqual((hifi.view()["enabled"], hifi.view()["left"]), (False, None))
        hifi.tuned([])
        self.assertEqual(len(self.started), 2)
        self.send({"enabled": True})
        self.assertEqual(hifi.view()["left"], 300)
        with self.assertRaises(SystemExit):
            self.send({"other": 1})

    def test_run(self):
        """Waits for the time and for an update, stops the right services in order, then measures and saves."""
        hifi.tuned([])
        t = json.loads((self.root / "run/timer.json").read_text())
        hifi._save(self.root / "run/timer.json", {**t, "pid": os.getpid()})
        slept, saved = [], []
        (self.root / "eta-rx.conf").write_text("interface = end0\nnet_collect = later\n")
        counts = iter(("      CPU0 CPU1\n 1: 100 50 GIC a\nErr: 0\nIPI0: 10 0 Resched\n", "      CPU0 CPU1\n 1: 700 50 GIC a\nErr: 0\nIPI0: 70 60 Resched\n"))
        self.busy = {"pending": {"version": "x"}}

        def sleep(s):
            slept.append(s)
            self.up += s
            if self.up > 400:
                self.busy = {}                              # the update is settled
        clock = iter((0.0, 60.0))
        read = perfsettings._read
        with mock.patch.object(hifi.time, "sleep", sleep), mock.patch.object(hifi.time, "monotonic", lambda: next(clock)), \
                mock.patch.object(hifi.signal, "signal"), mock.patch.object(eta, "status", lambda: {"state": "STREAMING", "net_collect": True, "stream": {"gaps": 0}}), \
                mock.patch.object(perfsettings, "_read", lambda p: next(counts) if p.name == "interrupts" else read(p)):
            hifi._run([], lambda: saved.append(1))
        self.assertGreater(self.up, 400)
        self.assertEqual(self.on, {"chronyd", "eta-rx", "avahi-daemon", "dhcpcd"})     # chronyd: not installed here
        self.assertEqual(json.loads((self.root / "run/timer.json").read_text())["stopped"], ["sshd", "rpi-audio-web", "sysklogd"])
        last = json.loads((self.root / "last.json").read_text())
        self.assertEqual((last["cores"], last["total"], last["playing"], last["gaps"], saved), ([11.0, 1.0], 12, True, 0, [1]))
        self.assertEqual((last["collecting"], len(self.given)), (True, 2))
        hifi.tuned([])                                      # quiet already: no second countdown
        self.assertEqual(len(self.started), 1)

    def test_eta_may_collect(self):
        conf, both = self.root / "eta-rx.conf", [("end0", "napi_defer_hard_irqs", "eta"), ("end0", "gro_flush_timeout", "eta")]
        self.on.discard("rpi-audio-web")
        for text, given in (("interface = end0\n# net_collect = later\n", []), ("interface = end0\nnet_collect = off\n", []),
                            ("net_collect = later\n", []), ("interface = end0\nnet_collect = later\n", both)):
            conf.write_text(text)
            hifi.collect()
            self.assertEqual(self.given, given)             # in this order: the second is eta-rx's sign to start
        self.on.add("rpi-audio-web")                        # the panel didn't stop
        self.given.clear()
        hifi.collect()
        self.assertEqual(self.given, [])
        with mock.patch.object(hifi.shutil, "chown", side_effect=LookupError):
            self.on.discard("rpi-audio-web")
            hifi.collect()                                  # no such user: Hi-Fi goes on

    def test_cancelled_while_waiting(self):
        hifi.tuned([])                                      # the timer names another process: this one ends without stopping anything
        with mock.patch.object(hifi.time, "sleep", lambda s: None):
            hifi._run([], lambda: self.fail("saved"))
        self.assertIn("rpi-audio-web", self.on)


if __name__ == "__main__":
    unittest.main()
