"""A registered Quick Tunnel isn't a usable invitation until its public gate answers."""
import asyncio
import time
import unittest
from unittest.mock import patch

import test_visitors as base


class ReadinessTests(unittest.IsolatedAsyncioTestCase):
    # Isolated real guest listener with synthetic provider events. No public network.
    asyncSetUp = base.VisitorTests.asyncSetUp
    new_hub = base.VisitorTests.new_hub
    client = base.VisitorTests.client
    api = base.VisitorTests.api
    prepare = base.VisitorTests.prepare
    backend = base.VisitorTests.backend
    create = base.VisitorTests.create
    change = base.VisitorTests.change
    shutdown = base.VisitorTests.shutdown
    restart = base.VisitorTests.restart
    login = base.VisitorTests.login

    def setUp(self):
        for target, value in (("visitors.QuickTunnel", base.FakeTunnel),
                              ("visitors.RETRY_SECONDS", 0.01)):
            fake = patch(target, value)
            fake.start()
            self.addCleanup(fake.stop)

    async def start_link(self, ttl=60):
        result = await self.create(mode="quick", ttl=ttl, publicConfirmed=True, limit=1)
        self.assertEqual(result["status"], "pending")
        self.assertEqual((result["origin"], result["url"], result["expires"]), ("", "", 0))
        self.assertEqual(result["duration"], ttl)
        return self.hub.visitors.live[result["id"]]

    async def test_delayed_dns_before_first_navigation(self):
        checking, release = asyncio.Event(), asyncio.Event()
        attempts = []

        async def delayed(origin, challenge, on_verify):
            attempts.append((origin, challenge))
            if len(attempts) < 3:
                return "dns"
            on_verify()
            checking.set()
            await release.wait()
            return "ready"

        with patch("visitors.probe", delayed):
            site = await self.start_link()
            await asyncio.wait_for(checking.wait(), 3)
            row = site.row
            # Reproduce the observed 194 s delay, longer than this 60 s grant.
            row["created"] -= 194
            row["expires"] -= 194
            site.started -= 194
            pending = (await self.api("visitor/list"))["items"][0]
            self.assertEqual(pending["phase"], "verify")
            self.assertGreaterEqual(pending["waited"], 194)
            self.assertEqual(pending["expires"], 0)
            self.assertEqual(pending["url"], "")
            self.assertFalse(site.active())
            self.assertIn(row["port"], self.hub.lib.visitor_ports)
            url = f'http://127.0.0.1:{row["port"]}/_qitai/'
            for headers in ({}, {"X-Qitai-Probe": "wrong"}):
                async with self.browser.get(url, headers=headers) as response:
                    self.assertEqual(response.status, 410)
            async with self.browser.get(url, headers={"X-Qitai-Probe": site.challenge}) as response:
                self.assertEqual(response.headers.get("X-Qitai-Probe"), site.challenge)
                self.assertIn("gate.js", await response.text())
            async with self.browser.post(url + "enter", json={"token": self.hub.visitors.token(row)},
                                         headers={"Origin": row["origin"], "X-Qitai-Guest": "1"}) as response:
                self.assertEqual(response.status, 410)
            for action in ("rotate", "update", "resume"):
                await self.api("visitor/" + action, {"id": row["id"], "ttl": 3600, "publicConfirmed": True}, 400)
            self.assertEqual((row["count"], row["visits"]), (0, 0))
            self.assertNotIn(site.challenge, (self.data/"visitors.json").read_text("utf-8"))
            before = int(time.time())
            release.set()
            await asyncio.wait_for(site.verifier, 4)
        active = (await self.api("visitor/list"))["items"][0]
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(set(attempts)), 1)
        self.assertEqual((active["status"], active["count"], active["visits"]), ("active", 0, 0))
        self.assertTrue(active["url"].startswith(row["origin"] + "/_qitai/#"))
        self.assertGreaterEqual(active["created"], before)
        self.assertEqual(active["expires"] - active["created"], 60)
        await self.login(active, host=f'127.0.0.1:{row["port"]}')
        self.assertEqual(row["count"], 1)
        await self.restart()
        self.assertEqual(self.hub.visitors.shares[row["id"]]["expires"], active["expires"])
        self.assertFalse(self.hub.visitors.live)

    async def test_timeout_releases_listener_and_quota(self):
        with patch("visitors.READY_TIMEOUT", .15), patch("visitors.probe", return_value="dns"):
            site = await self.start_link()
            await asyncio.wait_for(site.verifier, 3)
        current = self.hub.visitors.public(site.row)
        self.assertEqual(current["status"], "offline")
        self.assertEqual(current["phase"], "failed")
        self.assertIn("域名", current["diagnostic"])
        self.assertFalse(current["url"])
        self.assertFalse(site.tunnel.running)
        self.assertNotIn(site.row["port"], self.hub.lib.visitor_ports)
        await self.api("visitor/resume", {"id": site.row["id"], "publicConfirmed": True}, 400)
        await self.restart()
        self.assertFalse(self.hub.visitors.live)
        self.assertFalse(self.hub.visitors.problem)

    async def test_revoke_while_check_is_in_flight(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stalled(*args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        with patch("visitors.probe", stalled):
            site = await self.start_link()
            await asyncio.wait_for(started.wait(), 3)
            # Waiting does not hold the visitor admin lock or block unrelated shares.
            local = await self.create()
            self.assertEqual(local["status"], "active")
            revoked = await self.change(site.row, "revoke")
        self.assertTrue(cancelled.is_set() and site.verifier.done())
        self.assertEqual(revoked["status"], "revoked")
        self.assertFalse(site.tunnel.running)
        self.assertFalse(self.hub.visitors.public(site.row)["url"])

    async def test_project_disappears_before_ready(self):
        release = asyncio.Event()

        async def delayed(*args):
            await release.wait()
            return "ready"

        with patch("visitors.probe", delayed):
            site = await self.start_link()
            (self.site / "index.html").rename(self.site / "old.html")
            release.set()
            await asyncio.wait_for(site.verifier, 3)
        self.assertEqual(site.row.get("failure"), "project")
        self.assertFalse(site.tunnel.running)
        self.assertFalse(self.hub.visitors.public(site.row)["url"])

    async def test_restart_cancels_unpublished_grant(self):
        with patch("visitors.probe", return_value="gateway"):
            site = await self.start_link()
            await asyncio.sleep(.04)
            self.assertEqual(site.phase, "retry")
            await self.restart()
        result = (await self.api("visitor/list"))["items"][0]
        self.assertEqual((result["status"], result["phase"]), ("offline", "failed"))
        self.assertFalse(site.tunnel.running or result["url"])
        self.assertTrue(site.verifier.done())
        self.assertFalse(self.hub.visitors.live)
        self.assertFalse(self.hub.lib.visitor_ports)

    async def test_verification_save_failure_never_publishes(self):
        barrier = asyncio.Event()

        async def hold(*args):
            await barrier.wait()
            return "ready"

        with patch("visitors.probe", hold):
            site = await self.start_link()
            with patch.object(self.hub.visitors, "persist", side_effect=OSError):
                barrier.set()
                await asyncio.wait_for(site.verifier, 3)
        self.assertEqual(site.row["failure"], "save")
        self.assertFalse(site.tunnel.running)
        await self.restart()
        current = (await self.api("visitor/list"))["items"][0]
        self.assertEqual(current["status"], "offline")
        self.assertFalse(current["url"])

    async def test_removing_project_cancels_pending(self):
        with patch("visitors.probe", return_value="dns"):
            site = await self.start_link()
            await self.hub.visitors.invalidate(self.project)
            self.assertFalse(site.tunnel.running)
            self.assertTrue(site.verifier.done())
            self.assertEqual(self.hub.visitors.status(site.row), "revoked")
            self.assertNotIn(site.row["port"], self.hub.lib.visitor_ports)

    async def test_backend_resume_does_not_extend_original_deadline(self):
        data = await base.VisitorTests.public_options(self, ttl=900)
        initial = (await self.api("visitor/create", data))["item"]
        active = await base.published(self, initial)
        manager = self.hub.visitors
        await manager._stop(active["id"])
        raw = manager.shares[active["id"]]
        raw["created"] -= 194
        raw["expires"] -= 194
        deadline = raw["expires"]
        pending = await self.change(active, "resume", serviceConfirmed=True, publicConfirmed=True)
        self.assertEqual(pending["expires"], deadline)
        self.assertFalse(pending["unpublished"])
        resumed = await base.published(self, pending)
        self.assertEqual(resumed["expires"], deadline)
        self.assertTrue(resumed["verified"])
        self.assertNotEqual(resumed["url"], active["url"])
