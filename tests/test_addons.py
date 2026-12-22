"""Tests for web/addons.py (add-on modules) and the panel's add-on API.

    python -m unittest discover -s tests

Runs anywhere, Windows included: fcntl is stubbed, mounts, OpenRC and the network are
faked, and symlinks are recorded instead of made where the OS can't make them.
"""
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

WEB = Path(__file__).resolve().parent.parent / "web"
sys.path.insert(0, str(WEB))
if "fcntl" not in sys.modules:
    try:
        import fcntl  # noqa: F401
    except ImportError:   # Windows
        stub = types.ModuleType("fcntl")
        stub.LOCK_EX, stub.LOCK_NB, stub.LOCK_UN = 2, 4, 8
        stub.flock = lambda *a: None
        sys.modules["fcntl"] = stub

import addons   # noqa: E402
import updates  # noqa: E402

BOARD, VERSION = "rpi4", "v0.3.0"
SIG_OK = b"good-signature"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def catalog(entries: dict, base=VERSION, board=BOARD) -> bytes:
    return json.dumps({"format": 1, "board": board, "base": base, "date": "2026-12-20T00:00:00Z",
                       "addons": entries}).encode()


class Sandbox(unittest.TestCase):
    """A fake Pi in a temp dir: RAM, ODE_DATA, the root, endpoints.json, a release."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ode-addons-"))
        self.ram = self.tmp / "ram"
        self.data = self.ram / "data"
        self.root = self.tmp / "root"
        self.release = self.tmp / "release"
        for d in (self.ram, self.data, self.root / "etc" / "init.d", self.root / "usr" / "bin",
                  self.release):
            d.mkdir(parents=True)
        (self.root / "etc" / "passwd").write_text("root:x:0:0::/root:/bin/bash\n")
        (self.root / "etc" / "group").write_text("root:x:0:\naudio:x:18:ode\n")
        endpoints = [{"id": "eta", "name": "ETA", "desc": "", "services": ["eta-rx"]},
                     {"id": "airplay", "name": "AirPlay", "desc": "", "services": ["shairport-sync", "nqptp"]},
                     {"id": "roon", "name": "Roon", "desc": "", "services": ["roonbridge"]}]
        self.endpoints = self.tmp / "endpoints.json"
        self.endpoints.write_text(json.dumps(endpoints))
        self.links = {}          # path -> target: symlinks, recorded
        self.mounted = {}        # mountpoint -> module file
        self.patches = [
            mock.patch.object(addons, "RAM", self.ram),
            mock.patch.object(addons, "DATA", self.data),
            mock.patch.object(addons, "MOUNTS", self.ram / "addons"),
            mock.patch.object(addons, "RUN", self.tmp / "run"),
            mock.patch.object(addons, "ROOT", self.root),
            mock.patch.object(addons, "ENDPOINTS", self.endpoints),
            mock.patch.object(addons, "DataRW", self.fake_data_rw()),
            mock.patch.object(addons, "_mount", self.fake_mount),
            mock.patch.object(addons, "_link", self.fake_link),
            mock.patch.object(addons, "_unlink", self.fake_unlink),
            mock.patch.object(addons.os.path, "ismount", lambda p: str(Path(p)) in self.mounted),
            mock.patch.object(updates, "current", lambda: {
                "version": VERSION, "board": BOARD,
                "url": "https://github.com/etaaudio/open-design-endpoint-gentoo/releases/latest/download"}),
            mock.patch.object(updates, "verify_signature", lambda data, sig: sig == SIG_OK),
            mock.patch.object(updates, "_fetch", self.fake_fetch),
            mock.patch.object(updates, "PENDING", self.tmp / "update-pending.json"),
            mock.patch.object(addons.urllib.request, "urlopen", self.fake_urlopen),
        ]
        for p in self.patches:
            p.start()
        self.services = addons.Services(stop=mock.Mock(), disable=mock.Mock(), ldconfig=mock.Mock())
        self.published = {}      # version -> {id: module bytes}
        self.sig = SIG_OK
        self.fetched = []

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- fakes
    def fake_data_rw(self):
        data = self.data

        class FakeDataRW:
            def __init__(self, mp=None):
                pass

            def __enter__(self):
                return data

            def __exit__(self, *exc):
                return False
        return FakeDataRW

    def module_tree(self, addon_id: str) -> Path:
        """What a module holds once mounted: a fixture tree per id."""
        m = self.tmp / "modules" / addon_id
        if not m.exists():
            (m / "etc" / "init.d").mkdir(parents=True)
            (m / "usr" / "bin").mkdir(parents=True)
            (m / f"opt/{addon_id}/lib").mkdir(parents=True)
            (m / "var" / "lib" / addon_id).mkdir(parents=True)
            for svc in [s for e in json.loads(self.endpoints.read_text()) if e["id"] == addon_id
                        for s in e["services"]]:
                (m / "etc" / "init.d" / svc).write_text(f"#!/sbin/openrc-run\n# {svc}\n")
            (m / "usr" / "bin" / f"{addon_id}-player").write_text("binary")
            (m / f"opt/{addon_id}/lib/x.so").write_text("lib")
            (m / "etc" / "passwd").write_text(f"root:x:0:0::/root:/bin/bash\n{addon_id}:x:900:900::/var/lib/{addon_id}:/sbin/nologin\n")
            (m / "etc" / "group").write_text(f"root:x:0:\naudio:x:18:ode,{addon_id}\n{addon_id}:x:900:\n")
        return m

    def fake_mount(self, file, mp):
        mp = Path(mp)
        addon_id = mp.name
        self.mounted[str(mp)] = Path(file)
        if not mp.exists():
            import shutil
            shutil.copytree(self.module_tree(addon_id), mp)

    def fake_link(self, target, path, is_dir=False):
        self.links[str(Path(path))] = str(target)
        Path(path).write_text(f"-> {target}")    # a placeholder the walk can see

    def fake_unlink(self, path):
        if self.links.pop(str(Path(path)), None) is not None:
            Path(path).unlink()

    def publish(self, addon_id, body: bytes, version=VERSION):
        self.published.setdefault(version, {})[addon_id] = body

    def catalog_bytes(self, version):
        entries = {aid: {"url": f"https://example.invalid/{version}/ode-{BOARD}-addon-{aid}.sqfs",
                         "size": len(b), "sha256": sha(b), "packages": [f"media-sound/{aid}-1"]}
                   for aid, b in self.published.get(version, {}).items()}
        return catalog(entries, base=version)

    def fake_fetch(self, url, limit):
        self.fetched.append(url)
        version = url.split("/download/")[1].split("/")[0]
        if version not in self.published:
            err = OSError("404")
            err.code = 404
            raise err
        if url.endswith(".sig"):
            return self.sig
        return self.catalog_bytes(version)

    def fake_urlopen(self, req, timeout=None):
        url = req.full_url
        version, name = url.split("/")[-2], url.split("/")[-1]
        aid = name.split("-addon-")[1][:-len(".sqfs")]
        body = self.served.get(aid) if hasattr(self, "served") and aid in self.served \
            else self.published[version][aid]

        class Resp:
            def __init__(self):
                self.left = body

            def read(self, n):
                chunk, self.left = self.left[:n], self.left[n:]
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *e):
                return False
        return Resp()

    def store(self):
        return self.data / addons.STORE_NAME


class CatalogTests(Sandbox):
    def test_url_is_the_running_versions_release(self):
        self.assertEqual(addons.catalog_url("v0.3.0"),
                         "https://github.com/etaaudio/open-design-endpoint-gentoo/releases/download/"
                         "v0.3.0/ode-rpi4-addons.json")

    def test_url_override(self):
        with mock.patch.dict(os.environ, {"ODE_ADDONS_URL": "http://lan/x/"}):
            self.assertEqual(addons.catalog_url("v1.0.0"), "http://lan/x/ode-rpi4-addons.json")

    def test_good_catalog(self):
        b = b"module"
        m = addons.parse_catalog(catalog({"roon": {"url": "https://x/r.sqfs", "size": 6, "sha256": sha(b)}}),
                                 SIG_OK, VERSION, BOARD)
        self.assertIn("roon", m["addons"])

    def test_bad_signature_is_refused_first(self):
        with self.assertRaisesRegex(addons.AddonError, "signature"):
            addons.parse_catalog(b"not even json", b"forged", VERSION, BOARD)

    def test_other_board_or_version_refused(self):
        with self.assertRaisesRegex(addons.AddonError, "different board"):
            addons.parse_catalog(catalog({}, board="rpi5"), SIG_OK, VERSION, BOARD)
        with self.assertRaisesRegex(addons.AddonError, "v0.2.0"):
            addons.parse_catalog(catalog({}, base="v0.2.0"), SIG_OK, VERSION, BOARD)

    def test_incomplete_entries_refused(self):
        bad = [{"url": "http://x/a", "size": 1, "sha256": "0" * 64},       # not https
               {"url": "https://x/a", "size": 0, "sha256": "0" * 64},      # no size
               {"url": "https://x/a", "size": "1", "sha256": "0" * 64},
               {"url": "https://x/a", "size": 1, "sha256": "xyz"},
               {"url": "https://x/a", "size": 3 << 30, "sha256": "0" * 64}]
        for e in bad:
            with self.assertRaises(addons.AddonError, msg=e):
                addons.parse_catalog(catalog({"roon": e}), SIG_OK, VERSION, BOARD)
        with self.assertRaises(addons.AddonError):
            addons.parse_catalog(catalog({"../x": {"url": "https://x", "size": 1, "sha256": "0" * 64}}),
                                 SIG_OK, VERSION, BOARD)

    def test_unpublished_version_says_so(self):
        with self.assertRaisesRegex(addons.AddonError, "no add-ons are published"):
            addons.fetch_catalog("v9.9.9")

    def test_known_ids_leave_eta_out(self):
        self.assertEqual(addons.known_ids(), ["airplay", "roon"])


class RecordTests(Sandbox):
    def test_roundtrip_and_junk(self):
        recs = [{"id": "roon", "base": VERSION, "sha256": "a" * 64, "size": 5, "file": "roon-v0.3.0.sqfs"}]
        addons.write_records(self.store(), recs)
        with open(self.store() / "installed", "a") as f:
            f.write("bad line\nroon v1 " + "b" * 64 + " 5 ../escape.sqfs\n# comment\n")
        self.assertEqual(addons.read_records(self.store()), recs)

    def test_module_name_is_safe(self):
        self.assertEqual(addons.module_name("roon", "dev-abc/def"), "roon-dev-abc_def.sqfs")


class AccountTests(unittest.TestCase):
    def test_merge_adds_users_and_members(self):
        have = "root:x:0:\naudio:x:18:ode\n"
        new = "root:x:0:\naudio:x:18:ode,roon\nroon:x:900:\n"
        self.assertEqual(addons._merge_accounts(have, new, 3), "root:x:0:\naudio:x:18:ode,roon\nroon:x:900:\n")

    def test_merge_keeps_what_the_pi_has(self):
        have = "ode:CHANGED:1000:1000::/home/ode:/bin/bash\n"
        new = "ode:x:1000:1000::/home/ode:/bin/bash\nroon:x:900:900::/:/sbin/nologin\n"
        out = addons._merge_accounts(have, new, 0)
        self.assertIn("ode:CHANGED", out)
        self.assertIn("roon:x:900", out)


class DownloadTests(Sandbox):
    def test_checksum_mismatch_leaves_nothing(self):
        self.publish("roon", b"the real module")
        self.served = {"roon": b"a tampered one!"}           # same size, other bytes
        entry = json.loads(self.catalog_bytes(VERSION))["addons"]["roon"]
        with self.assertRaisesRegex(addons.AddonError, "checksum"):
            addons.download(entry, self.tmp / "roon.sqfs")
        self.assertEqual(list(self.tmp.glob("roon.sqfs*")), [])

    def test_too_large_is_cut_off(self):
        self.publish("roon", b"small")
        self.served = {"roon": b"much larger than the list says"}
        entry = json.loads(self.catalog_bytes(VERSION))["addons"]["roon"]
        with self.assertRaisesRegex(addons.AddonError, "larger"):
            addons.download(entry, self.tmp / "roon.sqfs")
        self.assertEqual(list(self.tmp.glob("roon.sqfs*")), [])


class InstallTests(Sandbox):
    def test_install_downloads_verifies_records_and_links(self):
        body = b"squashfs bytes for roon"
        self.publish("roon", body)
        persist = mock.Mock()
        addons.install("roon", self.services, persist)
        st = addons.get_status("roon")
        self.assertEqual(st["state"], "installed", st)
        recs = addons.read_records(self.store())
        self.assertEqual([(r["id"], r["base"], r["sha256"]) for r in recs], [("roon", VERSION, sha(body))])
        self.assertEqual((self.store() / recs[0]["file"]).read_bytes(), body)
        # live: the init script is a copy (a saved path), the binary and /opt are links
        self.assertTrue((self.root / "etc/init.d/roonbridge").is_file())
        self.assertIn(str(self.root / "usr/bin/roon-player"), self.links)
        self.assertIn(str(self.root / "opt"), self.links)          # a whole directory, linked
        self.assertTrue((self.root / "var/lib/roon").is_dir())
        # accounts merged, the base's lines kept
        self.assertIn("roon:x:900", (self.root / "etc/passwd").read_text())
        self.assertIn("audio:x:18:ode,roon", (self.root / "etc/group").read_text())
        self.services.ldconfig.assert_called_once()
        persist.assert_called_once()
        self.assertIn("/releases/download/v0.3.0/ode-rpi4-addons.json", self.fetched[0])

    def test_bad_signature_writes_nothing(self):
        self.publish("roon", b"module")
        self.sig = b"forged"
        addons.install("roon", self.services)
        st = addons.get_status("roon")
        self.assertEqual(st["state"], "failed")
        self.assertIn("signature", st["message"])
        self.assertFalse(self.store().exists() and any(self.store().iterdir()))
        self.assertFalse((self.root / "etc/init.d/roonbridge").exists())

    def test_checksum_mismatch_installs_nothing(self):
        self.publish("roon", b"the real module")
        self.served = {"roon": b"a tampered one!"}
        addons.install("roon", self.services)
        self.assertEqual(addons.get_status("roon")["state"], "failed")
        self.assertEqual(addons.read_records(self.store()), [])
        self.assertEqual([p.name for p in self.store().iterdir() if p.suffix != ""], [])
        self.assertFalse((self.root / "etc/init.d/roonbridge").exists())

    def test_not_published_for_this_version(self):
        self.publish("airplay", b"x")
        addons.install("roon", self.services)
        st = addons.get_status("roon")
        self.assertEqual(st["state"], "failed")
        self.assertIn("isn't published", st["message"])

    def test_eta_is_not_an_addon(self):
        addons.install("eta", self.services)
        self.assertEqual(addons.get_status("eta")["state"], "failed")

    def test_existing_files_are_not_touched(self):
        (self.root / "etc/init.d/roonbridge").write_text("the system's own")
        self.publish("roon", b"module")
        addons.install("roon", self.services)
        self.assertEqual((self.root / "etc/init.d/roonbridge").read_text(), "the system's own")

    def test_reinstall_reuses_a_good_file_and_redownloads_a_bad_one(self):
        body = b"module body"
        self.publish("roon", body)
        addons.install("roon", self.services)
        addons.remove("roon", self.services)
        addons.install("roon", self.services)
        f = self.store() / addons.read_records(self.store())[0]["file"]
        f.write_bytes(b"corrupt bod")                          # same size, bad sum
        self.mounted.clear()
        self.assertFalse(addons.file_ok(f, addons.read_records(self.store())[0]))
        addons.install("roon", self.services)
        self.assertEqual(f.read_bytes(), body)


class RemoveTests(Sandbox):
    def test_remove_live_install(self):
        self.publish("airplay", b"airplay module")
        addons.install("airplay", self.services)
        self.assertTrue((self.root / "etc/init.d/shairport-sync").exists())
        (self.root / "etc/init.d/nqptp").write_text("edited by the user")
        addons.remove("airplay", self.services)
        self.assertEqual(addons.get_status("airplay")["state"], "removed")
        stopped = [c.args[0] for c in self.services.stop.call_args_list]
        self.assertEqual(stopped, ["shairport-sync", "nqptp"])
        self.assertEqual([c.args[0] for c in self.services.disable.call_args_list], stopped)
        self.assertFalse((self.root / "etc/init.d/shairport-sync").exists())
        self.assertTrue((self.root / "etc/init.d/nqptp").exists())     # changed: kept
        self.assertFalse((self.root / "usr/bin/airplay-player").exists())
        self.assertFalse((self.root / "var/lib/airplay").exists())
        self.assertEqual(self.links, {})
        self.assertEqual(addons.read_records(self.store()), [])
        self.assertEqual(list(self.store().glob("*.sqfs")), [])
        self.assertEqual(addons.removed_ids(), set())

    def test_remove_stacked_at_boot_marks_it(self):
        body = b"roon module"
        addons.write_records(self.store(), [{"id": "roon", "base": VERSION, "sha256": sha(body),
                                             "size": len(body), "file": "roon-v0.3.0.sqfs"}])
        (self.store() / "roon-v0.3.0.sqfs").write_bytes(body)
        (self.ram / "addons").mkdir()
        (self.ram / "addons" / "stacked").write_text(f"roon {VERSION} {sha(body)}\n")
        addons.remove("roon", self.services)
        self.assertEqual(addons.removed_ids(), {"roon"})
        self.assertEqual(addons.read_records(self.store()), [])
        # installed again before the restart: its files never left
        self.publish("roon", body)
        addons.install("roon", self.services)
        self.assertEqual(addons.get_status("roon")["state"], "installed")
        self.assertEqual(addons.removed_ids(), set())
        self.assertEqual(self.mounted, {})                      # nothing mounted twice


class UpdateTests(Sandbox):
    def _installed_for(self, version, body):
        name = addons.module_name("roon", version)
        (self.store()).mkdir(parents=True, exist_ok=True)
        (self.store() / name).write_bytes(body)
        recs = addons.read_records(self.store())
        addons.write_records(self.store(), recs + [{"id": "roon", "base": version, "sha256": sha(body),
                                                     "size": len(body), "file": name}])

    def test_prefetch_gets_the_new_versions_modules(self):
        self._installed_for(VERSION, b"old roon")
        self.publish("roon", b"new roon", version="v0.4.0")
        self.assertEqual(addons.prefetch("v0.4.0"), ["roon"])
        bases = sorted(r["base"] for r in addons.read_records(self.store()))
        self.assertEqual(bases, ["v0.3.0", "v0.4.0"])
        self.assertEqual(addons.prefetch("v0.4.0"), [])          # nothing left to do

    def test_refresh_after_an_update_without_them(self):
        self._installed_for("v0.2.0", b"old roon")
        (self.ram / "addons").mkdir()
        (self.ram / "addons" / "stacked").write_text("")         # the initramfs left it out
        self.publish("roon", b"roon for v0.3.0")
        addons.refresh(self.services, tries=1, wait=0)
        self.assertEqual(addons.get_status("roon")["state"], "installed")
        recs = addons.read_records(self.store())
        self.assertEqual([r["base"] for r in recs], [VERSION])    # the old one is deleted
        self.assertEqual(sorted(p.name for p in self.store().glob("*.sqfs")), ["roon-v0.3.0.sqfs"])
        self.assertTrue((self.root / "etc/init.d/roonbridge").exists())

    def test_refresh_keeps_old_modules_while_an_update_is_pending(self):
        self._installed_for("v0.2.0", b"old roon")
        self._installed_for(VERSION, b"roon now")
        (self.ram / "addons").mkdir()
        (self.ram / "addons" / "stacked").write_text(f"roon {VERSION} {sha(b'roon now')}\n")
        updates.PENDING.write_text("{}")
        addons.refresh(self.services, tries=1, wait=0)
        self.assertEqual(len(addons.read_records(self.store())), 2)
        updates.PENDING.unlink()
        addons.refresh(self.services, tries=1, wait=0)
        self.assertEqual([r["base"] for r in addons.read_records(self.store())], [VERSION])
        self.assertEqual(self.fetched, [])                        # stacked already: no download

    def test_refresh_without_addons_does_nothing(self):
        addons.refresh(self.services, tries=1, wait=0)
        self.assertEqual(self.fetched, [])


class StatusTests(Sandbox):
    def test_stalled_job_reads_as_failed(self):
        addons.set_status("roon", "downloading", done=1, total=2)
        self.assertEqual(addons.get_status("roon")["state"], "downloading")
        data = json.loads((addons.RUN / "roon.json").read_text())
        data["time"] -= 3600
        (addons.RUN / "roon.json").write_text(json.dumps(data))
        self.assertEqual(addons.get_status("roon")["state"], "failed")


class ServerTests(Sandbox):
    """The panel's side: is_installed, the endpoint view and POST .../install|remove."""

    def setUp(self):
        super().setUp()
        import host
        import server
        self.server = server
        self.initd = self.tmp / "initd"
        self.initd.mkdir()
        (self.initd / "eta-rx").write_text("")
        self.calls = []
        self.p2 = [mock.patch.object(host, "INITD", self.initd),
                   mock.patch.object(host, "RUNLEVEL_DIR", self.tmp / "runlevel"),
                   mock.patch.object(host, "RC_STATE", self.tmp / "rc"),
                   mock.patch.object(server, "svcctl", self.fake_svcctl)]
        for p in self.p2:
            p.start()

    def tearDown(self):
        for p in reversed(self.p2):
            p.stop()
        super().tearDown()

    def fake_svcctl(self, *args, stdin=""):
        self.calls.append(args)
        addons.set_status(args[1], "starting")
        return True, "", ""

    def eps(self):
        return json.loads(self.endpoints.read_text())

    def test_view_marks_addons_and_keeps_eta_first(self):
        view = self.server.endpoint_view(self.eps())
        self.assertEqual(view[0]["id"], "eta")
        self.assertNotIn("addon", view[0])
        self.assertTrue(all(v.get("addon") for v in view[1:]))

    def test_removed_addon_reads_as_not_installed(self):
        (self.initd / "roonbridge").write_text("")
        roon = next(e for e in self.eps() if e["id"] == "roon")
        self.assertTrue(self.server.is_installed(roon))
        addons._mark_removed("roon", True)
        self.assertFalse(self.server.is_installed(roon))

    def test_http_install_and_remove(self):
        srv = self.server.DualStackServer(("::1", 0), self.server.Handler) \
            if self.server.socket.has_ipv6 else None
        if srv is None:
            self.skipTest("no IPv6")
        self.server.Handler.endpoints = self.eps()
        token = self.server.SESSIONS.create()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            def post(path):
                c = http.client.HTTPConnection("::1", srv.server_address[1], timeout=5)
                c.request("POST", path, body="{}", headers={
                    "Content-Type": "application/json", "X-Requested-With": "rpi-audio-web",
                    "Cookie": f"{self.server.COOKIE}={token}", "Host": "localhost"})
                r = c.getresponse()
                return r.status, json.loads(r.read() or b"{}")
            status, body = post("/api/endpoints/roon/install")
            self.assertEqual(status, 200, body)
            self.assertEqual(body["job"]["state"], "starting")
            self.assertEqual(self.calls, [("addon-install", "roon")])
            status, body = post("/api/endpoints/roon/install")      # already running
            self.assertEqual(status, 409)
            status, body = post("/api/endpoints/eta/install")
            self.assertEqual(status, 409)
            status, body = post("/api/endpoints/airplay/remove")    # not installed
            self.assertEqual(status, 409)
            status, body = post("/api/endpoints/nope/install")
            self.assertEqual(status, 404)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
