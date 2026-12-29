"""An update file for ETA Player: made as a release makes it (scripts/build.d/update-file.sh), then installed as on the
Pi (web/updates.py), with folders in place of the card. Needs Linux's openssl, tar and bash."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "web"))
import updates  # noqa: E402

BUILD = """set -euo pipefail
log() { :; }; die() { echo "$*" >&2; exit 1; }
HOOKS_release=()
eval "$(sed -n '/^file_json()/,/^}/p;/^sign_file()/,/^}/p' "$HERE/build.sh")"
. "$HERE/scripts/build.d/update-file.sh"
printf '{"format": 1, "board": "%s", "version": "%s", "files": {%s, %s}%s}' "$MANIFEST_BOARD" "$ODE_VERSION" \\
	"$(file_json root.sqfs "$OUT/ode-$BOARD-root.sqfs")" "$(file_json boot.tar "$OUT/ode-$BOARD-boot.tar")" "$KERNELS" > "$OUT/ode-$BOARD-update.json"
sign_file "$OUT/ode-$BOARD-update.json"
update_file
"""


class UpdateFile(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = t = Path(t.name)
        self.share = t / "root/usr/share/rpi-audio"
        for d in (self.share, t / "out", t / "BOOT/a", t / "ODE_SYSTEM/a", t / "run", t / "eta"):
            d.mkdir(parents=True)
        self.key = self.new_key("key")
        subprocess.run(["openssl", "pkey", "-in", t / "key", "-pubout", "-out", self.share / "update-key.pem"], check=True)
        for name, value in {"version": "v2.4.0", "board-id": "rpi4", "update-url": "https://example.test/releases/latest/download"}.items():
            (self.share / name).write_text(value)
        (t / "BOOT/config.txt").write_text("arm_64bit=1\nos_prefix=a/\n")
        self.system = os.urandom(3 << 20)
        self.restarts = []
        fakes = {"perfsettings": types.SimpleNamespace(new_cmdline=lambda c, s: c, read_settings=dict),
                 "features": types.SimpleNamespace(call=lambda *a: None)}
        for p in (mock.patch.multiple(updates, SHARE=self.share, KEY=self.share / "update-key.pem", RUN=t / "run", STATUS=t / "run/status.json",
                                      FILE=t / "eta/new", RAM=t / "ram", SETTINGS=t / "s", KERNEL=t / "kernel.json",
                                      Mounted=lambda label, *a: nullcontext(t / label), _restart=lambda p, m: self.restarts.append(p),
                                      _fetch=self.no_internet),
                  mock.patch("urllib.request.urlopen", self.no_internet), mock.patch.dict(sys.modules, fakes)):
            p.start()
            self.addCleanup(p.stop)

    def no_internet(self, *a, **k):
        raise OSError("no internet")

    def new_key(self, name):
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", self.t / name], check=True)
        return (self.t / name).read_text().strip()

    def make(self, version="v2.5.0", manifest_board="rpi4", key=None, kernels=""):
        out = self.t / "out"
        for f in out.iterdir():
            f.unlink()
        (out / "ode-rpi4-root.sqfs").write_bytes(self.system)
        with tarfile.open(out / "ode-rpi4-boot.tar", "w") as tar:
            for name, text in {"./a/cmdline.txt": b"console=tty1 ode.slot=a\n", "./a/kernel8.img": b"kernel", "./start4.elf": b"new firmware"}.items():
                i = tarfile.TarInfo(name)
                i.size = len(text)
                tar.addfile(i, io.BytesIO(text))
        r = subprocess.run(["bash", "-c", BUILD], capture_output=True, text=True, env={
            "PATH": os.environ["PATH"], "HERE": str(HERE), "OUT": str(out), "ROOT": str(self.t / "root"), "BOARD": "rpi4", "ODE_VERSION": version,
            "MANIFEST_BOARD": manifest_board, "RELEASES_URL": "https://example.test/releases", "UPDATE_SIGNING_KEY": key or self.key, "KERNELS": kernels})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.file = out / f"ode-rpi4-{version[1:]}.update"
        return self.file.read_bytes()

    def install(self, data):
        updates.FILE.unlink(missing_ok=True)
        updates.FILE.write_bytes(data)
        return updates.install(from_file=True)

    def untouched(self):
        return not self.restarts and not (self.t / "BOOT/b").exists() and not (self.t / "ODE_SYSTEM/b/root.sqfs").exists()

    def test_installs(self):
        data = self.make()
        self.assertEqual(self.install(data), 0, updates.STATUS.read_text())
        self.assertEqual((self.t / "ODE_SYSTEM/b/root.sqfs").read_bytes(), self.system)
        self.assertEqual((self.t / "BOOT/b/cmdline.txt").read_text(), "console=tty1 ode.slot=b\n")
        self.assertEqual((self.t / "BOOT/start4.elf").read_text(), "new firmware")
        self.assertIn("os_prefix=b/", (self.t / "BOOT/tryboot.txt").read_text())
        self.assertIn("os_prefix=a/", (self.t / "BOOT/config.txt").read_text())      # tried once first
        self.assertEqual([(p["version"], p["from"], p["slot"], p["tryboot"]) for p in self.restarts], [("v2.5.0", "v2.4.0", "b", True)])

    def test_etas_header(self):
        data = self.make("v2.5.0-beta.3")
        self.assertEqual(data[:8], b"ETAUPD\0\1")
        self.assertEqual([data[a:b].rstrip(b"\0") for a, b in ((8, 24), (24, 40), (40, 72))], [b"ode-os", b"rpi4", b"2.5.0-beta.3"])
        self.assertEqual(int.from_bytes(data[72:76], "little"), len(data) - 180)
        self.assertEqual(data[76:108], hashlib.sha256(data[180:]).digest())
        self.assertTrue(updates.verify_signature(data[:116], data[116:180]))

    def test_refused(self):
        good = self.make()
        self.assertEqual(self.install(good[:-(2 << 20)]), 8)                         # cut short
        self.assertTrue(self.untouched())
        self.assertEqual(self.install(good[:180] + b"not a tar" * 1000), 8)
        at = good.index(self.system[:64])
        self.assertEqual(self.install(good[:at] + b"x" + good[at + 1:]), 8)          # one byte of the system
        self.assertTrue(self.untouched())
        at = good.index(b'"version"')
        self.assertEqual(self.install(good[:at] + b'"Version"' + good[at + 9:]), 3)  # the manifest isn't the signed one
        self.assertEqual(self.install(self.make("v2.4.0")), 6)
        self.assertEqual(self.install(self.make("v2.4.0-beta.9")), 6)
        self.assertEqual(self.install(self.make(manifest_board="rpi5")), 5)
        self.assertTrue(self.untouched())

    def test_another_key(self):
        pub = (self.share / "update-key.pem").read_text()
        other = self.new_key("other")
        subprocess.run(["openssl", "pkey", "-in", self.t / "other", "-pubout", "-out", self.share / "update-key.pem"], check=True)
        data = self.make(key=other)
        (self.share / "update-key.pem").write_text(pub)
        self.assertEqual(self.install(data), 3)
        self.assertTrue(self.untouched())

    def test_a_link_is_not_followed(self):
        real = self.t / "elsewhere"
        real.write_bytes(self.make())
        updates.FILE.symlink_to(real)
        self.assertEqual(updates.install(from_file=True), 12)
        self.assertTrue(self.untouched())

    def test_another_kernel_without_internet(self):
        updates.KERNEL.write_text('{"kernel": "hz1000"}')
        k = ', "kernels": {"hz1000": {"url": "https://example.test/k", "size": 1, "sha256": "%s"}}' % ("0" * 64)
        self.assertEqual(self.install(self.make(kernels=k)), 0, updates.STATUS.read_text())
        self.assertEqual(self.restarts[0]["kernel"], "standard")
        self.assertFalse((self.t / "ODE_SYSTEM/b/modules.sqfs").exists())


if __name__ == "__main__":
    unittest.main()
