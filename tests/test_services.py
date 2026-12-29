"""Exercise the proxy and process lifecycle with disposable loopback services."""
import asyncio
import gzip
import os
import shutil
import sys
import tempfile
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, unused_port

from services import Services, _location, _relative_document, command, listening, proxy, service_config


HOST = "127.0.0.1"


def origin(port):
    return f"http://{HOST}:{port}"


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        upstream = web.Application()
        upstream.router.add_post("/api/{item}", self.echo)
        upstream.router.add_get("/move", self.redirect)
        upstream.router.add_get("/socket", self.socket)
        upstream.router.add_get("/compressed", self.compressed)
        upstream.router.add_get("/html", self.html)
        self.target = TestServer(upstream, host=HOST)
        await self.target.start_server()
        self.addAsyncCleanup(self.target.close)
        self.config = service_config(origin(self.target.port))
        session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False)
        self.addAsyncCleanup(session.close)

        async def route(request):
            return await proxy(request, self.config, session, "demo")

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", route)
        self.client = TestClient(TestServer(app, host=HOST), cookie_jar=aiohttp.DummyCookieJar(),
                                 timeout=aiohttp.ClientTimeout(total=5))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def echo(self, request):
        response = web.json_response({
            "item": request.match_info["item"],
            "query": request.query.getall("q"),
            "data": await request.json(),
            "headers": {k.lower(): v for k, v in request.headers.items()},
            "cookies": dict(request.cookies),
        }, status=201, headers={"Access-Control-Allow-Origin": "*", "X-Request-Id": "123"})
        response.set_cookie("session", "new", path="/api", httponly=True, max_age=600)
        return response

    async def redirect(self, request):
        raise web.HTTPFound(location=origin(self.target.port) + "/api/next?q=x#one")

    async def compressed(self, request):
        return web.Response(body=gzip.compress(b"data" * 4000), headers={"Content-Encoding": "gzip"})

    async def socket(self, request):
        ws = web.WebSocketResponse(protocols=("demo.v1",))
        await ws.prepare(request)
        await ws.send_json(dict(request.cookies))
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                await ws.send_str(msg.data)
            elif msg.type == aiohttp.WSMsgType.BINARY:
                await ws.send_bytes(msg.data)
        return ws

    async def test_api_post_and_header_isolation(self):
        headers = {
            "Cookie": "hub=private; app_other_session=abc; app_demo_session=old",
            "Origin": origin(self.client.port), "Referer": origin(self.client.port) + "/home",
            "X-Forwarded-For": HOST, "X-Qitai-Token": "private", "X-Real-IP": HOST,
            "Connection": "X-Test-Hop", "X-Test-Hop": "private",
        }
        payload = {"name": "课堂", "text": "a" * 80000}
        async with self.client.post("/api/练习?q=1&q=2", json=payload, headers=headers) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual(response.headers["X-Request-Id"], "123")
            self.assertNotIn("Access-Control-Allow-Origin", response.headers)
            body = await response.json()
            self.assertEqual(body["item"], "练习")
            self.assertEqual(body["query"], ["1", "2"])
            self.assertEqual(body["data"], payload)
            self.assertEqual(body["cookies"], {"session": "old"})
            for key in ("x-real-ip", "x-qitai-token", "x-test-hop", "x-forwarded-for"):
                self.assertNotIn(key, body["headers"])
            self.assertEqual(body["headers"]["origin"], origin(self.target.port))
            self.assertEqual(body["headers"]["referer"], origin(self.target.port) + "/")
            self.assertEqual(set(response.cookies), {"app_demo_session"})
            cookie = response.cookies["app_demo_session"]
            self.assertEqual(cookie.value, "new")
            self.assertEqual(cookie["path"], "/api")
            self.assertTrue(cookie["httponly"])
            self.assertEqual(cookie["max-age"], "600")

    async def html(self, request):
        return web.Response(text=f'<base href="{origin(self.target.port)}/"><form action="boards">',
                            content_type="text/html", headers={"Content-Security-Policy": "object-src 'none'"})

    async def test_html_external_base_cannot_retarget_paired_forms(self):
        async with self.client.get("/html") as response:
            self.assertEqual(response.headers.getall("Content-Security-Policy"),
                             ["object-src 'none'", "base-uri 'self'"])
            body = await response.read()
            self.assertEqual(body, b'<base href="/"><form action="boards">')
            self.assertEqual(response.content_length, len(body))
            self.assertIn("no-store", response.headers["Cache-Control"])
        async with self.client.get("/compressed") as response:
            self.assertNotIn("Content-Security-Policy", response.headers)

    def test_navigation_rewrite_preserves_non_navigation_and_other_origins(self):
        base = "http://127.0.0.1:4152"
        unchanged = (f'<script>let x = \'<a href="{base}/">\';</script>'
                     f'<!-- <link href="{base}/test"> -->'
                     f'<a href="{base}9/">other port</a><a href="{base}//other.invalid">double slash</a>'
                     f'<a href="https://example.invalid/{base}/">external</a>'
                     f'<p>{base}/</p><a href="/keep">same</a>')
        head = f'<h1>白板</h1>\r\n<base href="{base}/"><link href="{base}/css?x=1&amp;y=2">'
        link = f"<a HREF = '{base}?lang=中文'>测试</a><form action=\"{base}/submit\">"
        want = ('<h1>白板</h1>\r\n<base href="/"><link href="/css?x=1&amp;y=2">'
                "<a HREF = '/?lang=中文'>测试</a><form action=\"/submit\">")
        other_encoding = (head + link).encode("gbk")
        self.assertEqual(_relative_document(other_encoding, base), other_encoding)
        self.assertEqual(_relative_document((head + link + unchanged).encode(), base),
                         (want + unchanged).encode())

    async def test_redirect_keeps_client_on_app_port(self):
        async with self.client.get("/move", allow_redirects=False) as response:
            self.assertEqual(response.status, 302)
            self.assertEqual(response.headers["Location"], "/api/next?q=x#one")

    def test_root_relative_and_ipv6_redirects(self):
        phone = "192.168.0.1:18701"
        for source, expected in (
            ("http://localhost:3000", "/"),
            ("http://[::1]:3000?q=1&q=2#route", "/?q=1&q=2#route"),
            ("//LOCALHOST:3000/%E7%94%B2", "/%E7%94%B2"),
            ("http://127.0.0.1:3000//route", "http://" + phone + "//route"),
        ):
            self.assertEqual(_location(source, 3000, phone), expected)
        for other in ("/relative", "http://localhost:3001/", "https://example.org:3000/",
                      "http://[invalid", "http://127.0.0.1:bad", "http://localhost:3000@other:3000/"):
            self.assertEqual(_location(other, 3000, phone), other)

    async def test_ipv6_only_localhost_proxy_and_websocket(self):
        app = web.Application()
        app.router.add_post("/api/{item}", self.echo)
        app.router.add_get("/socket", self.socket)
        v6 = TestServer(app, host="::1")
        self.addAsyncCleanup(v6.close)
        try:
            await v6.start_server()
        except OSError:
            self.skipTest("IPv6 loopback is unavailable")
        manager = Services(None)
        item = {"id": "demo", "config": service_config(f"http://localhost:{v6.port}")}
        await manager.start(item)
        self.config = manager.upstream(item)
        self.assertEqual(item["config"]["url"], f"http://localhost:{v6.port}")
        self.assertEqual(self.config["url"], f"http://[::1]:{v6.port}")
        async with self.client.post("/api/test?q=1", json={"x": 42}, headers={
            "Origin": origin(self.client.port),
        }) as response:
            self.assertEqual(response.status, 201)
            self.assertEqual((await response.json())["headers"]["origin"], self.config["url"])
        async with self.client.ws_connect("/socket", protocols=("demo.v1",)) as ws:
            self.assertEqual(await ws.receive_json(timeout=3), {})
            await ws.send_str("IPv6")
            self.assertEqual(await ws.receive_str(timeout=3), "IPv6")
        self.assertFalse(manager.owned("demo"))
        await manager.stop("demo")
        with self.assertRaises(web.HTTPBadGateway):
            manager.upstream(item)
        self.assertTrue(await listening(v6.port, "::1"))

    async def test_compression_and_error_status(self):
        async with self.client.get("/compressed") as response:
            self.assertEqual(response.headers["Content-Encoding"], "gzip")
            self.assertEqual(await response.read(), b"data" * 4000)
        async with self.client.get("/missing") as response:
            self.assertEqual(response.status, 404)
        await self.target.close()
        async with self.client.get("/missing") as response:
            self.assertEqual(response.status, 502)

    async def test_websocket_protocol_cookies_text_and_bytes(self):
        headers = {"Cookie": "hub=private; app_other_id=abc; app_demo_id=123"}
        async with self.client.ws_connect("/socket", protocols=("demo.v1",), headers=headers) as ws:
            self.assertEqual(ws.protocol, "demo.v1")
            self.assertEqual(await ws.receive_json(timeout=3), {"id": "123"})
            await ws.send_str("你好")
            self.assertEqual(await ws.receive_str(timeout=3), "你好")
            await ws.send_bytes(b"\x00\xff")
            self.assertEqual(await ws.receive_bytes(timeout=3), b"\x00\xff")


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.script = self.root / "测试 项目.py"
        self.script.write_text("raise SystemExit(1)", encoding="utf-8")
        self.manager = Services(self.root)
        self.addAsyncCleanup(self.manager.stop, "demo")

    def item(self, port):
        cfg = service_config(origin(port), str(self.script), "python")
        return {"id": "demo", "config": cfg}

    def test_config_validation(self):
        url = origin(5173)
        self.assertEqual(service_config(url + "/"), {"url": url, "target": 5173})
        for invalid in ("", "https://127.0.0.1:5173", "http://127.0.0.1:80", url + "/path",
                        url + "?q=2", url + "#test", "http://user@127.0.0.1:5173"):
            with self.subTest(url=invalid), self.assertRaises(ValueError):
                service_config(invalid)
        for runtime in ("shell", "node"):
            with self.assertRaises(ValueError):
                service_config(url, str(self.script), runtime)
        cfg = service_config(url, str(self.script), "streamlit")
        args = command(cfg)
        self.assertIn("--server.address=127.0.0.1", args)
        self.assertIn("--server.port=5173", args)
        self.assertIn(str(self.script), args)

    def test_only_explicit_loopback_hosts(self):
        url = "http://[::1]:5173"
        cfg = service_config(url + "/", str(self.script), "streamlit")
        self.assertEqual(cfg["url"], url)
        self.assertEqual(cfg["target"], 5173)
        self.assertIn("--server.address=::1", command(cfg))
        for host in ("0.0.0.0", "[::]", "[::2]", "[::ffff:127.0.0.1]", "localhost.example.org"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                service_config(f"http://{host}:5173")

    def test_virtual_environment_order_and_scope(self):
        cfg = self.item(5173)["config"]
        exe = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        regular = self.root / "venv" / exe
        regular.parent.mkdir(parents=True)
        regular.touch()
        self.assertEqual(command(cfg), [sys.executable, str(self.script)])
        (self.root / "venv" / "pyvenv.cfg").touch()
        self.assertEqual(command(cfg), [str(regular), str(self.script)])
        preferred = self.root / ".venv" / exe
        preferred.parent.mkdir(parents=True)
        preferred.touch()
        self.assertEqual(command(cfg), [str(preferred), str(self.script)])
        sub = self.root / "src" / "app.py"
        sub.parent.mkdir()
        sub.touch()
        self.assertEqual(command(dict(cfg, script=str(sub))), [sys.executable, str(sub)])

    async def test_actual_venv_uses_project_python_and_releases_port(self):
        # Windows virtual environments may spawn a child interpreter. Bound
        # the fixture's lifetime even if cleanup regresses in a future release.
        env = self.root / "venv"
        await asyncio.to_thread(venv.EnvBuilder(with_pip=False).create, env)
        self.script.write_text(
            "import os, sys, time\n"
            "from http.server import HTTPServer, BaseHTTPRequestHandler\n"
            "class App(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200)\n"
            "        self.end_headers()\n"
            "        self.wfile.write(sys.prefix.encode('utf-8'))\n"
            "with HTTPServer(('127.0.0.1', int(os.environ['PORT'])), App) as server:\n"
            "    server.timeout = 0.2\n"
            "    deadline = time.monotonic() + 10\n"
            "    while time.monotonic() < deadline: server.handle_request()\n", encoding="utf-8")
        port = unused_port()
        item = self.item(port)
        await self.manager.start(item)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
            async with client.get(self.manager.upstream(item)["url"]) as resp:
                self.assertEqual(Path(await resp.text()), env)
        await self.manager.stop("demo")
        self.assertFalse(await listening(port))

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    async def test_node_es_module_in_nested_project(self):
        script = self.root / "另一个 工作区" / "api 子项目" / "serve.mjs"
        script.parent.mkdir(parents=True)
        script.write_text(
            "import http from 'node:http';\n"
            "import fs from 'node:fs';\n"
            "http.createServer((req, res) => res.end(fs.readFileSync('data.txt')))\n"
            "  .listen(Number(process.env.PORT), '127.0.0.1');\n", encoding="utf-8")
        script.with_name("data.txt").write_text("工作目录正确", encoding="utf-8")
        url = origin(unused_port())
        item = {"id": "demo", "config": service_config(url, str(script), "node")}
        await self.manager.start(item)
        self.assertTrue(self.manager.owned("demo"))
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
            async with client.get(self.manager.upstream(item)["url"]) as resp:
                self.assertEqual(await resp.text(), "工作目录正确")

    if os.name == "nt":
        def test_windows_log_sharing_probe_waits_for_inherited_handle(self):
            from services import _log_in_use
            path = self.root / "demo.log"
            self.assertFalse(_log_in_use(path))
            with path.open("wb") as output:
                output.write(b"owned")
                output.flush()
                self.assertTrue(_log_in_use(path))
            self.assertFalse(_log_in_use(path))
            self.assertEqual(path.read_bytes(), b"owned")

    async def test_cancel_start_reaps_new_process(self):
        self.script.write_text("import time; time.sleep(60)", encoding="utf-8")
        item = self.item(unused_port())
        task = asyncio.create_task(self.manager.start(item))
        try:
            for _ in range(200):
                if self.manager.owned("demo"):
                    break
                await asyncio.sleep(.02)
            child = self.manager.children["demo"]
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNotNone(child.poll())
        self.assertNotIn("demo", self.manager.children)

    async def test_launch_os_error_is_actionable(self):
        with patch("services.subprocess.Popen", side_effect=PermissionError("test")):
            with self.assertRaisesRegex(ValueError, "运行环境"):
                await self.manager.start(self.item(unused_port()))
        self.assertFalse(self.manager.owned("demo"))

    async def test_start_concurrently_and_stop_owned_process(self):
        self.script.write_text(
            "import os, socket\n"
            "from pathlib import Path\n"
            "server = socket.socket()\n"
            "server.bind(('127.0.0.1', int(os.environ['PORT'])))\n"
            "with Path('starts').open('a') as log: print(os.getpid(), file=log)\n"
            "server.listen()\n"
            "while True: server.accept()[0].close()\n", encoding="utf-8")
        port = unused_port()
        item = self.item(port)
        await asyncio.gather(self.manager.start(item), self.manager.start(item))
        self.assertTrue(self.manager.owned("demo"))
        self.assertTrue(await listening(port))
        process = self.manager.children["demo"]
        self.assertEqual((self.root / "starts").read_text().splitlines(), [str(process.pid)])
        await self.manager.stop("demo")
        self.assertIsNotNone(process.poll())
        self.assertFalse(self.manager.owned("demo"))
        self.assertFalse(await listening(port))

    async def test_existing_service_is_never_owned_or_stopped(self):
        external = TestServer(web.Application(), host=HOST)
        await external.start_server()
        self.addAsyncCleanup(external.close)
        with self.assertRaisesRegex(ValueError, "端口"):
            await self.manager.start(self.item(external.port))
        with self.assertRaises(web.HTTPBadGateway):
            self.manager.upstream(self.item(external.port))
        # An explicitly registered running service remains valid, without process control.
        await self.manager.start({"id": "demo", "config": service_config(origin(external.port))})
        self.assertFalse(self.manager.owned("demo"))
        self.assertFalse((self.root / "demo.log").exists())
        await self.manager.stop("demo")
        self.assertTrue(await listening(external.port))

    async def test_missing_service_or_failed_script(self):
        port = unused_port()
        with self.assertRaises(ValueError):
            await self.manager.start({"id": "demo", "config": service_config(origin(port))})
        with self.assertRaisesRegex(ValueError, "demo.log"):
            await self.manager.start(self.item(port))
        self.assertFalse(self.manager.owned("demo"))
        self.assertTrue((self.root / "demo.log").is_file())


if __name__ == "__main__":
    unittest.main()
