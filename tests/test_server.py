"""The page's server refuses a request body of an impossible length before reading it (web/server.py)."""
import io
import sys
import types
import unittest
from pathlib import Path

try:
    import fcntl  # noqa: F401
except ImportError:                       # not on Windows
    sys.modules["fcntl"] = types.ModuleType("fcntl")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
import server  # noqa: E402

Handler = next(c for c in vars(server).values() if isinstance(c, type) and "json_body" in vars(c))


class Body(unittest.TestCase):
    def body(self, length, sent=b'{"a": 1}'):
        self.rfile = io.BytesIO(sent)
        return Handler.json_body(types.SimpleNamespace(headers={"Content-Length": length}, rfile=self.rfile))

    def test_length(self):
        self.assertEqual(self.body("8"), {"a": 1})
        for bad in ("-1", "-4096", "4097", "x"):
            self.assertRaises(ValueError, self.body, bad)
            self.assertEqual(self.rfile.tell(), 0)      # nothing was read


if __name__ == "__main__":
    unittest.main()
