"""Connection diagnostics are local, read-only and contain only coarse states."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import unused_port

from server import Hub, LOOP, VERSION, fingerprint


LAN = "192.168.77.234"
PRIVATE = "100.64.61.209"
ROWS = [dict(ip=LAN, label="device-secret"), dict(ip=PRIVATE, label="network-secret")]


class Support(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        hub = self.hub = Hub(data=root / ".state", port=unused_port())
        self.addAsyncCleanup(hub.close)
        hub.mobile.universal = root / "secret.apk"
        hub.distribution.addresses = lambda: ROWS
        self.token = "not-a-real-token"
        self.request = SimpleNamespace(headers={"X-Device": self.token})
        self.device = dict(id="device-id-secret", name="secret-name", digest=fingerprint(self.token),
                           since=int(time.time()) - 200, expires=int(time.time()) + 300)

    async def check(self):
        return await self.hub.api(self.request, LOOP, "ops/support", {"raw": True, "token": self.token})

    async def test_only_desktop_may_request_a_report(self):
        with self.assertRaises(web.HTTPUnauthorized):
            await self.hub.api(self.request, LAN, "ops/support", {})
        self.hub.state["devices"] = [self.device]
        with self.assertRaises(web.HTTPForbidden):
            await self.hub.api(self.request, LAN, "ops/support", {})
        self.assertEqual((await self.check())["edition"], "source")

    async def test_report_is_an_allowlist_not_a_filtered_log(self):
        h = self.hub
        h.state.update(address=LAN, devices=[self.device], roots=["private drive"],
                       items=[dict(id="private-id", name="Private project", shared=True,
                                   config=dict(url="https://example.com/secret"))])
        h.maintenance.seen(self.device, "manifest-served", {"id": "private-id"})
        h.tail.active = h.tail.desired = PRIVATE
        h.invite = dict(token="secret", code="38129014", attempts=2, expires=int(time.time()) + 300)
        h.mobile.universal.write_bytes(b"test")
        h.failure = "a sensitive exception"
        before = deepcopy((h.state, h.invite))
        with patch.dict(h.managers, {LAN: object(), PRIVATE: object()}), patch("desktop.BUNDLED", True), \
             patch.object(h.lib, "save", side_effect=AssertionError("read only")), \
             patch.object(h, "share", side_effect=AssertionError("must never change the listener")), \
             patch.object(h.ops, "summary", side_effect=AssertionError("do not inspect individual projects")):
            self.assertEqual(await self.check(), dict(
                edition="bundle", version=VERSION, network="both", access="lan", secondary="ready",
                discovery="manual", invitation="valid", pairing="recent", projects="shared", apk="available"))
        self.assertEqual(before, (h.state, h.invite))

    async def test_network_changes_discovery_and_fallback(self):
        h = self.hub
        self.assertEqual((await self.check())["access"], "off")
        h.state["address"] = LAN
        self.assertEqual((await self.check())["access"], "stopped")
        h.tail.desired = PRIVATE
        h.distribution.addresses = lambda: [ROWS[1]]
        with patch.dict(h.managers, {LAN: object(), PRIVATE: object()}):
            status = await self.check()
            self.assertEqual((status["network"], status["access"], status["secondary"]),
                             ("private", "changed", "waiting"))
            h.state["address"] = PRIVATE
            self.assertEqual((await self.check())["access"], "private")
            h.state["address"] = LAN
            h.distribution.addresses = lambda: [ROWS[0]]
            with patch.object(h, "discovery", SimpleNamespace(active=True)):
                self.assertEqual((await self.check())["discovery"], "ready")
        h.distribution.addresses = lambda: [dict(ip="127.0.0.1"), dict(ip="203.0.113.222"), None, {}]
        self.assertEqual((await self.check())["network"], "none")
        h.distribution.current = "1.2.3/secret"
        with patch.object(h.distribution, "addresses", side_effect=OSError("secret path")):
            status = await self.check()
            self.assertEqual((status["version"], status["access"], status["network"]), ("", "unknown", "unknown"))
            self.assertNotIn("secret", str(status))

    async def test_expired_or_consumed_invites_and_inactive_devices(self):
        h = self.hub
        now = int(time.time())
        self.assertEqual((await self.check())["invitation"], "none")
        self.assertEqual((await self.check())["projects"], "empty")
        h.invite = dict(code="12344321", attempts=1, expires=now - 1)
        h.state.update(items=[dict(shared=False)], devices=[self.device])
        self.assertEqual((await self.check())["projects"], "private")
        self.assertEqual((await self.check())["invitation"], "expired")
        h.invite.update(attempts=0, expires=now + 300)
        self.assertEqual((await self.check())["invitation"], "expired")
        self.assertEqual((await self.check())["pairing"], "paired")
        h.maintenance.activity[self.device["id"]] = dict(seen=now - 76)
        self.assertEqual((await self.check())["pairing"], "paired")
        self.device["expires"] = now - 1
        self.assertEqual((await self.check())["pairing"], "none")
