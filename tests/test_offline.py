"""Offline snapshots exercise only synthetic projects under a disposable root."""

import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import offline
from profiles import Profiles
from static_apps import static_config


def digest(data):
    return hashlib.sha256(data).hexdigest()


class OfflineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "published"
        self.entry = self.write("index.html", b"<body>hello</body>")
        self.css = self.write("assets/main.css", b"body{}")
        self.profiles = Profiles(self.base / "data")
        self.source = offline.OfflineSource(self.profiles)
        self.item = self.make_item(self.root)

    def write(self, name, data=b"example"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def make_item(self, path, key="ab" * 8, shared=True):
        return dict(id=key, kind="static", name="示例", shared=shared, port=18000,
                    config=static_config(str(path)))

    def rows(self):
        result = self.source.manifest(self.item, "nonce")
        return {row["path"]: row for row in result["files"]}

    def read(self, row):
        size, stream = self.source.stream(self.item, row["path"], row["sha256"])
        with stream:
            self.assertEqual(stream.tell(), 0)
            data = stream.read()
        self.assertEqual(size, len(data))
        self.assertEqual(size, row["size"])
        self.assertEqual(digest(data), row["sha256"])
        return data

    def test_manifest_contains_only_relative_public_files(self):
        self.item["config"]["spa"] = True
        self.write("empty.txt", b"")
        self.write("章节/一 二/index.html")
        self.write("assets/sound.mp3", bytes(range(256)))
        for name in ("private/note.txt", ".env", "qitai.json", "assets/QITAI.JSON", "src/index.html",
                     "assets/secrets.json", ".git/text.txt", "media/.cache/p.png", "main.py",
                     "settings.json", "index.html.br", "keys.json", "package.json"):
            self.write(name)
        snap = self.source.manifest(self.item, "first")
        self.assertEqual(snap, self.source.manifest(self.item, "first"))
        self.assertEqual({**snap, "nonce": "next"}, self.source.manifest(self.item, "next"))
        self.assertEqual({k: v for k, v in snap.items() if k != "files"},
                         dict(schema=1, name="示例", id=self.item["id"], port=18000, entry="index.html",
                              spa=True, links={}, nonce="first"))
        self.assertNotIn(str(self.base), json.dumps(snap, ensure_ascii=False))
        self.assertEqual([(row["path"], row["mime"]) for row in snap["files"]],
                         [("assets/main.css", "text/css"), ("assets/sound.mp3", "audio/mpeg"),
                          ("empty.txt", "text/plain"), ("index.html", "text/html"),
                          ("章节/一 二/index.html", "text/html")])
        for row in snap["files"]:
            self.assertEqual(self.read(row), (self.root / row["path"]).read_bytes())

    def test_direct_download_checks_authorization_and_exact_file(self):
        self.item["config"]["spa"] = True
        self.write("credentials.json")
        self.write("qitai.json")
        self.write("folder/index.html")
        (self.base / "outside.txt").write_bytes(b"example")
        for path in (None, 1, "", [], "..", "/index.html", "folder/", "folder", "../outside.txt",
                     "qitai.json", "credentials.json", "assets\\main.css", "assets/./main.css",
                     "index.html\0", "index.html:alternate", "a" * 4100, "route"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.source.stream(self.item, path, digest(b"example"))
        for value in (None, "", "bad", "a" * 65, digest(b"wrong")):
            with self.assertRaises(ValueError):
                self.source.stream(self.item, "index.html", value)
        for item in (dict(self.item, shared=False), dict(self.item, kind="service"),
                     dict(self.item, kind="link")):
            with self.assertRaises(ValueError):
                self.source.manifest(item, "nonce")
            with self.assertRaises(ValueError):
                self.source.stream(item, "index.html", digest(self.entry.read_bytes()))

    def test_no_linked_files_even_if_target_is_within_project(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "visible.txt").write_bytes(b"example")
        try:
            (self.root / "hard.txt").hardlink_to(outside / "visible.txt")
            (self.root / "linked.txt").symlink_to(outside / "visible.txt")
            (self.root / "dir").symlink_to(outside, target_is_directory=True)
            (self.root / "alias.css").symlink_to(self.css)
        except OSError:
            self.skipTest("This machine does not permit test links.")
        self.assertEqual(set(self.rows()), {"index.html", "assets/main.css"})
        for path in ("hard.txt", "linked.txt", "dir/visible.txt", "alias.css"):
            with self.assertRaises(ValueError):
                self.source.stream(self.item, path, digest(b"example"))

    def test_single_file_grant_and_related_projects(self):
        private = self.make_item(self.write("private.html"), key="cd" * 8, shared=False)
        guide = self.make_item(self.write("guide.html"), key="ef" * 8)
        self.item = self.make_item(self.write("单页.html"))
        self.profiles.sites[Path(self.item["config"]["path"])] = {"links": {
            "/private.html": private["config"]["path"], "/guide.html": guide["config"]["path"],
            "/../escape.html": guide["config"]["path"]}}
        snap = self.source.manifest(self.item, "nonce", [self.item, private, guide])
        self.assertEqual(snap["entry"], "单页.html")
        self.assertEqual([f["path"] for f in snap["files"]], ["单页.html"])
        self.assertEqual(snap["links"], {"guide.html": guide["id"]})
        self.assertEqual(self.source.manifest(self.item, "nonce")["links"], {})
        for path in ("index.html", "private.html", "guide.html"):
            with self.assertRaises(ValueError):
                self.source.stream(self.item, path, digest(b"example"))

    def test_profile_allowlist_and_adapter_changes(self):
        self.item["config"]["restricted"] = True
        with self.assertRaises(ValueError):
            self.rows()
        self.write("view.js", b"hello()")
        self.profiles.adapters.mkdir(parents=True)
        adapter = self.profiles.adapters / "touch.js"
        adapter.write_bytes(b"touch()")
        self.profiles.sites[self.entry] = {
            "allow": re.compile(r"index\.html|view\.js"),
            "mobile": {"view.js": "touch.js", "index.html": "touch.js"}}
        initial = self.rows()
        self.assertEqual(set(initial), {"index.html", "view.js"})
        self.assertEqual(self.read(initial["view.js"]), b"hello()\ntouch()")
        self.assertEqual(self.read(initial["index.html"]), b"<body>hello<script>touch()</script></body>")
        self.assertEqual(self.entry.read_bytes(), b"<body>hello</body>")
        with self.assertRaises(ValueError):
            self.source.stream(self.item, "assets/main.css", digest(self.css.read_bytes()))
        adapter.write_bytes(b"tap()")
        with self.assertRaises(ValueError):
            self.read(initial["view.js"])
        self.assertEqual(self.read(self.rows()["view.js"]), b"hello()\ntap()")
        self.profiles.sites.clear()
        with self.assertRaises(ValueError):
            self.read(initial["index.html"])

    def test_changed_removed_and_renamed_files(self):
        original = self.rows()
        self.css.write_bytes(b"html{}")
        renamed = self.entry.read_bytes()
        self.write("extra.html", renamed)
        updated = self.rows()
        self.assertEqual(original["index.html"], updated["index.html"])
        self.assertEqual(updated["extra.html"]["sha256"], original["index.html"]["sha256"])
        self.assertNotEqual(original["assets/main.css"]["sha256"], updated["assets/main.css"]["sha256"])
        with self.assertRaises(ValueError):
            self.read(original["assets/main.css"])
        self.css.unlink()
        self.assertNotIn("assets/main.css", self.rows())
        with self.assertRaises(ValueError):
            self.read(updated["assets/main.css"])
        self.entry.unlink()
        with self.assertRaises(ValueError):
            self.rows()

    def test_media_uses_bounded_stream_and_refreshes_cache(self):
        media = self.write("audio/a.mp3", b"a" * (1024**2 + 13))
        first = self.rows()["audio/a.mp3"]
        with patch.object(offline.hashlib, "sha256", side_effect=AssertionError("unexpected rehash")):
            size, stream = self.source.stream(self.item, "audio/a.mp3", first["sha256"])
            with stream:
                self.assertEqual(size, media.stat().st_size)
                self.assertEqual(stream.read(4), b"aaaa")
        media.write_bytes(b"b" * (1024**2 + 12))
        with self.assertRaises(ValueError):
            self.read(first)
        self.assertEqual(self.read(self.rows()["audio/a.mp3"]), media.read_bytes())

    def test_limits_fail_without_publishing_a_partial_snapshot(self):
        for limit in ("MAX_FILES", "MAX_TOTAL", "MAX_FILE", "MAX_MANIFEST"):
            with self.subTest(limit=limit), patch.object(offline, limit, 1), self.assertRaises(ValueError):
                self.rows()
        with patch.object(offline, "MAX_FILE", 1), self.assertRaises(ValueError):
            self.source.stream(self.item, "index.html", digest(self.entry.read_bytes()))


if __name__ == "__main__":
    unittest.main()
