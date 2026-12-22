"""The live monitor shows the core of a program's busiest thread, and the ETA page offers
eta-tui only where it is installed.    python -m unittest discover -s tests"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
import perfsettings
import webterm


def stat(name, ticks, core):
    f = ["0"] * 40
    f[0], f[11], f[36] = "S", str(ticks), str(core)
    return f"1 ({name}) " + " ".join(f)


class Monitor(unittest.TestCase):
    def test_busiest_thread(self):
        with tempfile.TemporaryDirectory() as d:
            for tid, ticks, core in (("7", 3, 0), ("8", 900, 3), ("9", 20, 2)):
                p = Path(d, "7", "task", tid)
                p.mkdir(parents=True)
                (p / "stat").write_text(stat("eta rx) x", ticks, core))
            with mock.patch.object(perfsettings, "PROC", Path(d)):
                self.assertEqual(perfsettings._busy_core("7", 0), 3)
                self.assertEqual(perfsettings._busy_core("99", 1), 1)   # it has ended

    def test_eta_tui(self):
        from features import eta
        for have in (True, False):
            with mock.patch.object(webterm.shutil, "which", lambda n: "/usr/bin/" + n if have else None):
                item = {}
                eta.endpoint_view({"id": "eta"}, item)
                self.assertIs(item["terminal"], have)
        say = eta.timing
        self.assertEqual(say({}), "")
        self.assertIn("Busy mode", say({"realtime": True, "mode": "auto"}))
        self.assertIn("Reserve it under Performance", say({"realtime": False, "mode": "auto", "realtime_reason": "poll_cpu not isolated"}))
        self.assertIn("as chosen", say({"realtime": False, "mode": "sleep", "realtime_reason": ""}))
        self.assertIn("something new", say({"realtime": False, "mode": "auto", "realtime_reason": "something new"}))
        item = {}
        eta.endpoint_view({"id": "roon"}, item)
        self.assertEqual(item, {})


if __name__ == "__main__":
    unittest.main()
