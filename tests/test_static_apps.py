import gzip
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from yarl import URL

from static_apps import serve_static, static_config


class StaticAppsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "示例 网页"
        self.root.mkdir()
        self.home = self.root / "index.html"
        self.page = "<title> 课堂  &amp;\n 跟读 </title><script src='app.js'></script>"
        self.home.write_bytes(self.page.encode("utf-8"))
        (self.root / "app.js").write_text("throw Error('never execute')")
        self.config = static_config(str(self.root))

        async def project(request):
            return await serve_static(request, self.config)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", project)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def write(self, relative, data=b"example"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    async def test_registration(self):
        self.assertEqual(self.config, {
            "title": "课堂 & 跟读", "scope": "folder",
            "path": str(self.home), "root": str(self.root),
        })
        for invalid in ("", "index.html", self.root/"missing", self.root/"app.js",
                        self.write(".secret.txt"), self.write("unsafe.py"),
                        self.write("empty/readme.md").parent):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                static_config(str(invalid))
        self.assertEqual(static_config(str(self.write("旅行计划.PDF")))["title"], "旅行计划")

    async def test_single_file_only(self):
        self.config = static_config(str(self.home))
        self.assertEqual(self.config["scope"], "single")
        self.write("index.html.gz", gzip.compress(b"do not serve"))
        for url in ("/", "/index.html"):
            async with self.client.get(url, headers={"Accept-Encoding": "gzip"}) as resp:
                self.assertEqual(await resp.text(), self.page)
        async with self.client.get("/app.js") as resp:
            self.assertEqual(resp.status, 404)
        self.config = static_config(str(self.write("笔记.txt", "提纲".encode())))
        async with self.client.get("/") as resp:
            self.assertEqual(resp.content_type, "text/plain")
            self.assertEqual(await resp.text(), "提纲")
        async with self.client.post("/") as resp:
            self.assertEqual(resp.status, 405)

    async def test_browser_assets_and_nested_index(self):
        for name, mime in (
            ("app.js", "text/javascript"), ("assets/main.mjs", "text/javascript"),
            ("课程/第一 章.json", "application/json"), ("font.woff2", "font/woff2"),
            ("site.webmanifest", "application/manifest+json"), ("style.css", "text/css"),
        ):
            self.write(name)
            async with self.client.get("/" + name + "?v=2") as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.content_type, mime)
        self.write("第二章/index.html")
        async with self.client.get("/第二章?doc=3") as resp:
            self.assertEqual(resp.url.path, "/第二章/")
            self.assertEqual(resp.url.query["doc"], "3")
            self.assertEqual(await resp.read(), b"example")

    async def test_no_source_private_files_or_traversal_even_in_spa(self):
        self.config["spa"] = True
        for name in ("tools/script.js", "src/source.js", ".git/a.js", ".user.json",
                     "qitai.json", "assets/QITAI.JSON", "settings.json", "client.config.js", "package-lock.json", "keys.json",
                     "server.py", "node_modules/pkg/index.js", "app.js.map", "archive.zip"):
            self.write(name)
            async with self.client.get("/" + name) as resp:
                self.assertEqual(resp.status, 404, name)
        (self.root.parent / "outside.html").write_text("private")
        for path in ("/%2e%2e%2foutside.html", "/..%5Coutside.html",
                     "/%2Foutside.html", "/index.html%3Aalternate", "/%00"):
            async with self.client.get(URL(path, encoded=True)) as resp:
                self.assertEqual(resp.status, 404, path)

    async def test_symlink_escape(self):
        private = self.root.parent / "outside.html"
        private.write_text("private")
        try:
            (self.root / "linked.html").symlink_to(private)
        except OSError:
            self.skipTest("Creating symlinks requires permission on Windows.")
        async with self.client.get("/linked.html") as resp:
            self.assertEqual(resp.status, 404)

    async def test_spa_optional(self):
        async with self.client.get("/courses/1") as resp:
            self.assertEqual(resp.status, 404)
        self.config["spa"] = True
        async with self.client.get("/courses/1") as resp:
            self.assertEqual(await resp.text(), self.page)
        async with self.client.get("/courses/unknown.js") as resp:
            self.assertEqual(resp.status, 404)

    async def test_restricted_assets_and_media(self):
        import re
        self.config = static_config(str(self.root))
        self.config.update(restricted=True, allow=re.compile(
            r"index\.html|data/unit\d+\.(?:js|json)|data/manifest\.js|"
            r"data/charts/\d{2}\.js|[\w.-]+\.(?:css|svg)|audio/\d+\.mp3"
        ))
        for name in ("data/unit01.json", "data/unit01.js", "data/manifest.js",
                     "data/charts/01.js", "harbour.svg", "style.css"):
            self.write(name)
            async with self.client.get("/" + name) as resp:
                self.assertEqual(resp.status, 200)
        for name in ("other.html", "data/users.js", "data/charts/1.js",
                     "tools/script.js", "audio/test.mp3", "original-ui.zip"):
            self.write(name)
            async with self.client.get("/" + name) as resp:
                self.assertEqual(resp.status, 404, name)
        self.write("audio/01.mp3", b"0123456789")
        async with self.client.head("/audio/01.mp3") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers["Accept-Ranges"], "bytes")
            self.assertEqual(resp.content_type, "audio/mpeg")
            self.assertEqual(resp.content_length, 10)
            self.assertEqual(await resp.read(), b"")
        for header, status, content_range, body in (
            ("bytes=3-5", 206, "bytes 3-5/10", b"345"),
            ("bytes=-2", 206, "bytes 8-9/10", b"89"),
            ("bytes=20-", 416, "bytes */10", b""),
        ):
            async with self.client.get("/audio/01.mp3", headers={"Range": header}) as resp:
                self.assertEqual(resp.status, status)
                self.assertEqual(resp.headers["Content-Range"], content_range)
                self.assertEqual(await resp.read(), body)


if __name__ == "__main__":
    unittest.main()
