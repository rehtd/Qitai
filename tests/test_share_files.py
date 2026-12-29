"""Exercise local visitor scopes, rechecks and streamed archives without a server."""

import copy
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from profiles import Profiles
import share_files
from static_apps import static_config


class ShareFilesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.site = self.base / "site"
        self.entry = self.write("index.html", b"<body>board</body>")
        self.css = self.write("assets/style.css", b"body{}")
        self.profiles = Profiles(self.base / ".state")
        self.source = share_files.ShareFiles(self.profiles)
        self.item = dict(kind="static", config=static_config(str(self.site)), shared=False)

    def write(self, relative, body=b"static"):
        path = self.site / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return path

    def grant(self):
        return frozenset(row["path"] for row in self.source.preview(self.item)["files"])

    def read(self, paths, url_path):
        size, mime, stream = self.source.open(self.item, paths, url_path)
        with stream:
            self.assertEqual(stream.tell(), 0)
            data = stream.read()
        self.assertEqual(len(data), size)
        return mime, data

    def zip(self, paths):
        output = io.BytesIO()
        for block in self.source.archive(self.item, paths, lambda: True):
            self.assertIsInstance(block, bytes)
            self.assertGreater(len(block), 0)
            self.assertLessEqual(len(block), 256 * 1024)
            output.write(block)
        return zipfile.ZipFile(output)

    def test_preview_is_private_by_default_and_independent_of_device_sharing(self):
        self.write("章节/一 二.txt", "正文".encode())
        self.write("empty.mp3", b"")
        denied = ("__qitai_sync.js", "__qitai_progress/index.html", "api/pair/index.html", "API/state.json", "android/file.html",
                  "_qitai/index.html", "__qitai_enter/index.html", ".git/log.txt",
                  ".env", "qitai.json", "assets/QITAI.JSON", "config/local.json",
                  "node_modules/pkg/index.html", "tools/script.js", "server.py", "x.zip",
                  "private/notes.txt", "private.txt", "cookies.json", "library.json",
                  "profiles.json", "visitors.json", "health/index.html", "settings.json", "passwd.txt", "client_secret.json",
                  "assets/key.json", "config.yml", "index.html.gz")
        for name in denied:
            self.write(name, b"DO NOT PUBLISH")
        before = copy.deepcopy(self.item)
        preview = self.source.preview(self.item)
        self.assertEqual(before, self.item)
        self.assertEqual(set(preview), {"files", "size"})
        self.assertNotIn(str(self.base), json.dumps(preview, ensure_ascii=False))
        visible = sorted(["index.html", "assets/style.css", "empty.mp3", "章节/一 二.txt"])
        files = [{"path": path, "size": (self.site / path).stat().st_size} for path in visible]
        self.assertEqual(preview["files"], files)
        self.assertEqual(preview["size"], sum(f["size"] for f in files))
        self.assertEqual(preview, self.source.preview(dict(self.item, shared=True)))
        with self.zip(self.grant()) as archive:
            self.assertEqual(archive.namelist(), visible)
            for member in visible:
                self.assertEqual(archive.read(member), (self.site / member).read_bytes())
        for path in denied:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.source.open(self.item, frozenset([path]), "/" + path)

    def test_single_and_imported_files_never_grant_a_directory(self):
        single = self.write("独立文件.pdf", b"%PDF-1.4")
        self.item["config"] = static_config(str(single))
        paths = self.grant()
        self.assertEqual(paths, {"独立文件.pdf"})
        self.assertEqual(self.read(paths, "/"), ("application/pdf", b"%PDF-1.4"))
        with self.assertRaises(ValueError):
            self.source.open(self.item, paths | {"index.html"}, "/index.html")
        import_dir = self.base / ".state" / "imports"
        import_dir.mkdir(parents=True)
        copy = import_dir / "123456.html"
        copy.write_bytes(b"imported")
        self.item["config"] = static_config(str(copy))
        with self.assertRaises(ValueError):
            self.source.preview(self.item)
        self.item["imported"] = True
        self.assertEqual(self.grant(), {"123456.html"})
        for name in ("password.txt", "keys.txt", "private.html"):
            self.item["config"] = static_config(str(self.write(name)))
            with self.assertRaises(ValueError):
                self.source.preview(self.item)

    def test_rejects_non_static_items_and_bad_routes(self):
        for kind in ("link", "service", "invalid"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.source.preview({"kind": kind})
        self.item["config"]["spa"] = True
        self.write("notes/index.html", b"nested")
        paths = self.grant()
        self.assertEqual(self.read(paths, "/notes/")[1], b"nested")
        self.assertEqual(self.read(paths, "/notes")[1], b"nested")
        self.assertEqual(self.read(paths, "/reports/weekly")[1], self.entry.read_bytes())
        for path in ("", None, "../index.html", "/../index.html", "//index.html", "/.state",
                     "/api", "/health", "/android/info", "/_qitai/password", "/__qitai_enter",
                     "/.git/HEAD", "/assets\\style.css", "/index.html:stream", "/index.html/",
                     "/x\0", "/settings", "/private/readme", "/missing.js", "/assets/style.css/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.source.open(self.item, paths, path)
        with self.assertRaises(ValueError):
            self.source.open(self.item, frozenset(), "/")
        with self.assertRaises(ValueError):
            self.source.open(self.item, frozenset(), "/reports/weekly")

    def test_additions_wait_for_review_but_same_path_edits_are_live(self):
        self.item["config"]["spa"] = True
        original = self.grant()
        self.css.write_bytes(b"body{display:grid}")
        self.write("draft.html")
        self.write("new/index.html")
        self.write("draft")
        self.assertEqual(self.read(original, "/assets/style.css")[1], self.css.read_bytes())
        for path in ("/draft.html", "/new", "/new/", "/new/index.html", "/draft"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.source.open(self.item, original, path)
        with self.zip(original) as archive:
            self.assertEqual(set(archive.namelist()), original)
            self.assertEqual(archive.read("assets/style.css"), self.css.read_bytes())
        self.assertIn("draft.html", self.grant())
        self.css.unlink()
        with self.assertRaises(ValueError):
            self.source.open(self.item, original, "/assets/style.css")
        with self.assertRaises(ValueError):
            self.zip(original)

    def test_allowlist_adapters_and_no_sibling_grants(self):
        self.write("public.js", b"board()")
        self.write("related.html", b"sibling")
        self.item["config"]["restricted"] = True
        self.profiles.adapters.mkdir(parents=True)
        script = self.profiles.adapters / "touch.js"
        script.write_bytes(b"touch()")
        self.profiles.sites[self.entry] = {
            "allow": re.compile(r"index\.html|public\.js|related\.html"),
            "links": {"/related.html": str(self.base / "elsewhere" / "index.html")},
            "mobile": {"public.js": "touch.js", "index.html": "touch.js"},
        }
        paths = self.grant()
        self.assertEqual(paths, {"index.html", "public.js"})
        self.assertEqual(self.read(paths, "/public.js")[1], b"board()\ntouch()")
        expected = b"<body>board<script>touch()</script></body>"
        self.assertEqual(self.read(paths, "/")[1], expected)
        with self.zip(paths) as archive:
            self.assertEqual(archive.read("index.html"), expected)
            self.assertEqual(archive.read("public.js"), b"board()\ntouch()")
        script.write_bytes(b"updated()")
        self.assertEqual(self.read(paths, "/public.js")[1], b"board()\nupdated()")
        self.assertEqual(self.entry.read_bytes(), b"<body>board</body>")
        self.profiles.sites.clear()
        with self.assertRaises(ValueError):
            self.source.open(self.item, paths, "/")
        with self.assertRaises(ValueError):
            self.zip(paths)

    def test_replaced_files_and_parent_links_are_rechecked(self):
        paths = self.grant()
        outside = self.base / "outside"
        outside.mkdir()
        private = outside / "style.css"
        private.write_bytes(b"private")
        try:
            self.css.unlink()
            self.css.hardlink_to(private)
        except OSError:
            self.skipTest("This machine does not permit hard links.")
        self.assertNotIn("assets/style.css", self.grant())
        with self.assertRaises(ValueError):
            self.source.open(self.item, paths, "/assets/style.css")
        self.css.unlink()
        self.css.parent.rmdir()
        try:
            self.css.parent.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("This machine does not permit directory links.")
        self.assertNotIn("assets/style.css", self.grant())
        with self.assertRaises(ValueError):
            self.source.open(self.item, paths, "/assets/style.css")
        with self.assertRaises(ValueError):
            self.zip(paths)

    def test_seekable_media_and_streaming_zip64(self):
        media = bytes(range(256)) * 3000
        self.write("clip.mp3", media)
        paths = self.grant()
        size, mime, stream = self.source.open(self.item, paths, "/clip.mp3")
        with stream:
            self.assertEqual((size, mime), (len(media), "audio/mpeg"))
            stream.seek(345678)
            self.assertEqual(stream.read(8), media[345678:345686])
        # Exercise ZIP64 without writing a multi-gigabyte test file.
        with patch.object(zipfile, "ZIP64_LIMIT", 4096), self.zip(paths) as archive:
            self.assertEqual(archive.getinfo("clip.mp3").extract_version, 45)
            self.assertEqual(archive.read("clip.mp3"), media)
            self.assertIsNone(archive.testzip())

    def test_archive_closes_current_stream_on_revoke_or_disconnect(self):
        paths = self.grant()
        for disconnect in (True, False):
            with self.subTest(disconnect=disconnect):
                active = True
                stream = io.BytesIO(b"sample")
                with patch.object(self.source, "open", return_value=(6, "text/html", stream)):
                    result = self.source.archive(self.item, paths, lambda: active)
                    self.assertTrue(next(result).startswith(b"PK"))
                    self.assertFalse(stream.closed)
                    if disconnect:
                        result.close()
                    else:
                        active = False
                        with self.assertRaises(ValueError):
                            next(result)
                    self.assertTrue(stream.closed)
        for malformed in (frozenset(), {"../out.txt"}, {"/file.txt"}, {"x.txt", "X.txt"}):
            with self.subTest(paths=malformed), self.assertRaises(ValueError):
                self.zip(malformed)

    def test_limits_and_invalid_entry_fail_closed(self):
        for limit in ("MAX_FILES", "MAX_TOTAL", "MAX_MANIFEST"):
            with self.subTest(limit=limit), patch.object(share_files, limit, 1), self.assertRaises(ValueError):
                self.source.preview(self.item)
        self.entry.unlink()
        with self.assertRaises(ValueError):
            self.source.preview(self.item)


if __name__ == "__main__":
    unittest.main()
