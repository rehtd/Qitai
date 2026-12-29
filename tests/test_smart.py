"""Desktop project suggestions must be read-only until an owner confirms them."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from library import Library
from smart import Smart, inspect_source


class SmartIntake(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "项目集合"
        self.root.mkdir()
        self.lib = Library(base / ".state", self.root)
        self.hub = SimpleNamespace(lib=self.lib, state=self.lib.state, lock=asyncio.Lock(),
                                   unmount=AsyncMock(), visitors=SimpleNamespace(invalidate=AsyncMock()))
        self.smart = Smart(self.hub)

    def file(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, "utf-8")
        return path

    async def call(self, action, **data):
        return await self.smart.handle("smart/" + action, data)

    def test_address_inference(self):
        for raw in ("localhost:8200", "127.0.0.1:8200/", "[::1]:8200", "http://localhost:8200"):
            with self.subTest(raw=raw):
                self.assertEqual(inspect_source(raw)[0]["kind"], "service")
        link = inspect_source("https://example.invalid/page")[0]
        self.assertEqual((link["kind"], link["name"], link["shared"]), ("link", "example.invalid", False))
        for invalid in ("https://me:password@example.com", "localhost:80", "http://localhost:5000/path",
                        "relative.txt", "file://server/share", str(self.root / ".state")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                inspect_source(invalid)

    async def test_port_only_no_script_no_scan_no_permission(self):
        with patch("smart.listening", new_callable=AsyncMock) as probe:
            result = await self.call("inspect", value=" 5173 ")
            item = result["rows"][0]
            self.assertTrue(item["canCheckPort"])
            self.assertEqual(item["url"], "http://127.0.0.1:5173")
            self.assertFalse(item["shared"] or item["bulk"])
            self.assertFalse({"script", "runtime", "trusted", "path"} & item.keys())
            self.assertFalse(self.lib.state["items"])
            probe.assert_not_called()
            saved = self.lib.build(item, True)
            self.assertEqual(saved["config"], {"target": 5173, "url": item["url"]})
            self.assertNotEqual(saved["port"], 5173)
            self.lib.replace(saved)
            same = (await self.call("inspect", value="localhost:5173"))["rows"][0]
            self.assertEqual(saved["id"], same["existing"]["id"])
            for value in (str(self.lib.port), str(saved["port"])):
                with self.assertRaisesRegex(ValueError, "栖台使用"):
                    await self.call("inspect", value=value)
            probe.assert_not_called()
            with self.assertRaises(ValueError):
                self.lib.build(dict(kind="service", url="5174"), False)

    async def test_check_is_limited_to_one_requested_loopback_port(self):
        self.lib.visitor_ports.add(19666)
        with patch("smart.listening", new_callable=AsyncMock) as probe:
            for value in ("80", "-1", "0", "05173", "65536", "8"*4096, "19666", str(self.lib.port),
                          "http://example.invalid:2024", "https://localhost:8443", "http://localhost:8000/x",
                          "http://127.0.0.1:5173@host.invalid", "file://test"):
                with self.subTest(value=value[:38]), self.assertRaises(ValueError):
                    await self.call("check-port", url=value)
            probe.assert_not_called()
            probe.return_value = False
            self.assertFalse((await self.call("check-port", url="1024"))["listening"])
            probe.assert_awaited_once_with(1024, "127.0.0.1")
            probe.reset_mock()
            probe.return_value = True
            self.assertTrue((await self.call("check-port", url="[::1]:65535"))["listening"])
            probe.assert_awaited_once_with(65535, "::1")
            self.assertFalse(self.lib.state["items"])

    async def test_docker_mapping_only_selects_one_explicit_host_port(self):
        for source, expect in [("7077", "127.0.0.1:7077"), ("8088:80", "127.0.0.1:8088"),
                               ("0.0.0.0:3033->3000/tcp", "127.0.0.1:3033"),
                               ("127.0.0.1:8444:443", "127.0.0.1:8444"), ("[::]:8300->80/tcp", "[::1]:8300")]:
            with self.subTest(source=source), patch("smart.listening") as listen, \
                    patch("subprocess.Popen", side_effect=AssertionError("unexpected process")):
                row, = (await self.call("inspect", value=source, template="docker"))["rows"]
                self.assertEqual(row["url"], "http://" + expect)
                self.assertFalse(row["shared"] or row["bulk"])
                self.assertTrue(row["canCheckPort"])
                self.assertFalse({"trusted", "script", "environment", "path"} & row.keys())
                listen.assert_not_called()
        for source in ("192.168.2.6:8088:80", "8088:80/udp", "8088:80,8089:81", "0:80", "80:8080",
                       "8088:0", "8088:65536", "09000:80", f"{self.lib.port}:80", "8080-8088:80"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                await self.call("inspect", value=source, template="docker")
        with self.assertRaisesRegex(ValueError, "模板"):
            await self.call("inspect", value="8088", template="compose --up")
        self.assertEqual(self.lib.state["items"], [])

    async def test_templates_filter_mixed_build_and_check_without_trust(self):
        folder = self.file("suite/dist/index.html", "<title>Local preview</title>").parent.parent
        self.file("suite/package.json", '{"scripts":{"start":"node server.js"},"dependencies":{"unused-fixture":"1"}}')
        self.file("suite/server.js", "throw Error('must never run');")
        self.file("suite/main.py", "from fastapi import FastAPI\napi = FastAPI()\nraise SystemExit(42)")
        self.file("suite/requirements.txt", "qitai-missing-fixture==1\n")
        with patch("subprocess.Popen", side_effect=AssertionError("no commands")), patch("smart.listening") as probe:
            async def choose(template):
                row, = (await self.call("inspect", value=str(folder), template=template))["rows"]
                return row
            spa = await choose("spa")
            self.assertTrue(spa["spa"])
            self.assertFalse((await choose("static")).get("spa", False))
            py = await choose("python")
            self.assertEqual(py["runtime"], "fastapi")
            self.assertIn("qitai-missing-fixture==1", py["environment"]["missing"])
            node = await choose("node")
            self.assertEqual(node["runtime"], "node")
            self.assertIn("unused-fixture", node["environment"]["missing"])
            for row in (py, node):
                self.assertEqual(row["environment"]["level"], "warn")
                self.assertFalse(row["shared"] or row.get("trusted"))
                with self.assertRaisesRegex(ValueError, "信任"):
                    self.lib.build(row, True)
            probe.assert_not_called()
        self.assertEqual(self.lib.state["items"], [])
        self.assertFalse((folder / ".venv").exists())
        self.assertFalse((folder / "node_modules").exists())

    async def test_templates_keep_manifest_and_direct_url_boundaries(self):
        self.file("declared/index.html", "<title>App</title>")
        f = self.file("declared/qitai.json", '{"runtime":{"type":"static","entry":".","spa":false}}')
        row, = (await self.call("inspect", value=str(f.parent), template="spa"))["rows"]
        self.assertFalse(row["spa"])
        with self.assertRaises(ValueError):
            await self.call("inspect", value=str(f), template="python")
        for name, source in (("port", "https://example.invalid/"), ("link", "http://127.0.0.1:8080")):
            with self.assertRaises(ValueError):
                await self.call("inspect", value=source, template=name)
        row, = (await self.call("inspect", value="https://example.invalid/", template="link"))["rows"]
        self.assertEqual(row["kind"], "link")

    def test_hints_reach_intake_and_static_issues_exclude_batch(self):
        app = self.file("server/package.json", '{"dependencies":{"next":"test"}}')
        with self.assertRaisesRegex(ValueError, "Next.js"):
            inspect_source(str(app.parent))
        source = self.file("cmd/main.py", "import argparse\nraise SystemExit(8)")
        with self.assertRaisesRegex(ValueError, "命令行"):
            inspect_source(str(source))
        script = self.file("web/main.py", "import argparse\nHTTPServer(('127.0.0.1', 9000), None)")
        self.assertEqual(inspect_source(str(script))[0]["runtime"], "python")
        self.file("site/index.html", '<script src="./app.js"></script>')
        js = self.file("site/app.js", 'fetch("http://localhost:8000/api?token=test-only")')
        result = inspect_source(str(js.parent))[0]
        self.assertIn("localhost", " ".join(result["warnings"]))
        self.assertNotIn("test-only", str(result))
        self.assertFalse(result["bulk"])

    def test_protected_asset_guidance_omits_query_and_fragment(self):
        page = self.file("dist/index.html",
                         '<script src="/config.js#local-only"></script>'
                         '<img src="assets/db-image.png?sample=private">')
        self.file("dist/config.js", "window.example = {}")
        folder = inspect_source(str(page.parent))[0]
        warnings = " ".join(folder["warnings"])
        self.assertIn("受保护", warnings)
        self.assertIn("展示端口", warnings)
        self.assertNotIn("local-only", warnings)
        self.assertNotIn("private", warnings)
        self.assertFalse(folder["bulk"])

    async def test_directory_or_single_scope(self):
        html = self.file("board/main.htm", '<title>数据看板</title><script src="./main.js?v=1"></script>')
        self.file("board/main.js", "void 0")
        rows = (await self.call("inspect", value=f'"{html}"'))["rows"]
        self.assertEqual([row["path"] for row in rows], [str(html.parent), str(html)])
        self.assertEqual(rows[0]["startPage"], "main.htm")
        self.assertIn("单个网页", rows[-1]["warnings"][0])
        self.assertEqual((rows[0]["icon"], rows[0]["group"]), ("chart", "数据分析"))
        self.assertFalse(any(row["shared"] for row in rows))
        self.assertEqual(self.lib.state["items"], [])
        folder = inspect_source(str(html.parent))
        self.assertEqual(len(folder), 1)
        self.assertFalse(folder[0]["warnings"])

    def test_mixed_service_and_build_never_executes(self):
        page = self.file("app/dist/index.html", "<title>Courses</title>")
        self.file("app/package.json", '{"devDependencies":{"vite":"6"}}')
        script = self.file("app/main.py", "raise SystemExit(9)\napp=FastAPI()")
        rows = inspect_source(str(script.parent))
        self.assertEqual(rows[0]["path"], str(page.parent))
        self.assertEqual({r["runtime"] for r in rows if r["kind"] == "service"}, {"fastapi", "vite"})
        self.assertTrue(all(not r["bulk"] for r in rows if r["kind"] == "service"))
        self.assertTrue(all(not r.get("trusted") for r in rows))
        self.assertEqual(inspect_source(str(script))[0]["runtime"], "fastapi")
        self.assertEqual(inspect_source(str(script.parent / "package.json"))[0]["runtime"], "vite")

    def test_unavailable_or_external_dependencies(self):
        entry = self.file("page/index.html", '<img src="https://example.invalid/a.png">'
                          '<img src="../outside.png"><script src="assets/city.geojson"></script>')
        self.file("outside.png", "hidden")
        self.file("page/assets/city.geojson", "{}")
        row = inspect_source(str(entry.parent))[0]
        self.assertFalse(row["bulk"])
        self.assertIn("geojson", " ".join(row["warnings"]))
        self.assertIn("外部资源", " ".join(row["warnings"]))
        self.assertNotIn("assetTypes", row)

    def test_manifest_wins_over_inference_and_never_self_authorizes(self):
        self.file("course/index.html", "<title>Private</title>")
        p = self.file("course/qitai.json", json.dumps(dict(name="Study", category="My group",
                      runtime={"type": "static"}, shared=True, icon="book", color="orange")))
        self.assertEqual(inspect_source(str(p)), inspect_source(str(p.parent)))
        row, = inspect_source(str(p.parent))
        self.assertEqual((row["name"], row["group"], row["color"], row["shared"]),
                         ("Study", "My group", "orange", False))
        p.write_text("{}", "utf8")
        with self.assertRaises(ValueError):
            inspect_source(str(p.parent))

    async def test_authorized_scan_ignore_watch_and_batch(self):
        self.file("site-a/index.html", "<title>A</title>")
        self.file("site-b/index.html", "<title>B</title>")
        self.file("private/index.html", "<title>Hidden</title>")
        self.file("tool/app.py", "from flask import Flask\napp=Flask(__name__)")
        self.lib.state["roots"].append(str(self.root / "site-a"))
        self.assertFalse((await self.call("status"))["watch"])
        await self.call("watch", enabled=True)
        self.assertTrue(Library(self.lib.path.parent).state["watchRoots"])
        rows = (await self.call("scan"))["rows"]
        self.assertEqual(len(rows), 3)
        self.assertFalse(self.lib.state["items"])
        keys = [r["key"] for r in rows if r["bulk"]]
        self.assertEqual(len(keys), 2)
        with self.assertRaises(ValueError):
            await self.call("batch", keys=[r["key"] for r in rows])
        self.assertFalse(self.lib.state["items"])
        await self.call("ignore", keys=keys)
        self.assertEqual(len((await self.call("scan"))["rows"]), 1)
        await self.call("reset")
        self.assertEqual(len((await self.call("scan"))["rows"]), 3)
        self.assertEqual(await self.call("batch", keys=keys), {"count": 2})
        items = Library(self.lib.path.parent).state["items"]
        self.assertEqual({it["name"] for it in items}, {"A", "B"})
        self.assertEqual(len({it["port"] for it in items}), 2)
        self.assertFalse(any(it["shared"] for it in items))
        with self.assertRaises(ValueError):
            await self.call("batch", keys=keys)
        self.assertEqual(len((await self.call("scan"))["rows"]), 1)

    async def test_stale_and_failed_batch_cannot_leave_partial_entries(self):
        self.file("site-a/index.html", "<title>A</title>")
        second = self.file("site-b/index.html", "<title>B</title>")
        keys = [r["key"] for r in (await self.call("scan"))["rows"]]
        before = self.lib.path.read_bytes()
        port = self.lib.state["nextPort"]
        with patch.object(self.lib, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            await self.call("batch", keys=keys)
        second.write_text("<title>Edited B</title>", "utf8")
        for invalid in (keys, keys[:1] * 2, [], [42]):
            with self.assertRaises(ValueError):
                await self.call("batch", keys=invalid)
        self.assertEqual(self.lib.state["items"], [])
        self.assertEqual(self.lib.state["nextPort"], port)
        self.assertEqual(self.lib.path.read_bytes(), before)

    async def test_same_entry_is_detected_and_relocated_manifest_preserved(self):
        entry = self.file("site/public/index.html", "<title>Example</title>")
        manifest = self.file("site/qitai.json", json.dumps({
            "name": "Portal", "version": "r2", "runtime": {"type": "static", "entry": "public"}
        }))
        old = self.lib.build(inspect_source(str(manifest))[0], True)
        self.lib.replace(old)
        duplicate = (await self.call("inspect", value=str(entry)))["rows"][0]
        self.assertEqual(duplicate["existing"]["id"], old["id"])
        moved = manifest.parent.rename(self.root / "renamed")
        await self.call("repair", id=old["id"], original=str(entry), value=str(moved / "public"), confirm=True)
        saved = self.lib.find(old["id"])
        self.assertEqual(saved["manifest"], str(moved / "qitai.json"))
        self.assertEqual(saved["version"], "r2")

    async def test_repair_reuses_confirmed_identity_and_retires_guest_link(self):
        entry = self.file("old/index.html", "<title>Example</title>")
        old = self.lib.build(dict(kind="static", path=str(entry.parent), group="我的项目",
                                  shared=True, name="My original", exclude=["drafts"], spa=True), True)
        self.lib.replace(old)
        target = entry.parent.rename(self.root / "renamed")
        data = dict(id=old["id"], value=str(target), original=str(entry))
        row = (await self.call("matches", id=old["id"]))["rows"][0]
        self.assertEqual(row["path"], str(target))
        self.assertEqual(row["moved"][0]["id"], old["id"])
        self.assertFalse(row["bulk"])
        with self.assertRaisesRegex(ValueError, "共享范围"):
            await self.call("repair", **data, confirm=True)
        data["resumeSharing"] = True
        with self.assertRaises(ValueError):
            await self.call("repair", **data)
        with self.assertRaises(ValueError):
            await self.call("repair", **dict(data, original="stale"), confirm=True)
        with self.assertRaises(ValueError):
            await self.call("repair", **dict(data, value=str(target / "index.html")), confirm=True)
        self.hub.unmount.assert_not_awaited()
        await self.call("repair", **data, confirm=True)
        new = self.lib.find(old["id"])
        for field in ("id", "name", "group", "shared", "port"):
            self.assertEqual(old[field], new[field])
        self.assertEqual(new["config"]["path"], str(target / "index.html"))
        self.assertTrue(new["config"]["spa"])
        self.assertEqual(new["config"]["exclude"], ["drafts"])
        self.hub.unmount.assert_awaited_once_with(old["id"])
        self.hub.visitors.invalidate.assert_awaited_once_with(old["id"])
        with self.assertRaises(ValueError):
            await self.call("repair", **data, confirm=True)
