"""Core settings that would starve something are refused (web/coreplan.py).
    python -m unittest discover -s tests"""
import json
import tempfile
import unittest
from pathlib import Path

import test_addons  # noqa: F401  (web/ on the path, fcntl stubbed on Windows)
import coreplan
import perfsettings


def perf(**k):
    return {**perfsettings.DEFAULTS, "affinity": {}, **k}


class CorePlan(unittest.TestCase):
    def ok(self, p, e, now=None):
        self.assertEqual(coreplan.problem(p, e, now), "")

    def no(self, words, p, e, now=None):
        self.assertIn(words, coreplan.problem(p, e, now, {"airplay": "AirPlay", "roon": "Roon"}))

    def test_fine(self):
        self.ok(perf(), {})
        self.ok(perf(isolated="3"), {})
        self.ok(perf(isolated="3"), {"mode": "busy"}, "3")
        self.ok(perf(isolated="2-3", affinity={"airplay": "0-1"}), {"mode": "busy"}, "2-3")
        self.ok(perf(isolated="3", affinity={"airplay": "3"}), {"mode": "sleep"})      # shares politely
        self.ok(perf(isolated="3", irq_core="3"), {"interface": "wlan0"})
        self.ok(perf(cores=2), {})                                                     # auto sleeps

    def test_busy_needs_its_core(self):
        self.no("Reserve core 3", perf(), {"mode": "busy"}, "")
        self.no("Reserve core 1", perf(isolated="3"), {"mode": "busy", "poll_cpu": "1"}, "3")
        self.no("Reserve core 3", perf(cores=2), {"mode": "busy"})                     # parked
        self.no("Restart the Pi first", perf(isolated="3"), {"mode": "busy"}, "")
        self.no("Wi-Fi", perf(isolated="3"), {"mode": "busy", "interface": "wlan0"}, "3")

    def test_nothing_else_on_it(self):
        for mode in ("", "busy"):       # Auto takes a reserved core too
            self.no("network interrupts there", perf(isolated="3"), {"mode": mode, "irq_cpu": "3"}, "3")
            self.no("interrupts there", perf(isolated="3", irq_core="3"), {"mode": mode}, "3")
            self.no("AirPlay and Roon would stop", perf(isolated="3", affinity={"airplay": "2-3", "roon": "3"}), {"mode": mode}, "3")

    def test_automatic_governor(self):
        auto = coreplan.auto_governor
        self.assertEqual(auto({"mode": ""}, "2-3"), "performance")
        self.assertEqual(auto({"mode": "busy", "poll_cpu": "2"}, "2-3\n"), "performance")
        self.assertEqual(auto({"mode": ""}, "\n"), "ondemand")            # nothing reserved
        self.assertEqual(auto({"mode": "auto", "poll_cpu": "1"}, "3"), "ondemand")   # another core is
        self.assertEqual(auto({"mode": "sleep"}, "3"), "ondemand")
        self.assertEqual(auto({"interface": "wlan0"}, "3"), "ondemand")

    def test_governor_applied(self):
        """A choice wins over automatic, and automatic writes what it is told to every core."""
        with tempfile.TemporaryDirectory() as d:
            old, files = (perfsettings.SYS, perfsettings.SETTINGS), []
            for i in range(4):
                f = Path(d, f"devices/system/cpu/cpu{i}/cpufreq/scaling_governor")
                f.parent.mkdir(parents=True)
                f.write_text("ondemand")
                files.append(f)
            rate = Path(d, "devices/system/cpu/cpufreq/ondemand/sampling_rate")
            rate.parent.mkdir(parents=True)
            rate.write_text("2000")
            perfsettings.SYS, perfsettings.SETTINGS = Path(d), Path(d, "performance.json")
            try:
                perfsettings.apply_all([], "performance")
                self.assertEqual(rate.read_text(), "20000")
                self.assertEqual({f.read_text() for f in files}, {"performance"})
                perfsettings.SETTINGS.write_text(json.dumps({"governor": "powersave"}))
                perfsettings.apply_all([], "performance")
                self.assertEqual({f.read_text() for f in files}, {"powersave"})
            finally:
                perfsettings.SYS, perfsettings.SETTINGS = old

    def test_every_combination_answers(self):
        """No combination the pages offer raises, and no accepted one shares ETA's busy core."""
        for iso, _ in perfsettings.ISOLATED:
            for cores in (1, 2, 3, 4):
                if not perfsettings.cpus(iso) < set(range(cores)) and iso:
                    continue
                for irq_core in ("", "0", "1", "2", "3"):
                    for aff in perfsettings.CORE_SETS:
                        for mode in ("", "busy", "sleep"):
                            for poll in ("", "1", "2", "3"):
                                for irq in ("", "0", "1", "2", "3"):
                                    p = perf(isolated=iso, cores=cores, irq_core=irq_core, affinity={"roon": aff} if aff else {})
                                    e = {"mode": mode, "poll_cpu": poll, "irq_cpu": irq}
                                    if coreplan.problem(p, e, iso):
                                        continue
                                    c = int(poll or 3)
                                    if mode == "sleep" or c not in perfsettings.cpus(iso):
                                        self.assertNotEqual(mode, "busy")
                                        continue
                                    self.assertNotIn(c, {int(irq or 2), int(irq_core or -1)} | perfsettings.cpus(aff))


if __name__ == "__main__":
    unittest.main()
