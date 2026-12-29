"""Static compatibility warnings are advisory and must not expand file access."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import compatibility
from compatibility import inspect_static
from static_apps import static_config


class StaticCompatibility(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "网页"
        self.root.mkdir()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def page(self, html, **options):
        self.write("index.html", html)
        return static_config(str(self.root), **options)

    def opened(self, config):
        opened = []
        original = Path.open

        def record(path, *args, **kwargs):
            opened.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", record):
            inspect_static(config)
        return opened

    def test_inline_requests_are_classified_and_redacted(self):
        config = self.page("""
            <script>
            const API_BASE_URL = 'http://localhost:9876?key=PRIVATE';
            fetch('/api/weather?token=PRIVATE');
            axios.get('https://example.invalid/PRIVATE');
            new WebSocket('ws://[::1]:6789/PRIVATE');
            </script>""")
        with patch("socket.getaddrinfo", side_effect=AssertionError("no DNS")) as dns:
            hints = inspect_static(config)
            dns.assert_not_called()
        self.assertEqual(len(hints), 4)
        message = " ".join(hints)
        for word in ("localhost", "/api", "WebSocket", "外部"):
            self.assertIn(word, message)
        for word in ("PRIVATE", "9876", "example.invalid", "weather"):
            self.assertNotIn(word, message)

    def test_scripts_are_relative_to_document_and_modules_to_importer(self):
        self.write("start.htm", '<base href="./assets/"><script type="module" src="main.js?v=2"></script>')
        self.write("assets/main.js", 'import {url} from "./lib/data.mjs"; import("./lib/data.mjs?x");')
        self.write("assets/lib/data.mjs", """
            import "../main.js";
            fetch(`http://127.0.0.1:8080/path`);
            xhr.open("GET", "/api/items");
            new WebSocket(url);
        """)
        config = static_config(str(self.root), startPage="start.htm")
        self.assertEqual(len(self.opened(config)), 3)
        self.assertEqual(len(inspect_static(config)), 3)

    def test_html_assets_and_fixed_viewport(self):
        config = self.page("""
            <meta name="viewport" content="width=980, initial-scale=1">
            <link rel="stylesheet" href="//cdn.invalid/st.css">
            <script src="https://cdn.invalid/lib.js"></script>
            <img src="http://[::1]:8080/demo.jpg">""")
        self.assertEqual(self.opened(config), [self.root / "index.html"])
        hints = inspect_static(config)
        self.assertEqual(len(hints), 3)
        self.assertIn("视口", " ".join(hints))

    def test_static_content_and_example_code_get_no_new_warnings(self):
        self.write("main.js", """
            // fetch("http://localhost:8080/doc")
            /* axios.get('/api/example'); new WebSocket(url); */
            const docs = "fetch('https://example.invalid')";
            fetch('api/data.json'); fetch('./weather.json');
        """)
        config = self.page("""
            <meta name="viewport" content="width=device-width">
            <link rel="canonical" href="https://example.invalid">
            <a href="https://example.invalid">localhost 帮助</a>
            <script type="application/json">{"url":"http://localhost:7000"}</script>
            <script src="./main.js"></script>""")
        self.assertEqual(inspect_static(config), [])
        self.assertEqual(inspect_static(self.page("<title>无 viewport 的普通页面</title>")), [])

    def test_single_grant_does_not_inspect_siblings(self):
        self.write("local.js", "fetch('/api/info')")
        config = self.page('<script src="local.js"></script>')
        single = static_config(config["path"])
        self.assertEqual(self.opened(single), [self.root / "index.html"])
        self.assertEqual(inspect_static(single), [])
        self.assertIn("/api", "".join(inspect_static(config)))

    def test_exclusions_private_hidden_and_traversal(self):
        files = [".hidden/main.js", "src/app.js", "settings.js", "vendor/demo.js",
                 "assets/ignore.js", "../escape.js", "%2e%2e/escape.js", "file:///external.js"]
        for name in files[:6]:
            self.write(name, "new WebSocket(url)")
        html = "".join(f'<script src="{name}"></script>' for name in files)
        config = self.page(html, exclude=["VENDOR", "assets/ignore.js"])
        self.assertEqual(self.opened(config), [self.root / "index.html"])
        self.assertEqual(inspect_static(config), [])

    def test_hard_links_are_skipped(self):
        target = self.write("../other.js", "fetch('/api/info')")
        os.link(target, self.root / "app.js")
        config = self.page('<script src="/app.js"></script>')
        self.assertEqual(self.opened(config), [self.root / "index.html"])

    def test_linked_directory_is_skipped(self):
        target = self.write("../other/app.js", "fetch('/api/info')")
        try:
            (self.root / "assets").symlink_to(target.parent, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        config = self.page('<script src="assets/app.js"></script>')
        self.assertEqual(self.opened(config), [self.root / "index.html"])

    def test_bad_urls_or_disappearing_files_do_not_break_inspection(self):
        config = self.page("""
            <script src="http://[broken"></script><script src="/missing.js"></script>
            <script>fetch('/api/ok')</script>""")
        self.assertEqual(len(inspect_static(config)), 1)
        (self.root / "index.html").unlink()
        self.assertEqual(inspect_static(config), [])

    def test_sampling_is_bounded_and_deduplicated(self):
        html = ""
        for i in range(compatibility._MAX_SCRIPTS + 1):
            self.write(f"a{i}.js", (" " * compatibility._JS_BYTES if i == 0 else "")
                       + ("fetch('/api/late')" if i in (0, compatibility._MAX_SCRIPTS) else ""))
            html += f'<script src="a{i}.js"></script><script src="a{i}.js?v=2"></script>'
        config = self.page(html + " " * compatibility._HTML_BYTES + "<script>fetch('/api/late')</script>")
        self.assertEqual(len(set(self.opened(config))), compatibility._MAX_SCRIPTS + 1)
        self.assertEqual(inspect_static(config), [])
