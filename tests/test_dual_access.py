"""A secondary, verified listener must never change or re-pair the original device."""
import unittest
from unittest.mock import patch

from test_hub import HubTests as _Fixture, PHONE

OTHER = "127.0.0.3"


class TailTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _Fixture.asyncSetUp
    new_hub = _Fixture.new_hub
    close_hub = _Fixture.close_hub
    api = _Fixture.api
    pair = _Fixture.pair
    add_static = _Fixture.add_static

    async def secondary(self, action, data, token, status=200):
        origin = f"http://{OTHER}:{self.port}"
        headers = {"Origin": origin, "X-Device": token, "X-Qitai": "1"}
        async with self.browser.post(origin + "/api/" + action, json=data, headers=headers) as res:
            self.assertEqual(res.status, status, await res.text())
            if res.content_type == "application/json":
                return await res.json()

    async def test_both_addresses_restart_revoke_and_disable(self):
        device = await self.pair()
        item = await self.add_static()
        opts = dict(enabled=True, primary=PHONE, ip=OTHER)
        await self.api("distribution/dual", opts, phone=device, status=403)
        await self.api("distribution/dual", opts, status=400)
        self.assertFalse(self.hub.tail.path.exists())
        original = self.hub.lib.path.read_bytes()
        ready = dict(status="ready", ip=OTHER)
        with patch("distribution.TailAccess._eligible", return_value=True), patch(
                "distribution.tail_status", return_value=ready) as lookup:
            await self.api("distribution/dual", dict(opts, primary=OTHER), status=400)
            result = await self.api("distribution/dual", opts)
            self.assertEqual((result["extra"], result["selected"]), (OTHER, PHONE))
            self.assertEqual(original, self.hub.lib.path.read_bytes())
            await self.hub.close()
            self.hub = self.new_hub()
            await self.hub.start()
            self.assertEqual(self.hub.tail.active, OTHER)
            self.assertEqual((await self.api("state", phone=device))["alternate"]["address"], f"{OTHER}:{self.port}")
            await self.secondary("state", {}, "", 401)
            await self.secondary("mobile/routes", {}, "", 401)
            expected = [dict(address=f"{PHONE}:{self.port}", tail=False),
                        dict(address=f"{OTHER}:{self.port}", tail=True)]
            self.assertEqual((await self.api("state", phone=device))["routes"], expected)
            self.assertEqual(await self.secondary("mobile/routes", {}, device), {"routes": expected})
            self.assertEqual(await self.api("mobile/routes", phone=device), {"routes": expected})
            invite = await self.api("invite")
            await self.secondary("pair", {"code": invite["code"]}, "", 403)
            self.assertEqual(len(self.hub.state["devices"]), 1)
            res = await self.secondary("state", {}, device)
            self.assertEqual(res["alternate"], dict(address=f"{PHONE}:{self.port}", tail=False))
            self.assertNotIn("devices", res)
            await self.secondary("mobile/watch", dict(active=0, version=0), device)
            manifest = await self.secondary("offline/manifest", dict(item, nonce="ab"*16), device)
            self.assertTrue(manifest["signature"])
            link = (await self.secondary("open", item, device))["url"]
            async with self.browser.get(link) as page:
                self.assertEqual(await page.text(), self.page)
                root = str(page.url)
            await self.api("progress/config", dict(item, enabled=True, confirm=True))
            async with self.browser.post(root+"__qitai_progress", json={}, headers={
                    "Origin":root[:-1], "X-Qitai-Sync":"1"}) as res:
                self.assertEqual(res.status, 200)
            await self.api("open", item, phone=device)
            lookup.return_value = dict(ip="", status="offline")
            await self.hub.tail.reconcile()
            self.assertNotIn(OTHER, self.hub.managers)
            self.assertEqual((await self.api("mobile/routes", phone=device))["routes"], expected[:1])
            self.assertIn((PHONE, item["id"]), self.hub.sites)
            self.assertNotIn((OTHER, item["id"]), self.hub.sites)
            lookup.return_value = dict(ip="100.65.1.4", status="ready")
            await self.hub.tail.reconcile()
            self.assertFalse(self.hub.tail.active)
            lookup.return_value = ready
            await self.hub.tail.reconcile()
            self.assertEqual(self.hub.tail.active, OTHER)
            await self.secondary("open", item, device)
            await self.api("revoke", dict(id=self.hub.state["devices"][0]["id"]))
            self.assertFalse(self.hub.sites)
            await self.secondary("mobile/routes", {}, device, 401)
            await self.secondary("state", {}, device, 401)
            await self.api("distribution/dual", {"enabled":False})
            self.assertNotIn(OTHER, self.hub.managers)
            self.assertIn(PHONE, self.hub.managers)
            self.assertFalse(self.hub.tail.path.exists())
            await self.api("distribution/dual", opts)
            await self.api("share", {"ip":""})
            self.assertEqual(set(self.hub.managers), {"127.0.0.1"})
            self.assertFalse(self.hub.tail.desired)
            self.assertFalse(self.hub.tail.path.exists())


del _Fixture
