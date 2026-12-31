"""No public DNS, user data or account is needed for official share tests."""
import asyncio
import json
import ssl
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import official
import test_visitors as base
from control.rpc import dispatch


class Pilot(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = base.VisitorTests.asyncSetUp
    new_hub = base.VisitorTests.new_hub
    client = base.VisitorTests.client
    api = base.VisitorTests.api
    prepare = base.VisitorTests.prepare
    create = base.VisitorTests.create
    shutdown = base.VisitorTests.shutdown
    restart = base.VisitorTests.restart

    def configure(self):
        folder = self.hub.visitors.official_dir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.json").write_text(json.dumps(
            dict(schema=1, enabled=True, domain="pilot.example.org", control="local")))
        stub = patch("visitors.cloudflared_available", return_value=True)
        stub.start()
        self.addCleanup(stub.stop)
        return folder

    async def test_disabled_and_invalid_input(self):
        self.assertFalse((await self.api("visitor/preview", self.unshared))["official"])
        args = {**await self.prepare(), "mode": "quick", "publicConfirmed": True,
                "provider": "official", "ttl": 900, "limit": 1}
        with self.assertRaises(ValueError):
            await self.hub.visitors.create(args)
        folder = self.configure()
        self.assertFalse((await self.api("visitor/preview", self.unshared))["official"])
        with patch("official.control") as denied:
            with self.assertRaises(ValueError):
                await self.hub.visitors.create(args)
            denied.assert_not_called()
        self.assertFalse(list(folder.glob("*.route")))
        with patch("official.supports", return_value=True):
            self.assertTrue((await self.api("visitor/preview", self.unshared))["official"])
        for key, value in [("mode", "direct"), ("provider", "unknown"), ("ttl", 7201), ("limit", 0),
                           ("limit", 11), ("limit", True), ("download", True), ("publicConfirmed", False),
                           ("ip", "192.168.1.1"), ("origin", "https://wrong.example")]:
            with patch("official.supports", return_value=True), \
                    self.assertRaises(ValueError), patch("official.control") as call:
                await self.hub.visitors.create({**args, key:value})
            call.assert_not_called()
        (folder / "disabled").touch()
        self.assertIsNone(official.config(folder))
        self.assertFalse(self.hub.visitors.live)

    def test_binding_preflight_and_project_cap(self):
        folder = self.configure()
        cfg = dict(official.config(folder), provision=True)
        (folder / "config.json").write_text(json.dumps(cfg))
        source = official.binding("demo", "current")
        other = official.binding("demo", "replacement")
        host = "qt-1234567890abcdef.pilot.example.org"
        uid = "b8fa3950-3aec-4f2c-b20d-939a8272ed53"
        (folder / (source + ".route")).write_text(host)
        (folder / (source + ".json")).write_text(json.dumps(dict(TunnelID=uid)))
        ready = folder / (source + ".ready")
        ready.write_text(uid + " " + host + ".invalid")
        self.assertFalse(official.supports(folder, source))
        ready.write_text(uid + " " + host)
        home = folder / "home"
        cert = home / ".cloudflared" / "cert.pem"
        with patch.object(official.Path, "home", return_value=home):
            self.assertTrue(official.supports(folder, source))
            self.assertFalse(official.supports(folder, other))
            cert.parent.mkdir(parents=True)
            cert.touch()
            self.assertTrue(official.supports(folder, other))
            for n in range(11):
                (folder / (f"{n:064x}.route")).touch()
            self.assertFalse(official.supports(folder, other))
            self.assertTrue(official.supports(folder, source))

    async def test_heartbeat_denied_stops_existing_connector(self):
        folder = self.configure()
        tunnel = official.OfficialTunnel(28080, folder, "a" * 64, 900, 1)
        self.addAsyncCleanup(tunnel.close)
        tunnel._valid_until = time.monotonic() + 85
        with patch.object(tunnel._stop, "wait", side_effect=asyncio.TimeoutError), \
                patch("official.control", side_effect=ValueError("denied")) as renew:
            await asyncio.wait_for(tunnel._heartbeat(), timeout=2)
        renew.assert_awaited_once_with(tunnel.folder, tunnel.cfg, "renew", lease=tunnel.lease)
        self.assertTrue(tunnel._stop.is_set())
        self.assertFalse(tunnel.running)

    async def test_isolated_origin_and_explicit_revocation(self):
        self.configure()
        host = "qt-1234567890abcdef.pilot.example.org"

        async def start(tunnel):
            tunnel._valid_until = time.monotonic() + 10
            return "https://" + host

        with patch("official.supports", return_value=True), \
                patch.object(official.OfficialTunnel, "start", start), \
                patch.object(official.OfficialTunnel, "running", property(lambda t: not t._stop.is_set())):
            args = dict(mode="quick", ttl=900, limit=2, publicConfirmed=True, provider="official")
            row = await base.published(self, await self.create(**args))
            self.assertEqual(row["provider"], "official")
            site = self.hub.visitors.live[row["id"]]
            ctx = ssl.create_default_context(cafile=str(official.Path(site.tunnel._work.name) / "guest.pem"))
            local = "https://127.0.0.1:" + str(row["port"])
            h = {"Host": host, "X-Forwarded-Proto": "https"}
            for changed, status in [({}, 200), ({"Host": "unrelated.example"}, 403),
                                    ({"X-Forwarded-Proto": "http"}, 403)]:
                async with self.browser.get(local + "/_qitai/", headers={**h, **changed}, ssl=ctx) as resp:
                    self.assertEqual(resp.status, status)
            token = urlsplit(row["url"]).fragment
            h.update({"Origin":row["origin"], "X-Qitai-Guest":"1"})
            for action in ("info", "enter"):
                async with self.browser.post(local + "/_qitai/" + action, json={"token": token},
                                             headers=h, ssl=ctx) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(site.row["count"], int(action == "enter"))
                    if action == "enter":
                        self.assertIn("Secure", resp.headers["Set-Cookie"])
                        self.assertEqual(resp.headers["CDN-Cache-Control"], "no-store")
                        self.assertLessEqual(int(resp.cookies[site.cookie]["max-age"]), 900)
                        self.assertGreater(int(resp.cookies[site.cookie]["max-age"]), 0)
            with self.assertRaises(ValueError):
                await self.hub.visitors.create({**await self.prepare(), **args})
            for op in ("rotate", "resume", "update"):
                with self.assertRaises(ValueError):
                    await self.hub.visitors.api(op, {"id":row["id"], "publicConfirmed":True})
            await self.hub.visitors.api("revoke", {"id": row["id"]})
            self.assertFalse(self.hub.visitors.live)
        await self.restart()
        self.assertFalse(self.hub.visitors.problem)
        self.assertEqual((await self.api("visitor/list"))["items"][0]["status"], "revoked")

    async def test_lease_and_failure_cleanup(self):
        folder = self.configure()
        with patch("official.supports", return_value=True), patch("official.preflight"), self.assertRaises(ValueError):
            await self.hub.visitors.create(dict(await self.prepare(), mode="quick", ttl=300, limit=1,
                                                publicConfirmed=True, provider="official"))
        self.assertFalse(self.hub.visitors.live)
        for idx in range(2):
            await official.control(folder, official.config(folder), "acquire",
                                   lease=str(idx) * 32, ttl=60, limit=1)
        self.assertEqual(dispatch({"action":"status"}, folder), "ok")
        self.assertEqual(dispatch({"action":"release","lease":"a"*32,"url":"x"}, folder), "invalid")
        self.assertEqual(dispatch({"action":"acquire","ttl":90,"limit":2,"lease":"a"*32},folder),"quota")
        (folder / "disabled").touch()
        self.assertEqual(dispatch({"action":"status"}, folder), "disabled")

    def test_hostname_and_burst(self):
        name = "https://qt-1234567890abcdef.pilot.example.org"
        self.assertTrue(official.valid_origin(name, "pilot.example.org"))
        for suffix in ("/","@example.com",":443","#foo",".evil.com","?test"):
            self.assertFalse(official.valid_origin(name + suffix, "pilot.example.org"))
        budget = official.GuestBudget()
        for _ in range(30):
            self.assertTrue(budget.allow("/_qitai/enter"))
        self.assertFalse(budget.allow("/_qitai/enter"))
        self.assertTrue(budget.allow("/_qitai/info"))
        budget.inflight = 24
        self.assertFalse(budget.allow("/"))
