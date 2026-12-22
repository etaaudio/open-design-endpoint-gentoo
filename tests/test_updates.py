"""Update channels: which version a Pi is offered, betas on and off (web/updates.py)."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import fcntl  # noqa: F401
except ImportError:                       # not on Windows; only installing uses it
    sys.modules["fcntl"] = types.ModuleType("fcntl")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
import updates  # noqa: E402

LATEST = "https://example.test/releases/latest/download"
BETA = "https://example.test/releases/download/beta-channel"


def manifest(version):
    f = {"size": 1, "sha256": "0" * 64, "url": "https://example.test/f"}
    return json.dumps({"format": 1, "board": "rpi4", "version": version, "files": {"root.sqfs": f, "boot.tar": f}}).encode()


class Channels(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.published, self.signed, self.asked = {}, True, []
        for name, value in {"version": "v0.3.0", "board-id": "rpi4", "update-url": LATEST}.items():
            (self.tmp / name).write_text(value)
        for p in (mock.patch.object(updates, "SHARE", self.tmp), mock.patch.object(updates, "SETTINGS", self.tmp / "updates.json"),
                  mock.patch.object(updates, "_fetch", self.fetch),
                  mock.patch.object(updates, "verify_signature", lambda d, s: self.signed)):
            p.start()
            self.addCleanup(p.stop)

    def fetch(self, url, limit):
        self.asked.append(url)
        base = url.rsplit("/", 1)[0]
        if base not in self.published:
            raise OSError("404")
        return b"sig" if url.endswith(".sig") else manifest(self.published[base])

    def running(self, version):
        (self.tmp / "version").write_text(version)

    def offered(self):
        c = updates.check()
        return c.get("latest") if c.get("available") else c.get("error")

    def test_order(self):
        v = ["v0.2.9", "v0.3.0-beta.1", "v0.3.0-beta.2", "v0.3.0-beta.10", "v0.3.0", "v0.3.1-beta.1"]
        self.assertEqual(sorted(reversed(v), key=updates.parse_version), v)
        for bad in ("v0.3", "v0.3.0-rc.1", "v0.3.0-beta", "v0.3.0-beta.1;x", "dev-1"):
            self.assertIsNone(updates.parse_version(bad))

    def test_betas_stay_off_by_themselves(self):
        self.published = {LATEST: "v0.3.0", BETA: "v0.4.0-beta.1"}
        self.assertIsNone(self.offered())
        self.assertFalse(any("beta" in u for u in self.asked))     # it isn't even asked for

    def test_switch_on(self):
        self.published = {LATEST: "v0.3.0", BETA: "v0.4.0-beta.1"}
        self.assertEqual(updates.write_settings({"beta": True}), {"check": True, "beta": True})
        self.assertEqual(self.offered(), "v0.4.0-beta.1")

    def test_a_beta_gets_the_next_beta_then_the_release(self):
        self.running("v0.3.0-beta.1")
        self.published = {BETA: "v0.3.0-beta.2"}                   # no public release yet
        self.assertEqual(self.offered(), "v0.3.0-beta.2")
        self.running("v0.3.0-beta.2")
        self.assertIsNone(self.offered())
        self.published[LATEST] = "v0.3.0"
        self.assertEqual(self.offered(), "v0.3.0")

    def test_leaving_betas(self):
        self.running("v0.3.0-beta.1")
        updates.write_settings({"beta": False})
        self.published = {LATEST: "v0.2.0", BETA: "v0.3.0-beta.2"}
        self.assertIsNone(self.offered())                          # never back to an older version
        self.published[LATEST] = "v0.3.0"
        self.assertEqual(self.offered(), "v0.3.0")

    def test_unsigned_beta_is_refused(self):
        updates.write_settings({"beta": True})
        self.published, self.signed = {BETA: "v0.4.0-beta.1"}, False
        self.assertIn("reach the update server", self.offered())   # the first problem: no release
        self.published[LATEST] = "v0.4.0"
        self.assertIn("signature is not valid", self.offered())

    def test_settings_keep_each_other(self):
        updates.write_settings({"check": False})
        updates.write_settings({"beta": True})
        self.assertEqual(updates.read_settings(), {"check": False, "beta": True})
        for bad in ({}, {"beta": "yes"}, {"url": True}, []):
            self.assertRaises(updates.UpdateError, updates.write_settings, bad)


if __name__ == "__main__":
    unittest.main()
