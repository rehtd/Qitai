import json
import tempfile
import unittest
from pathlib import Path

from manifest import load_manifest


class ManifestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "Demo"
        self.root.mkdir()
        self.path = self.root / "qitai.json"

    def load(self, runtime, **extra):
        self.path.write_text(json.dumps(dict(runtime=runtime, **extra)), encoding="utf-8-sig")
        return load_manifest(self.path)

    def test_static_directory_and_editor_metadata(self):
        folder = self.root / "dist"
        folder.mkdir()
        (folder / "index.html").write_text("<title>示例</title>", encoding="utf-8")
        for entry in ["dist", "dist/index.html", r".\dist\index.html"]:
            with self.subTest(entry=entry):
                item = self.load({"type": "static", "entry": entry, "spa": True},
                                 name="示例", version="1.2.0", description="我的工具",
                                 category="工具", icon="code", color="blue")
                self.assertEqual(item, {
                    "kind": "static", "path": str(folder), "spa": True, "shared": False,
                    "name": "示例", "version": "1.2.0", "desc": "我的工具", "group": "工具",
                    "icon": "code", "color": "blue", "manifest": str(self.path),
                })

    def test_root_and_single_document(self):
        (self.root / "index.html").touch()
        self.assertEqual(self.load({"type": "static"})["path"], str(self.root))
        pdf = self.root / "Guide.pdf"
        pdf.touch()
        item = self.load({"type": "static", "entry": "Guide.pdf"})
        self.assertEqual(item["path"], str(pdf))
        self.assertFalse(item["spa"])
        self.assertEqual(item["version"], "")
        self.assertEqual(item["name"], "Demo")
        with self.assertRaises(ValueError):
            self.load({"type": "static", "entry": "Guide.pdf", "spa": True})

    def test_local_service_never_executes_or_grants_trust(self):
        for kind, filename in [("node", "app.cjs"), ("python", "app.py"), ("streamlit", "app.py")]:
            with self.subTest(kind=kind):
                script = self.root / filename
                script.write_text("raise RuntimeError('unexpected execution')", encoding="utf-8")
                item = self.load({"type": kind, "entry": filename, "port": 8400, "trusted": True},
                                 trusted=True, shared=True, command="ignored", pin=True)
                self.assertEqual(item["kind"], "service")
                self.assertEqual(item["runtime"], kind)
                self.assertEqual(item["url"], "http://127.0.0.1:8400")
                self.assertEqual(item["script"], str(script.resolve()))
                self.assertFalse(item["shared"])
                self.assertFalse(set(item) & {"command", "trusted", "pin", "config", "id"})
        item = self.load({"type": "python", "entry": "app.py", "url": "http://localhost:9100/"})
        self.assertEqual(item["url"], "http://localhost:9100")

    def test_link_only_allows_web_addresses(self):
        url = "https://example.org/demo?view=grid"
        item = self.load({"type": "link", "url": url})
        self.assertEqual(item["url"], url)
        self.assertEqual(item["kind"], "link")
        self.assertFalse(item["shared"])
        for value in ["javascript:alert(1)", "file:///tmp/file", "//example.org", "https://me@example.org/",
                      "http://localhost:8000", "https://example.org:90000", "https://example.org/a\nb"]:
            with self.subTest(url=value), self.assertRaises(ValueError):
                self.load({"type": "link", "url": value})

    def test_missing_remote_absolute_and_traversal_are_rejected(self):
        (self.root / "index.html").touch()
        (self.root.parent / "outside.html").touch()
        (self.root / ".hidden.html").touch()
        for entry in ["../outside.html", r"..\outside.html", "sub/../../outside.html",
                      str(self.root / "index.html"), "C:/index.html", "C:index.html", "//host/page",
                      r"\\host\page", r"\\?\C:\page", "https://example.org/", "file:///index.html",
                      ".hidden.html", "index.html:secret", "missing.html", "index.html\0", ""]:
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                self.load({"type": "static", "entry": entry})

    def test_invalid_service_or_field(self):
        (self.root / "app.py").touch()
        service = {"type": "python", "entry": "app.py", "port": 8300}
        for changes in [{"entry": "missing.py"}, {"type": "node"}, {"type": "shell"},
                        {"url": "http://localhost:8301"}, {"url": "http://example.org:8300"},
                        {"port": "8300"}, {"port": 1}, {"port": 65536}, {"port": None}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.load({**service, **changes})
        for extra in [{"color": "none"}, {"name": 5}, {"name": "\ud800"}, {"version": 1},
                      {"category": "x" * 21}, {"icon": "../image"}, {"description": "line\nbreak"}]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.load(service, **extra)

    def test_invalid_unreadable_or_oversized_json(self):
        with self.assertRaises(ValueError):
            load_manifest(self.path)
        (self.root / "index.html").touch()
        for content in [b"{", b"[]", b'{"runtime":[]}', b"\xff", b"[" * 5000,
                        b'{"runtime":{"type":"static"},"name":"a","name":"b"}',
                        b'{"runtime":{"type":"static"}}' + b" " * 65536]:
            self.path.write_bytes(content)
            with self.assertRaises(ValueError):
                load_manifest(self.path)

    def test_no_links_in_manifest_or_entry_chain(self):
        hidden = self.root.parent / "Other"
        hidden.mkdir()
        other = hidden / "index.html"
        other.touch()
        try:
            (self.root / "dist").symlink_to(hidden, target_is_directory=True)
            (self.root / "index.html").symlink_to(other)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        for entry in ["dist", "dist/index.html", ".", "index.html"]:
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                self.load({"type": "static", "entry": entry})
        (hidden / "qitai.json").symlink_to(self.path)
        with self.assertRaises(ValueError):
            load_manifest(hidden / "qitai.json")


if __name__ == "__main__":
    unittest.main()
