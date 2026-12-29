"""A fresh user's dashboard, service and private assets. No personal profiles or external requests."""
import io
import json
import socket
import tempfile
import unittest
import zipfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import unused_port

from library import Library, describe
from manifest import load_manifest
from offline import OfflineSource
from share_files import ShareFiles
from static_apps import _locate, _OPTIONAL_TYPES


class PortableProjects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "工作区 Ω"
        self.out = self.root / "wwwroot"
        self.out.mkdir(parents=True)
        self.entry = self.out / "Board 首页.htm"
        self.entry.write_text("<title>Weather</title>", encoding="utf-8")
        self.manifest = self.root / "qitai.json"
        self.lib = Library(self.root / ".state")
        self.offline = OfflineSource(self.lib.profiles)
        self.visitors = ShareFiles(self.lib.profiles)
        self.config = dict(kind="static", path=str(self.out), startPage=self.entry.name, shared=True)

    def preview(self, **runtime):
        self.manifest.write_text(json.dumps({"runtime": runtime}), "utf-8")
        return load_manifest(self.manifest)

    def put(self, path):
        p = self.out / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(path.encode())
        return p

    def files(self, item):
        offline = self.offline.manifest(item, "0" * 32)
        files = {f["path"]: f for f in offline["files"]}
        guest = {f["path"] for f in self.visitors.preview(item)["files"]}
        self.assertEqual(set(files), guest)
        self.assertEqual(offline["entry"], Path(item["config"]["path"]).name)
        return files

    def test_custom_home_discovery_save_and_reopen(self):
        self.put("main.js")
        preview = self.preview(type="static", entry="wwwroot", startPage=self.entry.name, spa=True,
                               assetTypes=["glb", "bin"], exclude=["drafts"])
        self.lib.state["roots"] = [str(self.root)]
        self.assertFalse(preview["shared"])
        self.assertEqual(self.lib.suggestions(), [preview])
        item = self.lib.build(preview, True)
        self.lib.replace(item)
        second = Library(self.root / ".state")
        self.assertEqual(second.suggestions(), [])
        saved = second.find(item["id"])
        self.assertEqual(_locate("/", saved["config"]), self.entry)
        self.assertEqual(_locate("/v1.2/view", saved["config"]), self.entry)
        self.assertEqual(second.build({"name": "rename"}, True, saved)["config"], saved["config"])
        self.assertEqual(saved["config"]["assetTypes"], ["bin", "glb"])
        self.assertEqual(saved["config"]["exclude"], ["drafts"])

    def test_opt_in_types_all_delivery_modes(self):
        for ext in _OPTIONAL_TYPES:
            self.put("assets/demo" + ext)
        item = self.lib.build(self.config, True)
        self.assertEqual(set(self.files(item)), {self.entry.name})
        with self.assertRaises(web.HTTPNotFound):
            _locate("/assets/demo.bin", item["config"])
        item = self.lib.build(dict(assetTypes=[k[1:] for k in _OPTIONAL_TYPES]), True, item)
        files = self.files(item)
        for ext, mime in _OPTIONAL_TYPES.items():
            rel = "assets/demo" + ext
            self.assertEqual(_locate("/" + rel, item["config"]), self.out / rel)
            self.assertEqual(files[rel]["mime"], mime)
            _, content_type, stream = self.visitors.open(item, files, "/" + rel)
            with stream:
                self.assertEqual(content_type, mime)
                self.assertEqual(stream.read(), rel.encode())
            _, stream = self.offline.stream(item, rel, files[rel]["sha256"])
            with stream:
                self.assertEqual(stream.read(), rel.encode())
        with zipfile.ZipFile(io.BytesIO(b"".join(self.visitors.archive(item, files, lambda: True)))) as archive:
            self.assertEqual(set(archive.namelist()), set(files))
            self.assertIsNone(archive.testzip())

    def test_exclusions_are_consistent_and_do_not_match_sibling_prefixes(self):
        denied = ("Drafts/notes.html", "Drafts/index.html", "data/raw.csv", "docs/index.html",
                  "data/credentials.csv", "private/model.bin", "qitai.json", ".env", "app.py")
        for name in (*denied, "draftshop/page.htm", "data/published.csv"):
            self.put(name)
        item = self.lib.build(dict(self.config, assetTypes=["csv", "bin"], spa=True,
                                   exclude=["drafts", "data/raw.csv", "docs/index.html"]), True)
        files = self.files(item)
        self.assertEqual(set(files), {self.entry.name, "draftshop/page.htm", "data/published.csv"})
        for name in (*denied, "Drafts/", "docs/"):
            with self.subTest(name=name), self.assertRaises(web.HTTPNotFound):
                _locate("/" + name, item["config"])
            with self.assertRaises(ValueError):
                self.visitors.open(item, {*files, name}, "/" + name)
        # A changed rule also applies to the very next download request.
        edited = self.lib.build(dict(exclude=["data"]), True, item)
        with self.assertRaises(ValueError):
            self.offline.stream(edited, "data/published.csv", files["data/published.csv"]["sha256"])

    def test_permissions_stay_on_owner_side(self):
        self.put("sample.csv")
        item = self.lib.build(dict(self.config, exclude=["sample.csv"]), True)
        edited = self.lib.build(dict(startPage="another.html", assetTypes=["csv"], exclude=[],
                                     projectPort=unused_port(), name="mobile"), False, item)
        self.assertEqual(edited["config"], item["config"])
        self.assertEqual(edited["port"], item["port"])
        self.assertFalse({"config", "projectPort", "exclude", "source"} & describe(edited, False).keys())
        single = self.lib.build(dict(kind="static", path=str(self.entry)), True)
        self.assertEqual(set(self.files(single)), {self.entry.name})
        for extra in ({"startPage": self.entry.name}, {"assetTypes": ["csv"]}, {"exclude": ["demo"]}):
            with self.assertRaises(ValueError):
                self.lib.build(extra, True, single)

    def test_invalid_directory_rules_fail_before_save(self):
        for name in ("index.html", "file.txt", "config.html", "dir/test.html", "dir/x.html"):
            self.put(name)
        for key, bad in {
            "startPage": ["../demo.html", "dir/x.html", "dir\\x.html", ".hidden.html", "file.txt",
                          "config.html", "/file.html", "missing.html", "bad\0.html", 1],
            "assetTypes": [["py"], ["*"], [1], ".csv", None, ["csv", "map"]],
            "exclude": ["example", None, [""], ["../"], ["a/*"], ["/a"], ["a\\b"], ["x/"],
                        ["index.html"], ["x"] * 65, [2]],
        }.items():
            for value in bad:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.preview(type="static", entry="wwwroot", **{key: value})

    def test_guest_router_version_and_user_paths(self):
        item = self.lib.build(dict(self.config, spa=True), True)
        files = self.files(item)
        for path in ("/user/123", "/v1.2/view", "/项目/列表"):
            _, _, stream = self.visitors.open(item, files, path)
            with stream:
                self.assertEqual(stream.read(), self.entry.read_bytes())
        for path in ("/unknown.js", "/private/info", "/api/state", "/.git/head", "/v1.2/keys.json"):
            with self.assertRaises(ValueError):
                self.visitors.open(item, files, path)

    def test_service_manifest_without_script_or_trust(self):
        item = self.preview(type="service", port=8181, trusted=True)
        self.assertEqual(item["url"], "http://127.0.0.1:8181")
        self.assertFalse(item["shared"])
        self.assertNotIn("script", item)
        self.assertNotIn("trusted", item)
        self.assertNotIn("script", self.lib.build(item, True)["config"])
        self.assertEqual(self.preview(type="service", url="http://[::1]:9000/")["url"], "http://[::1]:9000")
        for invalid in ({"entry": "tool.py"}, {"script": "a"}, {"url": "http://example.org:8181"},
                        {"url": "http://localhost:8200"}, {"url": "http://localhost:8181/path"}):
            with self.assertRaises(ValueError):
                self.preview(type="service", port=8181, **invalid)

    def test_port_occupied_only_on_phone_interface(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.2", 0))
            listener.listen(1)
            busy = listener.getsockname()[1]
            self.lib.state["address"] = "127.0.0.2"
            with self.assertRaisesRegex(ValueError, "端口"):
                self.lib.build(dict(self.config, projectPort=busy), True)
            if busy < 64990:
                self.lib.state["nextPort"] = busy
                self.assertGreater(self.lib.build(self.config, True)["port"], busy)
            self.lib.state["address"] = ""
            origin = self.lib.build(dict(self.config, projectPort=busy), True)
            self.lib.state["address"] = "127.0.0.2"
            self.assertEqual(self.lib.build({"name": "new"}, True, origin)["port"], busy)

    def test_occupied_and_manual_ports(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            busy = listener.getsockname()[1]
            self.lib.state["nextPort"] = busy if busy < 64990 else 18701
            self.lib.visitor_ports.add(19987)
            for invalid in (busy, 8787, 19987, True, 0, 65536, "8123"):
                with self.subTest(port=invalid), self.assertRaises(ValueError):
                    self.lib.build(dict(self.config, projectPort=invalid), True)
            item = self.lib.build(self.config, True)
            self.assertNotEqual(item["port"], busy)
            self.lib.replace(item)
            with self.assertRaises(ValueError):
                self.lib.build(dict(kind="static", path=str(self.entry), projectPort=item["port"]), True)
            wanted = unused_port()
            edited = self.lib.build({"projectPort": wanted}, True, item)
            self.assertEqual(edited["port"], wanted)
            self.assertEqual(self.lib.build({"name": "new"}, True, edited)["port"], wanted)
            with self.assertRaises(ValueError):
                self.lib.build(dict(kind="service", url="http://localhost:5198", projectPort=5198), True)
