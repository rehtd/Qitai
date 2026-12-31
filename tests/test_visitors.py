"""End-to-end visitor HTTP and lifecycle checks. No real LAN or public tunnels."""
import asyncio
import io
import json
from pathlib import Path
import tempfile
import time
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import zipfile

import aiohttp
from aiohttp.test_utils import unused_port
from yarl import URL

import server

LOOP = "127.0.0.1"
OTHER = "127.0.0.2"


class FakeTunnel:
    starts = 0

    def __init__(self, port):
        self.port = port
        self.running = False

    async def start(self):
        type(self).starts += 1
        self.running = True
        return f"https://temporary-{self.starts}.trycloudflare.com"

    async def close(self):
        self.running = False


async def published(case, first):
    case.assertEqual((first["status"], first["url"]), ("pending", ""))
    visitors = case.hub.visitors
    site = visitors.live[first["id"]]
    await asyncio.wait_for(asyncio.shield(site.verifier), 5)
    current = visitors.public(site.row)
    case.assertEqual(current["status"], "active")
    return current


class VisitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ready = patch("visitors.probe", return_value="ready")
        ready.start()
        self.addCleanup(ready.stop)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / ".state"
        self.site = self.root / "published"
        self.site.mkdir()
        (self.site / "index.html").write_bytes(b"<h1>example</h1>")
        (self.site / "index.html.gz").write_bytes(b"unapproved")
        (self.site / "track.mp3").write_bytes(b"0123456789")
        (self.site / "private.json").write_bytes(b"secret")
        (self.site / "qitai.json").write_bytes(b"{}")
        (self.site / "chapter").mkdir()
        (self.site / "chapter/index.html").write_bytes(b"chapter")
        fake = patch.object(server, "addresses", return_value=[dict(ip=OTHER, label="test")])
        fake.start()
        self.addCleanup(fake.stop)
        self.port = unused_port()
        self.manager = f"http://{LOOP}:{self.port}"
        self.hub = self.new_hub()
        await self.hub.start()
        self.addAsyncCleanup(self.shutdown)
        self.browser = self.client()
        item = (await self.api("save", {"name": "Demo", "kind": "static", "path": str(self.site),
                                        "shared": False}))["item"]
        self.project = item["id"]
        self.unshared = dict(id=item["id"])

    def client(self):
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True),
                                        timeout=aiohttp.ClientTimeout(total=6))
        self.addAsyncCleanup(session.close)
        return session

    def new_hub(self):
        return server.Hub(data=self.data, port=self.port)

    async def shutdown(self):
        await self.hub.close()

    async def restart(self):
        await self.hub.close()
        self.hub = self.new_hub()
        await self.hub.start()

    async def api(self, action, data=None, status=200, phone=None):
        base = self.manager if phone is None else f"http://{OTHER}:{self.port}"
        headers = {"X-Qitai": "1", "Origin": base, "X-Device": phone or ""}
        async with self.browser.post(base + "/api/" + action, json=data or {}, headers=headers) as response:
            self.assertEqual(response.status, status, (action, await response.text()))
            if response.content_type == "application/json":
                return await response.json()

    async def prepare(self):
        data = await self.api("visitor/preview", self.unshared)
        return dict(id=self.project, mode="direct", ttl=3600, ip=LOOP, preview=data["preview"])

    async def create(self, **changes):
        options = {**await self.prepare(), **changes}
        return (await self.api("visitor/create", options))["item"]

    async def change(self, row, action, **options):
        return (await self.api("visitor/"+action, dict(id=row["id"], **options)))["item"]

    async def login(self, row, password="", status=200, browser=None, host=None, action="enter", **fields):
        browser = browser or self.browser
        origin = row["origin"]
        base = f'http://{LOOP}:{row["port"]}' if host else origin
        data = {"token": urlsplit(row["url"]).fragment, "password": password, **fields}
        headers = {"Origin": origin, "X-Qitai-Guest": "1"}
        if host:
            headers["Host"] = host
        async with browser.post(base+"/_qitai/"+action, json=data, headers=headers) as response:
            self.assertEqual(response.status, status, (action, await response.text()))
            return response.headers

    async def backend(self, managed=True):
        from services import service_config

        self.address = f"http://{LOOP}:{unused_port()}"
        script = str(Path(__file__).with_name("guest_backend.py").resolve())
        if not managed:
            self.external = dict(id="independent", config=service_config(self.address, script, "python"))
            await self.hub.processes.start(self.external)
        item = (await self.api("save", dict(kind="service", name="Backend", url=self.address,
                                             script=script if managed else "", runtime="python",
                                             trusted=True, shared=False)))["item"]
        self.key = item["id"]
        self.assertFalse(self.hub.processes.owned(self.key))
        meta = await self.api("visitor/preview", {"id": self.key})
        from tunnels import cloudflared_available
        self.assertEqual((meta["kind"], meta["managed"], meta["quick"]),
                         ("service", managed, not managed and cloudflared_available()))
        self.assertFalse(self.hub.processes.owned(self.key))
        return dict(id=self.key, mode="direct", ip=LOOP, preview=meta["preview"], ttl=3600,
                    serviceConfirmed=True, password="demo-test", path="/demo/")

    async def public_options(self, **options):
        for target, value in (("visitors.QuickTunnel", FakeTunnel),
                              ("visitors.cloudflared_available", lambda: True),
                              ("tunnels.cloudflared_available", lambda: True)):
            stub = patch(target, value)
            stub.start()
            self.addCleanup(stub.stop)
        data = await self.backend(managed=False)
        return {**data, "singleUse": True, "mode": "quick", "limit": 1, "password": "",
                "publicConfirmed": True, "ttl": 900, **options}

    async def enter_public(self, row, password="", status=200, *, cookie=None, action="enter"):
        url = f'http://{LOOP}:{row["port"]}/_qitai/{action}'
        headers = {"X-Forwarded-Proto": "https", "Origin": row["origin"], "X-Qitai-Guest": "1"}
        if cookie:
            headers["Cookie"] = cookie
        data = dict(token=urlsplit(row["url"]).fragment, password=password)
        async with self.browser.post(url, headers=headers, json=data) as response:
            self.assertEqual(response.status, status, await response.text())
            if action == "info" or status != 200:
                return await response.json()
            value = response.headers["Set-Cookie"]
            self.assertTrue(value.startswith("__Host-qtvisit_"))
            for word in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
                self.assertIn(word, value)
            self.assertNotIn("Domain=", value)
            self.assertLessEqual(int(value.split("Max-Age=")[1].split(";")[0]), 86400)
            return value.split(";")[0]

    async def test_public_service_requires_precise_opt_in_and_bounded_scope(self):
        data = await self.public_options()
        starts = FakeTunnel.starts
        for change in (dict(serviceConfirmed=False), dict(publicConfirmed=1), dict(limit=0),
                       dict(limit=2), dict(limit=True), dict(ttl=0), dict(ttl=901),
                       dict(singleUse=1), dict(singleUse=False), dict(download=True),
                       dict(ip=OTHER), dict(origin="https://website.example.org"),
                       dict(mode="fixed", origin="https://example.org"),
                       dict(mode="direct"), dict(password="unexpected"),
                       dict(singleUse=False, password="abc"), dict(singleUse=False, password="abcdefgh", limit=21),
                       dict(singleUse=False, password="abcdefgh", ttl=86401)):
            with self.subTest(change=change):
                await self.api("visitor/create", {**data, **change}, 400)
        with patch("visitors.cloudflared_available", return_value=False):
            result = await self.api("visitor/preview", {"id": self.key})
            self.assertFalse(result["quick"])
            self.assertIn("cloudflared", result["quickReason"])
            await self.api("visitor/create", data, 400)
        self.assertFalse(self.hub.visitors.live)
        self.assertEqual(starts, FakeTunnel.starts)
        self.assertFalse(self.hub.lib.find(self.key)["shared"])

    async def test_public_service_single_browser_claim_and_isolation(self):
        row = (await self.api("visitor/create", await self.public_options()))["item"]
        row = await published(self, row)
        site = self.hub.visitors.live[row["id"]]
        self.assertTrue(row["singleUse"])
        self.assertFalse(row["protected"])
        self.assertEqual(row["ip"], LOOP)
        self.assertEqual(site.tunnel.port, row["port"])
        self.assertNotIn(row["port"], [self.port, row["target"], self.hub.lib.find(self.key)["port"]])
        base = f'http://{LOOP}:{row["port"]}'
        tls = {"X-Forwarded-Proto": "https"}
        async with self.browser.get(base + "/_qitai/", headers=tls) as r:
            self.assertEqual(r.status, 200)
            self.assertNotIn(row["name"], await r.text())
        info = await self.enter_public(row, action="info")
        self.assertTrue(info["singleUse"])
        self.assertFalse(info["protected"])
        self.assertFalse(info["download"])
        self.assertEqual(site.row["count"], 0)
        async with self.browser.get(base + "/api/echo", headers=tls) as r:
            self.assertEqual(r.status, 401)
        # An automatic link preview cannot consume the only seat. Two
        # simultaneous explicit claims must yield exactly one usable cookie.
        async def claim():
            async with self.browser.post(base + "/_qitai/enter",
                    headers={**tls, "Origin": row["origin"], "X-Qitai-Guest": "1"},
                    json=dict(token=urlsplit(row["url"]).fragment)) as r:
                return r.status, r.headers.get("Set-Cookie", "").split(";")[0]
        results = await asyncio.gather(claim(), claim())
        self.assertEqual(sorted(code for code, _ in results), [200, 403])
        cookie = next(token for code, token in results if code == 200)
        await self.enter_public(row, status=403)
        await self.enter_public(row, cookie=cookie)
        self.assertEqual(site.row["count"], 1)
        headers = {**tls, "Cookie": cookie}
        for fields in ({"Cookie": cookie}, {**headers, "Host": "bad.invalid"},
                       {**headers, "X-Forwarded-Proto": "http"}, {**headers, "Origin": self.manager},
                       {**headers, "Service-Worker": "script"}):
            async with self.browser.get(base + "/api/echo", headers=fields) as r:
                self.assertEqual(r.status, 403)
        async with self.browser.get(base + "/api/echo", headers=headers) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual((await r.json())["cookies"], {})
            self.assertIn("wss://" + urlsplit(row["origin"]).netloc, r.headers["Content-Security-Policy"])
            self.assertNotIn("127.0.0.1", r.headers["Content-Security-Policy"])
            self.assertIn("no-store", r.headers["CDN-Cache-Control"])
        for path in ("/_qitai/download", "/__qitai_enter", "/__qitai_sync.js"):
            async with self.browser.get(base + path, headers=headers) as r:
                self.assertIn(r.status, (403, 404))
        self.assertFalse(self.hub.state["devices"])
        self.assertFalse(self.hub.state["address"])
        await self.api("visitor/update", {"id": row["id"], "ttl": 3600}, 400)
        await self.api("visitor/rotate", {"id": row["id"], "publicConfirmed": True}, 400)
        async with self.browser.ws_connect(base + "/socket", headers=headers, origin=row["origin"],
                                           protocols=["demo.v1"]) as ws:
            await ws.send_str("ready")
            self.assertEqual(await ws.receive_str(timeout=4), "ready")
            fresh = await self.change(row, "rotate", publicConfirmed=True, serviceConfirmed=True)
            self.assertIn((await ws.receive(timeout=4)).type,
                          (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR))
        async with self.browser.get(base + "/api/echo", headers=headers) as r:
            self.assertEqual(r.status, 401)
        await self.enter_public(row, status=403)
        await self.enter_public(fresh)
        await self.change(fresh, "revoke")
        self.assertFalse(site.tunnel.running)
        self.assertTrue(site.closed)
        async with self.browser.get(self.address + "/demo/") as r:
            self.assertEqual(r.status, 200)

    async def test_public_service_password_recovery_no_silent_restart(self):
        data = await self.public_options(singleUse=False, password="guest-demo", limit=2, ttl=86400)
        row = (await self.api("visitor/create", data))["item"]
        row = await published(self, row)
        self.assertTrue(row["protected"])
        self.assertFalse(row["singleUse"])
        await self.enter_public(row, "wrong", status=403)
        await self.enter_public(row, "guest-demo")
        await self.enter_public(row, "guest-demo")
        await self.enter_public(row, "guest-demo", status=403)
        index = (self.data / "visitors.json").read_text("utf-8")
        self.assertNotIn(data["password"], index)
        self.assertNotIn(urlsplit(row["url"]).fragment, index)
        await self.restart()
        self.assertFalse(self.hub.visitors.live)
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "offline")
        for fields in (dict(serviceConfirmed=True), dict(publicConfirmed=True)):
            await self.api("visitor/resume", {**fields, "id": row["id"]}, 400)
        await self.hub.processes.start(self.external)
        new = await self.change(row, "resume", serviceConfirmed=True, publicConfirmed=True)
        new = await published(self, new)
        self.assertNotEqual(new["origin"], row["origin"])
        self.assertEqual(new["count"], 0)
        self.assertEqual(row["expires"], new["expires"])
        await self.enter_public(new, "guest-demo")
        await self.change(new, "revoke")
        await self.restart()
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "revoked")

    async def test_public_service_stale_preview_and_expiry(self):
        data = await self.public_options()
        await self.hub.processes.stop("independent")
        await self.hub.processes.start(self.external)
        before = FakeTunnel.starts
        await self.api("visitor/create", data, 400)
        self.assertEqual(FakeTunnel.starts, before)
        meta = await self.api("visitor/preview", {"id": self.key})
        data["preview"] = meta["preview"]
        row = (await self.api("visitor/create", data))["item"]
        row = await published(self, row)
        route = self.hub.visitors.live[row["id"]]
        cookie = await self.enter_public(row)
        route.row["expires"] = int(time.time()) - 1
        self.assertFalse(route.active())
        await asyncio.sleep(1.4)
        self.assertFalse(route.tunnel.running)
        self.assertNotIn(row["id"], self.hub.visitors.live)
        self.assertTrue(cookie)
        self.assertTrue(self.hub.processes.owned("independent"))

    async def test_public_service_offline_port_released_on_expiry(self):
        data = await self.public_options()
        row = await self.hub.visitors.create(data)
        await self.hub.visitors._stop(row["id"])
        self.assertEqual(self.hub.visitors.status(row), "offline")
        self.assertIn(row["port"], self.hub.lib.visitor_ports)
        row["expires"] = int(time.time()) - 1
        await asyncio.sleep(1.4)
        self.assertNotIn(row["port"], self.hub.lib.visitor_ports)

    async def test_public_service_invalid_tunnel_and_failed_commit_close(self):
        data = await self.public_options()
        class Unexpected(FakeTunnel):
            async def start(self):
                self.running = True
                return "https://other.example.org"
        with patch("visitors.QuickTunnel", Unexpected):
            await self.api("visitor/create", data, 400)
        self.assertFalse(self.hub.visitors.live)
        with patch.object(self.hub.visitors, "persist", side_effect=OSError), self.assertRaises(OSError):
            await self.hub.visitors.api("create", data)
        self.assertFalse(self.hub.visitors.live)
        self.assertFalse(self.hub.visitors.shares)
        self.assertFalse(self.hub.lib.visitor_ports)

    async def test_backend_preview_consent_password_private_only(self):
        data = await self.backend()
        for change in (dict(serviceConfirmed=False), dict(serviceConfirmed=1), dict(password=""),
                       dict(password="1234567"), dict(password="1234567 "), dict(download=True),
                       dict(mode="quick", publicConfirmed=True),
                       dict(mode="fixed", origin="https://example.org", publicConfirmed=True),
                       dict(ip="0.0.0.0"), dict(ip="203.0.113.42")):
            await self.api("visitor/create", {**data, **change}, 400)
        for path in ("", "/../page", "/_qitai/", "//ex.invalid/", "http://ex.invalid/",
                     r"/\ex.invalid/", "/%2fex.invalid/", "/%2e%2E/", "/demo?token=1",
                     "/demo#key", "/__qitai_progress", "/__qitai_sync.js"):
            await self.api("visitor/create", {**data, "path": path}, 400)
        self.assertFalse(self.hub.processes.owned(self.key))
        self.assertFalse(self.hub.visitors.live)
        original = self.hub.lib.find(self.key)["config"]
        original.update(url=self.manager, target=self.port)
        await self.api("visitor/preview", {"id": self.key}, 400)

    async def test_backend_cookie_origin_headers_redirect_and_reserved_paths(self):
        row = (await self.api("visitor/create", await self.backend()))["item"]
        self.assertTrue(self.hub.processes.owned(self.key))
        self.assertTrue(row["protected"])
        self.assertFalse(row["download"])
        self.assertEqual(row["path"], "/demo/")
        base = row["origin"]
        async with self.browser.get(base + "/api/echo") as result:
            self.assertEqual(result.status, 401)
        await self.login(row, "wrong-password", status=403)
        await self.login(row, "demo-test")
        for endpoint, status in [("/__qitai_enter", 404), ("/__qitai_progress", 404), ("/__qitai_sync.js", 404),
                                 ("/_qitai/download", 403), ("/_qitai/not-present", 404), ("/outside", 502)]:
            async with self.browser.get(base + endpoint, allow_redirects=False) as result:
                self.assertEqual(result.status, status, endpoint)
        async with self.browser.get(base + "/move", allow_redirects=False) as result:
            self.assertEqual(result.headers["Location"], base + "/demo/?go=ok#item")
        for bad in ({}, {"Origin": self.manager}, {"Origin": "null"},
                    {"Origin": base, "Sec-Fetch-Site": "cross-site"}):
            async with self.browser.post(base + "/api/echo", headers=bad) as result:
                self.assertEqual(result.status, 403)
        headers = {"Origin": base, "Authorization": "not-for-backend", "X-Qitai": "1", "X-Device": "private",
                   "X-Forwarded-For": "bad.invalid", "Cookie": "app_test_token=private; qitai_test=private"}
        async with self.browser.post(base + "/api/echo?q=a&q=b", headers=headers, data="hello") as result:
            self.assertEqual(result.status, 200, await result.text())
            out = await result.json()
            self.assertEqual(out["body"], "hello")
            self.assertEqual(out["cookies"], {})
            self.assertEqual(out["url"], "/api/echo?q=a&q=b")
            self.assertEqual(out["headers"]["Origin"], self.address)
            self.assertEqual(out["headers"]["Host"], urlsplit(self.address).netloc)
            for key in ("Authorization", "X-Qitai", "X-Device", "X-Forwarded-For", "Cookie"):
                self.assertNotIn(key, out["headers"])
            self.assertNotIn("Access-Control-Allow-Origin", result.headers)
            self.assertNotIn("Refresh", result.headers)
            self.assertTrue(result.headers["Set-Cookie"].startswith("qtapp_"))
        async with self.browser.get(base + "/api/echo") as result:
            self.assertEqual((await result.json())["cookies"], {"demo": "cookie"})
        next_row = await self.change(row, "rotate")
        await self.login(next_row, "demo-test")
        async with self.browser.get(base + "/api/echo") as result:
            self.assertEqual((await result.json())["cookies"], {})
        self.assertFalse(self.hub.lib.find(self.key)["shared"])
        self.assertFalse(self.hub.state["address"])
        self.assertFalse(self.hub.state["devices"])
        await self.change(row, "revoke")
        self.assertTrue(self.hub.processes.owned(self.key))

    async def test_backend_websocket_and_stream_abort_on_rotation_revocation(self):
        row = (await self.api("visitor/create", await self.backend()))["item"]
        base = row["origin"]
        await self.login(row, "demo-test")
        with self.assertRaises(aiohttp.WSServerHandshakeError) as invalid:
            await self.browser.ws_connect(base + "/socket")
        self.assertEqual(invalid.exception.status, 403)
        with self.assertRaises(aiohttp.WSServerHandshakeError) as invalid:
            await self.browser.ws_connect(base + "/outside", origin=base)
        self.assertEqual(invalid.exception.status, 502)
        for action in ("rotate", "revoke"):
            async with self.browser.ws_connect(base + "/socket", origin=base, protocols=["demo.v1"]) as socket:
                self.assertEqual(socket.protocol, "demo.v1")
                await socket.send_str("你好")
                self.assertEqual(await socket.receive_str(timeout=3), "你好")
                await socket.send_bytes(b"\x00")
                self.assertEqual(await socket.receive_bytes(timeout=3), b"\x00")
                async with self.browser.get(base + "/slow") as stream:
                    self.assertEqual(await stream.content.readexactly(5), b"hello")
                    new = await self.change(row, action)
                    self.assertIn((await socket.receive(timeout=3)).type,
                                  (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR))
                    with self.assertRaises((aiohttp.ClientPayloadError, aiohttp.ClientConnectionError)):
                        await asyncio.wait_for(stream.read(), timeout=3)
            if action == "rotate":
                await self.login(row, "demo-test", status=403)
                await self.login(new, "demo-test")
                row = new

    async def test_backend_restart_explicit_resume_and_stop(self):
        data = await self.backend()
        row = (await self.api("visitor/create", {**data, "path": "/主页/"}))["item"]
        self.assertEqual(row["path"], "/%E4%B8%BB%E9%A1%B5/")
        await self.restart()
        self.assertFalse(self.hub.processes.owned(self.key))
        self.assertFalse(self.hub.visitors.live)
        await self.api("visitor/resume", {"id": row["id"]}, 400)
        restored = await self.change(row, "resume", serviceConfirmed=True)
        self.assertNotEqual(restored["url"], row["url"])
        await self.login(row, "demo-test", status=403)
        await self.login(restored, "demo-test")
        await self.api("stop", {"id": self.key})
        self.assertNotIn(row["id"], self.hub.visitors.live)
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "offline")
        await self.api("remove", {"id": self.key})
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "revoked")

    async def test_backend_running_service_port_reuse_is_not_reauthorized(self):
        row = (await self.api("visitor/create", await self.backend(managed=False)))["item"]
        self.assertFalse(self.hub.processes.owned(self.key))
        await self.login(row, "demo-test")
        await self.hub.processes.stop("independent")
        await self.hub.processes.start(self.external)
        if row["id"] in self.hub.visitors.live:
            async with self.browser.get(row["origin"] + "/demo/") as response:
                self.assertIn(response.status, (410, 502))
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "offline")
        resumed = await self.change(row, "resume", serviceConfirmed=True)
        await self.login(resumed, "demo-test")
        self.hub.visitors.shares[row["id"]]["expires"] = time.time() - 1
        await asyncio.sleep(1.2)
        self.assertNotIn(row["id"], self.hub.visitors.live)
        self.assertTrue(self.hub.processes.owned("independent"))

    async def test_static_scope_preview_and_live_updates(self):
        preview = await self.api("visitor/preview", self.unshared)
        self.assertEqual({r["path"] for r in preview["files"]}, {"index.html", "chapter/index.html", "track.mp3"})
        (self.site / "later.txt").write_bytes(b"not approved")
        options = dict(id=self.project, preview=preview["preview"], mode="direct", ip=LOOP,
                       ttl=3600, download=True, paths=["later.txt"])
        row = (await self.api("visitor/create", options))["item"]
        await self.api("visitor/create", options, status=400)
        self.assertNotEqual(row["port"], self.port)
        self.assertNotEqual(row["port"], self.hub.lib.find(self.project)["port"])
        self.assertEqual(self.hub.state["address"], "")
        self.assertFalse(self.hub.lib.find(self.project)["shared"])
        self.assertEqual(self.hub.state["devices"], [])
        base = row["origin"]
        async with self.browser.get(base + "/") as response:
            self.assertEqual(response.status, 401)
        await self.login(row)
        (self.site / "index.html").write_bytes(b"revised")
        async with self.browser.get(base + "/") as response:
            self.assertEqual(await response.read(), b"revised")
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        async with self.browser.get(base + "/chapter?part=2") as response:
            self.assertEqual(response.url.path_qs, "/chapter/?part=2")
            self.assertEqual(await response.read(), b"chapter")
        for url in ("/private.json", "/qitai.json", "/later.txt", "/api/state", "/android/",
                    "/__qitai_enter", "/__qitai_progress", "/__qitai_sync.js", "/health", "/.state/library.json"):
            async with self.browser.get(base + url) as response:
                self.assertEqual(response.status, 404, url)
        async with self.browser.get(base + "/_qitai/download") as response:
            with zipfile.ZipFile(io.BytesIO(await response.read())) as archive:
                self.assertEqual(sorted(archive.namelist()), ["chapter/index.html", "index.html", "track.mp3"])
                self.assertEqual(archive.read("index.html"), b"revised")

    async def test_password_rate_limit_and_session_rotation(self):
        row = await self.create(password="pw test!", limit=1)
        for _ in range(6):
            await self.login(row, "incorrect", 403)
        await self.login(row, "pw test!", 429)
        site = self.hub.visitors.live[row["id"]]
        site.attempts.clear()
        headers = await self.login(row, "pw test!")
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", headers["Set-Cookie"])
        await self.login(row, "pw test!")
        other = self.client()
        await self.login(row, "pw test!", 403, browser=other)
        after = (await self.api("visitor/list"))["items"][0]
        self.assertEqual((after["visits"], after["count"]), (2, 1))
        rotated = await self.change(row, "rotate")
        self.assertNotEqual(rotated["url"], row["url"])
        self.assertEqual(rotated["count"], 0)
        await self.login(row, "pw test!", 403)
        async with self.browser.get(row["origin"]) as response:
            self.assertEqual(response.status, 401)
        await self.login(rotated, "pw test!", browser=other)
        state = (self.data / "visitors.json").read_text("utf-8")
        self.assertNotIn("pw test!", state)
        self.assertNotIn(urlsplit(rotated["url"]).fragment, state)
        self.assertNotIn(str(self.root), state)

    async def test_origin_body_and_host_guards(self):
        row = await self.create()
        base = row["origin"]
        token = urlsplit(row["url"]).fragment
        async with self.browser.get(row["url"]) as response:
            gate = await response.text()
            self.assertNotIn("Demo", gate)
            self.assertNotIn(token, gate)
            self.assertIn("no-referrer", response.headers["Referrer-Policy"])
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        for headers in ({"Host": "bad.invalid"}, {"Origin": "null"}, {"Service-Worker": "script"},
                        {"Origin": self.manager}, {"Upgrade": "websocket"}):
            async with self.browser.get(base+"/", headers=headers) as response:
                self.assertEqual(response.status, 403)
        for headers in ({"Origin": base}, {"X-Qitai-Guest": "1"}, {"Origin": self.manager, "X-Qitai-Guest": "1"}):
            async with self.browser.post(base+"/_qitai/enter", headers=headers, json=dict(token=token)) as response:
                self.assertEqual(response.status, 403)
        await self.login(row, status=403, token="bad")
        await self.login(row)
        async with self.browser.get(base+"/_qitai/download") as response:
            self.assertEqual(response.status, 403)
        async with self.browser.post(base+"/", json={}) as response:
            self.assertEqual(response.status, 405)

    async def test_ranges_and_head(self):
        row = await self.create()
        await self.login(row)
        media = row["origin"] + "/track.mp3"
        async with self.browser.head(media) as response:
            self.assertEqual(response.content_length, 10)
            self.assertEqual(await response.read(), b"")
        for value, code, body in (("bytes=3-5",206,b"345"),("bytes=-2",206,b"89"),("bytes=6-",206,b"6789"),
                                  ("bytes=8-22",206,b"89"),("bytes=22-",416,None),("bytes=5-2",416,None),
                                  ("bytes=-0",416,None),("bytes=1-2,4-5",416,None)):
            async with self.browser.get(media, headers={"Range": value}) as response:
                self.assertEqual(response.status, code, value)
                self.assertIn("Content-Range", response.headers)
                if body is not None:
                    self.assertEqual(await response.read(), body)

    async def test_long_lived_restart_and_revocation(self):
        row = await self.create(ttl=0, password="demo", limit=1)
        await self.login(row,"demo")
        await self.restart()
        listed = (await self.api("visitor/list"))["items"][0]
        self.assertEqual(listed["url"], row["url"])
        self.assertEqual(listed["expires"], 0)
        await self.login(row, "demo", browser=self.client(), status=403)
        await self.login(row,"demo")
        self.assertGreater((await self.change(row, "update", ttl=900))["expires"], time.time())
        revoked = await self.change(row, "revoke")
        self.assertEqual((revoked["status"],revoked["url"]), ("revoked",""))
        self.assertNotIn(row["id"], self.hub.visitors.live)
        await self.restart()
        self.assertNotIn(row["id"], self.hub.visitors.live)
        for action in ("update","resume","rotate"):
            await self.api("visitor/"+action, {"id":row["id"],"ttl":3600}, status=400)

    async def test_expiry_before_monitor_and_stale_cookie(self):
        row = await self.create()
        await self.login(row)
        site = self.hub.visitors.live[row["id"]]
        origin = URL(row["origin"])
        signature = self.browser.cookie_jar.filter_cookies(origin)[site.cookie].value
        stale = signature.split(".")[0] + "." + str(int(time.time())-1)
        self.browser.cookie_jar.update_cookies({site.cookie: stale+"."+site._signature(stale)}, response_url=origin)
        async with self.browser.get(origin) as response:
            self.assertEqual(response.status, 401)
        await self.login(row)
        self.assertEqual(site.row["count"], 1)
        site.row["expires"] = time.time()-1
        async with self.browser.get(origin) as response:
            self.assertEqual(response.status, 410)
        await asyncio.sleep(1.1)
        self.assertNotIn(row["id"], self.hub.visitors.live)
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "expired")

    async def test_two_projects_with_separate_authorization(self):
        first = await self.create()
        second = await self.create()
        self.assertNotEqual(first["port"], second["port"])
        await self.login(first)
        async with self.browser.get(second["origin"]) as response:
            self.assertEqual(response.status, 401)
        await self.login(second, token=urlsplit(first["url"]).fragment, status=403)
        await self.login(second)
        await self.change(first, "revoke")
        async with self.browser.get(second["origin"]) as response:
            self.assertEqual(response.status, 200)
        await self.api("save", {"kind":"service", "url":second["origin"]}, status=400)
        await self.api("remove", self.unshared)
        self.assertEqual(self.hub.visitors.live, {})

    async def test_edit_preserves_name_only_and_invalidates_source_changes(self):
        row = await self.create()
        await self.api("save",dict(id=self.project,name="Updated"))
        self.assertIn(row["id"], self.hub.visitors.live)
        pending = await self.prepare()
        new = self.root / "next.html"
        new.write_text("different")
        await self.api("save",dict(id=self.project,path=str(new)))
        self.assertNotIn(row["id"], self.hub.visitors.live)
        await self.api("visitor/create",pending,status=400)

    async def test_guest_owner_actions_forbidden_for_paired_device(self):
        row = await self.create()
        await self.api("share", {"ip":OTHER})
        invite = await self.api("invite")
        phone = (await self.api("pair",{"code": invite["token"]},phone=""))["token"]
        await self.api("smart/check-port", {"url": "5173"}, status=403, phone=phone)
        await self.api("smart/inspect", {"value": "5173"}, status=403, phone=phone)
        for action in ("preview","create","list","rotate","resume","update","revoke"):
            await self.api("visitor/"+action,{"id":row["id"]},status=403,phone=phone)
        result = await self.api("state",phone=phone)
        self.assertNotIn("visitor", json.dumps(result))
        self.assertNotIn(row["url"],json.dumps(result))
        self.assertEqual(result["items"], [])

    async def test_only_explicit_current_address_and_valid_input(self):
        prepared = await self.prepare()
        for changes in [dict(preview="bad"),dict(ip="0.0.0.0"),dict(ip="203.0.113.1"),dict(mode="other"),
                        dict(password="123"),dict(password="oops\n"),dict(limit=True),dict(limit=-1),
                        dict(ttl=True),dict(ttl=-2),dict(ttl=31_536_001),dict(ttl=2),
                        dict(mode="quick"),dict(mode="fixed"),dict(mode="quick",ttl=0,publicConfirmed=True)]:
            await self.api("visitor/create",{**prepared,**changes},status=400)
        link = (await self.api("save",{"kind":"link","url":"https://example.org"}))["item"]
        await self.api("visitor/preview",{"id":link["id"]},status=400)
        self.assertFalse(self.hub.visitors.live)

    async def test_direct_private_listener_without_enabling_manager(self):
        row = await self.create(ip=OTHER)
        self.assertNotIn(OTHER,self.hub.managers)
        await self.login(row)
        async with self.browser.get(row["origin"]) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.hub.state["devices"], [])

    async def test_fixed_https_proxy_contract(self):
        row = await self.create(mode="fixed",origin="https://demo.example.com/",ttl=0,publicConfirmed=True)
        self.assertEqual(row["ip"], LOOP)
        headers = await self.login(row,host="demo.example.com")
        self.assertIn("Secure",headers["Set-Cookie"])
        self.assertTrue(headers["Set-Cookie"].startswith("__Host-"))
        url = f'http://{LOOP}:{row["port"]}/'
        async with self.browser.get(url) as response:
            self.assertEqual(response.status, 403)
        async with self.browser.get(url,headers={"Host":"demo.example.com",
                "Cookie":headers["Set-Cookie"].split(";")[0]}) as response:
            self.assertEqual(response.status,200)
        await self.api("visitor/create",{**await self.prepare(),"mode":"fixed","origin":row["origin"],
                                         "publicConfirmed":True},status=400)

    async def test_quick_tunnel_offline_restore_and_consent(self):
        with patch("visitors.QuickTunnel",FakeTunnel):
            row = await self.create(mode="quick",publicConfirmed=True)
            row = await published(self, row)
            site = self.hub.visitors.live[row["id"]]
            self.assertTrue(site.tunnel.running)
            await self.login(row,host=f'127.0.0.1:{row["port"]}')
            await self.restart()
            self.assertFalse(site.tunnel.running)
            self.assertNotIn(row["id"], self.hub.visitors.live)
            await self.api("visitor/resume",{"id":row["id"]},status=400)
            new = await self.change(row,"resume",publicConfirmed=True)
            new = await published(self, new)
            self.assertNotEqual(new["origin"],row["origin"])
            self.assertNotEqual(urlsplit(new["url"]).fragment, urlsplit(row["url"]).fragment)
            replacement = self.hub.visitors.live[row["id"]]
            await self.change(row,"revoke")
            self.assertFalse(replacement.tunnel.running)
            self.assertTrue(replacement.closed)

    async def test_failed_tunnel_leaves_no_active_listener(self):
        class Failure(FakeTunnel):
            async def start(self):
                raise ValueError("模拟连接失败")
        with patch("visitors.QuickTunnel",Failure):
            await self.api("visitor/create",{**await self.prepare(),"mode":"quick","publicConfirmed":True},400)
        self.assertFalse(self.hub.visitors.live)
        self.assertEqual((await self.api("visitor/list"))["items"], [])

    async def test_missing_share_key_does_not_reset_project_library(self):
        await self.create()
        (self.data/"visitor.key").unlink()
        await self.restart()
        self.assertFalse(self.hub.visitors.live)
        self.assertEqual((await self.api("state"))["items"][0]["id"],self.project)
        await self.api("visitor/list",status=400)

    async def test_stream_revocation_and_rotation_during_download(self):
        # Pause immediately after a chunk so a small/fast loopback buffer can't hide the race.
        for archive in (False, True):
            row = await self.create(download=True)
            await self.login(row)
            pause, resume = threading.Event(), threading.Event()
            first = b"A" * 8192
            class SlowFile(io.BytesIO):
                def read(self, size):
                    if self.tell():
                        pause.set()
                        if not resume.wait(4):
                            raise TimeoutError
                    return super().read(min(size,len(first)))

            def media(*args):
                return 2 * len(first), "audio/mpeg", SlowFile(first + b"B"*len(first))

            def pack(*args):
                yield first
                pause.set()
                if not resume.wait(4):
                    raise TimeoutError
                yield b"B"*len(first)

            endpoint = "/_qitai/download" if archive else "/track.mp3"
            with patch.object(self.hub.visitors.files,"archive" if archive else "open",pack if archive else media):
                async with self.browser.get(row["origin"]+endpoint) as response:
                    self.assertEqual(await response.content.readexactly(len(first)),first)
                    self.assertTrue(await asyncio.to_thread(pause.wait,2))
                    change = asyncio.create_task(self.change(row,"revoke" if archive else "rotate"))
                    for _ in range(50):
                        if self.hub.visitors.status(self.hub.visitors.shares[row["id"]])=="revoked" or change.done():
                            break
                        await asyncio.sleep(.01)
                    resume.set()
                    await change
                    with self.assertRaises(aiohttp.ClientError):
                        await response.content.read()

    async def test_lost_network_stays_private_until_recovered(self):
        row = await self.create(ip=OTHER)
        with patch.object(server,"addresses",return_value=[]):
            await self.restart()
            self.assertNotIn(row["id"],self.hub.visitors.live)
            item = (await self.api("visitor/list"))["items"][0]
            self.assertEqual((item["status"],item["url"]),("offline",""))
            await self.api("visitor/resume",{"id":row["id"]},status=400)
        self.hub.visitors.addresses = server.addresses
        restored = await self.change(row,"resume")
        self.assertEqual(row["url"],restored["url"])
        await self.login(row)

    async def test_no_second_share_on_reused_preview(self):
        options = await self.prepare()
        outcomes = await asyncio.gather(*(self.hub.visitors.api("create", options) for _ in range(3)),
                                        return_exceptions=True)
        self.assertEqual(sum(isinstance(out,ValueError) for out in outcomes),2)
        self.assertEqual(len(self.hub.visitors.live),1)

    async def test_failed_initial_save_closes_the_guest_listener(self):
        options = await self.prepare()
        with patch.object(self.hub.visitors,"persist",side_effect=OSError):
            with self.assertRaises(OSError):
                await self.hub.visitors.api("create",options)
        self.assertFalse(self.hub.visitors.shares)
        self.assertFalse(self.hub.visitors.live)
        self.assertFalse(self.hub.lib.visitor_ports)

    async def test_expired_preview_is_rejected(self):
        opts = await self.prepare()
        previews = self.hub.visitors.previews
        token = opts["preview"]
        previews[token] = (0,*previews[token][1:])
        await self.api("visitor/create",opts,400)
        self.assertFalse(self.hub.visitors.live)

    async def test_damaged_index_isolated_from_original_library(self):
        await self.create()
        paths = self.data/"visitors.json"
        state = json.loads(paths.read_text("utf-8"))
        del state["links"][0]["paths"]
        paths.write_text(json.dumps(state),encoding="utf-8")
        await self.restart()
        self.assertIn("分享记录",self.hub.visitors.problem)
        self.assertEqual(len((await self.api("state"))["items"]),1)
        self.assertFalse(self.hub.visitors.live)
        await self.api("visitor/list",status=400)
