"""Public backend proxy boundary with two disposable loopback origins, no tunnel."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from multidict import CIMultiDict

from services import service_config
from visitor_service import GuestService, _listener, _manager_response, psutil, public_listener


class PublicListenerTests(unittest.TestCase):
    def test_public_requires_one_identifiable_loopback_owner(self):
        def listener(ip, pid=os.getpid() + 1):
            return SimpleNamespace(status=psutil.CONN_LISTEN, pid=pid,
                                   laddr=SimpleNamespace(port=5173, ip=ip))

        loop = listener("127.0.0.1")
        with patch.object(psutil, "net_connections") as sockets, patch.object(psutil, "Process") as owner:
            sockets.return_value = [loop, listener("::1")]
            self.assertIs(_listener("127.0.0.1", 5173, public=True), owner.return_value)
            self.assertIs(_listener("::1", 5173, public=True), owner.return_value)
            self.assertIs(public_listener({"config": service_config("localhost:5173")}), owner.return_value)
            sockets.return_value = [listener("::1")]
            self.assertIs(public_listener({"config": service_config("localhost:5173")}), owner.return_value)
            self.assertIsNone(public_listener({"config": service_config("127.0.0.1:5173")}))
            for extra in [listener("0.0.0.0"), listener("::"), listener("192.0.2.1"),
                          listener("::1", os.getpid() + 2), listener("127.0.0.1", None)]:
                sockets.return_value = [loop, extra]
                with self.subTest(extra=extra):
                    self.assertIsNone(_listener("127.0.0.1", 5173, public=True))
            for pid in (0, None, os.getpid()):
                sockets.return_value = [listener("127.0.0.1", pid)]
                self.assertIsNone(_listener("127.0.0.1", 5173, public=True))
            sockets.return_value = [listener("0.0.0.0")]
            self.assertIs(_listener("127.0.0.1", 5173), owner.return_value)
            self.assertIsNone(_listener("127.0.0.1", 5173, public=True))

    def test_no_false_manager_match_from_generic_headers(self):
        from server import guard_headers
        from asyncio import run
        response = web.Response()
        run(guard_headers(SimpleNamespace(path="/"), response))
        response.headers.pop("X-Qitai-Manager", None)
        self.assertTrue(_manager_response(response.headers))
        response.headers.pop("Content-Security-Policy")
        self.assertFalse(_manager_response(response.headers))


class PublicServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.probe_headers = {}
        self.probe_status = 405
        backend = web.Application()
        backend.router.add_route("*", "/{path:.*}", self.application)
        self.server = TestServer(backend)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        self.origin = str(self.server.make_url("/")).rstrip("/")
        self.item = dict(config=service_config(self.origin), id="demo")
        self.row = dict(origin="https://show.example.invalid", mode="quick", generation="first")
        self.active = True
        self.owner = SimpleNamespace(
            lib=SimpleNamespace(port=8787, visitor_ports=set(), state={"items": []}),
            services=SimpleNamespace(start=AsyncMock(), access={}, upstream=lambda item: item["config"]))
        # The fixture intentionally lives in this test process. Only replace
        # the OS process lookup, retaining real HTTP and WS connections.
        listener = patch("visitor_service._listener", return_value=object())
        self.listener = listener.start()
        self.addCleanup(listener.stop)
        self.client = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        self.addAsyncCleanup(self.client.close)

    async def application(self, request):
        self.events.append((request.method, request.raw_path, dict(request.headers)))
        if request.method == "HEAD":
            return web.Response(status=self.probe_status, headers=self.probe_headers)
        if request.path == "/local":
            raise web.HTTPFound(self.origin + "/app?from=demo#tab")
        if request.path == "/other":
            raise web.HTTPFound("https://other.example.invalid/")
        if request.path == "/socket":
            ws = web.WebSocketResponse(protocols=("chat.v1",))
            await ws.prepare(request)
            await ws.send_json(dict(request.cookies))
            await ws.close()
            return ws
        response = web.json_response(dict(cookies=dict(request.cookies), body=await request.text()),
                                     headers={"Access-Control-Allow-Origin": "*", "Refresh": "1;url=/other"})
        response.set_cookie("session", "opaque", path="/app", domain="example.invalid")
        return response

    async def start(self):
        proxy = await GuestService.start(self.owner, self.item, public=True)
        self.addAsyncCleanup(proxy.close)

        async def route(request):
            return await proxy.forward(request, self.row, lambda: self.active)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", route)
        server = TestServer(app)
        # Match server.bind: the public proxy must inspect Content-Encoding
        # before any optional decoder (such as Brotli) touches the body.
        await server.start_server(auto_decompress=False)
        self.addAsyncCleanup(server.close)
        self.url = server.make_url
        return proxy

    async def test_no_launch_or_contact_for_script_or_unverifiable_owner(self):
        self.item["config"]["script"] = "not-an-entry"
        with self.assertRaisesRegex(ValueError, "独立展示"):
            await self.start()
        self.owner.services.start.assert_not_awaited()
        self.item["config"].pop("script")
        self.listener.return_value = None
        with self.assertRaisesRegex(ValueError, "仅监听"):
            await self.start()
        self.assertFalse(self.events)

    async def test_preview_process_changed_before_head(self):
        with self.assertRaisesRegex(ValueError, "重新预览"):
            await GuestService.start(self.owner, self.item, public=True, expected_listener=object())
        self.assertFalse(self.events)

    async def test_probe_rejects_manager_and_does_not_follow_redirects(self):
        self.probe_headers = {"X-Qitai-Manager": "1"}
        with self.assertRaisesRegex(ValueError, "管理服务"):
            await self.start()
        self.probe_headers = {"Location": self.origin + "/other"}
        self.probe_status = 302
        await self.start()
        self.assertEqual([(m, p) for m, p, h in self.events], [("HEAD", "/"), ("HEAD", "/")])
        self.assertNotIn("Cookie", self.events[-1][2])
        self.assertNotIn("Authorization", self.events[-1][2])

    async def test_https_origin_and_application_cookie_boundary(self):
        await self.start()
        headers = {"Origin": self.row["origin"], "Cookie": "__Host-qtapp_first_user=ok; __Host-qtapp_old_user=old; qtapp_first_user=no; qtvisit_x=no",
                   "X-Qitai": "1", "X-Device": "device", "Authorization": "external", "CF-Connecting-IP": "a",
                   "X-Forwarded-For": "a", "Forwarded": "b", "X-Forwarded-Host": "c", "X-Forwarded-Proto": "https"}
        async with self.client.post(self.url("/api/check?a=1&a=2"), headers=headers, data="demo") as result:
            self.assertEqual(result.status, 200)
            self.assertEqual(await result.json(), {"cookies": {"user": "ok"}, "body": "demo"})
            self.assertNotIn("Refresh", result.headers)
            self.assertNotIn("Access-Control-Allow-Origin", result.headers)
            cookie = result.cookies["__Host-qtapp_first_session"]
            self.assertEqual(cookie["path"], "/")
            self.assertTrue(cookie["secure"] and cookie["httponly"])
            self.assertEqual(cookie["samesite"], "Strict")
            self.assertFalse(cookie["domain"])
        method, path, received = self.events[-1]
        self.assertEqual((method, path), ("POST", "/api/check?a=1&a=2"))
        self.assertEqual(received["Origin"], self.origin)
        self.assertEqual(received["Cookie"], "user=ok")
        self.assertEqual("http://" + received["Host"], self.origin)
        self.assertFalse((headers.keys() - {"Origin", "Cookie"}) & received.keys())
        async with self.client.get(self.url("/local"), allow_redirects=False) as result:
            self.assertEqual(result.headers["Location"], self.row["origin"] + "/app?from=demo#tab")
        async with self.client.get(self.url("/other"), allow_redirects=False) as result:
            self.assertEqual(result.status, 502)

    async def test_public_post_budget_and_encoding(self):
        await self.start()
        headers = {"Origin": self.row["origin"]}
        with patch("visitor_service.BODY_LIMIT", 10):
            async with self.client.post(self.url("/form"), data=b"a"*10, headers=headers) as result:
                self.assertEqual(result.status, 200)
            async with self.client.post(self.url("/form"), data=b"a"*11, headers=headers) as result:
                self.assertEqual(result.status, 413)
            for coding in ("br", "gzip", "deflate"):
                with self.subTest(coding=coding):
                    headers["Content-Encoding"] = coding
                    async with self.client.post(self.url("/form"), data=b"", headers=headers) as result:
                        self.assertEqual(result.status, 415)
                    # Only the initial HEAD probe and the first POST reached the app.
                    self.assertEqual([event[0] for event in self.events], ["HEAD", "POST"])

    async def test_public_requires_https_and_the_approved_mode(self):
        await self.start()
        for mode, origin in (("direct", self.origin), ("quick", self.origin),
                             ("fixed", self.row["origin"])):
            self.row.update(mode=mode, origin=origin)
            async with self.client.get(self.url("/")) as result:
                self.assertEqual(result.status, 403)
        self.assertEqual(len(self.events), 1)

    async def test_reject_wrong_origin_or_stale_access_before_proxying(self):
        proxy = await self.start()
        origin = self.row["origin"]
        for headers in ({}, {"Origin": "null"}, {"Origin": self.origin}, {"Origin": origin.replace("https", "http")},
                        {"Origin": origin, "Sec-Fetch-Site": "cross-site"},
                        CIMultiDict([("Origin", origin), ("Origin", origin)])):
            async with self.client.post(self.url("/submit"), headers=headers) as result:
                self.assertEqual(result.status, 403)
        self.active = False
        async with self.client.get(self.url("/")) as result:
            self.assertEqual(result.status, 410)
        self.assertEqual(len(self.events), 1)
        self.listener.return_value = object()
        self.assertFalse(await proxy.check())

    async def test_grant_expires_while_opening_upstream_connection(self):
        self.probe_headers = {"Connection": "close"}
        proxy = await self.start()

        async def expire_during_check():
            self.active = False
            return True

        with patch.object(proxy, "check", side_effect=expire_during_check) as check:
            async with self.client.post(self.url("/change"), data="demo",
                                        headers={"Origin": self.row["origin"]}) as response:
                self.assertEqual(response.status, 410)
            check.assert_awaited_once()
            self.active = True
            with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
                await self.client.ws_connect(self.url("/socket"), origin=self.row["origin"])
            self.assertEqual(refused.exception.status, 410)
        self.assertEqual([m for m, path, headers in self.events], ["HEAD"])

    async def test_websocket_rewrites_origin_and_scopes_credentials(self):
        await self.start()
        with self.assertRaises(aiohttp.WSServerHandshakeError) as refused:
            await self.client.ws_connect(self.url("/socket"), origin=self.origin)
        self.assertEqual(refused.exception.status, 403)
        with self.assertRaises(aiohttp.WSServerHandshakeError) as redirect:
            await self.client.ws_connect(self.url("/other"), origin=self.row["origin"])
        self.assertEqual(redirect.exception.status, 502)
        ws_headers = {"Cookie": "__Host-qtapp_first_user=ok; __Host-qtapp_old_user=no; qtvisit_x=no", "Authorization": "no"}
        async with self.client.ws_connect(self.url("/socket"), origin=self.row["origin"],
                                          headers=ws_headers, protocols=("chat.v1",)) as ws:
            self.assertEqual(ws.protocol, "chat.v1")
            self.assertEqual(await ws.receive_json(timeout=3), {"user": "ok"})
        self.assertNotIn("Authorization", self.events[-1][2])
        self.assertEqual(self.events[-1][2]["Origin"], self.origin)
