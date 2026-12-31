"""Paired devices need an explicit, project-bound grant for every guest link."""
import unittest
from unittest.mock import patch

import test_visitors as base


class PhoneShareTests(unittest.IsolatedAsyncioTestCase):
    client = base.VisitorTests.client
    new_hub = base.VisitorTests.new_hub
    shutdown = base.VisitorTests.shutdown
    restart = base.VisitorTests.restart
    api = base.VisitorTests.api
    login = base.VisitorTests.login
    prepare = base.VisitorTests.prepare
    create = base.VisitorTests.create
    backend = base.VisitorTests.backend

    async def asyncSetUp(self):
        await base.VisitorTests.asyncSetUp(self)
        self.item = dict(id=self.project, name="Demo", kind="static", path=str(self.site), shared=True)
        await self.api("save", self.item)
        await self.api("share", {"ip": base.OTHER})
        self.phone = await self.pair()
        self.peer = await self.pair()
        self.options = await self.api("visitor/permissions", self.unshared)
        self.device = self.hub.state["devices"][0]["id"]

    async def pair(self):
        invite = await self.api("invite")
        return (await self.api("pair", {"code": invite["token"]}, phone=""))["token"]

    async def grant(self, scope="private", status=200, **changes):
        request = dict(id=self.project, device=self.device, source=self.options["source"],
                       scope=scope, confirmed=True, publicConfirmed=scope == "public")
        return await self.api("visitor/authorize", {**request, **changes}, status=status)

    async def call(self, action, body=None, status=200, phone=None):
        return await self.api("visitor/phone-" + action, body or self.unshared, status, phone or self.phone)

    async def draft(self):
        result = await self.call("preview")
        self.assertEqual([r["ip"] for r in result["addresses"]], [base.OTHER])
        return dict(id=self.project, preview=result["preview"], ttl=900, limit=1, mode="direct", ip=base.OTHER)

    async def test_pairing_does_not_delegate(self):
        await self.call("preview", status=400)
        await self.call("permissions", status=403)
        await self.api("visitor/authorize", self.unshared, phone=self.phone, status=403)
        await self.grant("public", publicConfirmed=False, status=400)
        await self.grant(confirmed=False, status=400)
        await self.grant(source="stale", status=400)
        await self.grant()
        self.assertFalse((await self.call("preview"))["quick"])
        await self.call("preview", status=400, phone=self.peer)
        draft = await self.draft()
        for bad in (dict(mode="fixed"), dict(mode="quick", publicConfirmed=True), dict(ip=base.LOOP),
                    dict(download=True)):
            await self.call("create", {**draft, **bad}, status=403)
        for bad in (dict(ttl=0), dict(ttl=86401), dict(limit=True), dict(limit=21), dict(limit=0)):
            await self.call("create", {**draft, **bad}, status=400)
        await self.api("visitor/create", draft, status=400)
        draft["preview"] = (await self.prepare())["preview"]
        await self.call("create", draft, status=400)

    async def test_guest_and_revocation(self):
        await self.grant()
        own = await self.create()
        link = (await self.call("create", await self.draft()))["item"]
        self.assertTrue(link["fromPhone"])
        await self.login(link)
        async with self.browser.get(link["origin"]) as response:
            self.assertIn("example", await response.text())
        self.assertEqual(len((await self.call("list"))["items"]), 1)
        self.assertEqual((await self.call("list", phone=self.peer))["items"], [])
        await self.call("revoke", dict(id=own["id"]), status=403)
        await self.call("revoke", dict(id=link["id"]), phone=self.peer, status=403)
        await self.api("visitor/update", dict(id=link["id"], ttl=0), status=400)
        await self.restart()
        self.assertEqual((await self.call("list"))["items"][0]["id"], link["id"])
        await self.call("revoke", dict(id=link["id"]))
        self.assertNotIn(link["id"], self.hub.visitors.live)
        self.assertIn(own["id"], self.hub.visitors.live)

    @patch("visitors.cloudflared_available", return_value=True)
    @patch("visitors.QuickTunnel", base.FakeTunnel)
    async def test_public_grant_and_downgrade(self, _available):
        await self.grant("public")
        self.assertTrue((await self.call("preview"))["quick"])
        req = dict(await self.draft(), mode="quick", ip=base.LOOP)
        await self.call("create", req, status=400)
        req.update(await self.draft())
        req.update(mode="quick", ip=base.LOOP, publicConfirmed=True)
        link = (await self.call("create", req))["item"]
        link = await base.published(self, link)
        self.assertTrue(link["url"].startswith("https://temporary-"))
        await self.login(link, host=base.urlsplit(link["url"]).netloc)
        await self.grant("private")
        self.assertNotIn(link["id"], self.hub.visitors.live)
        self.assertEqual((await self.call("list"))["items"], [])
        await self.grant("public")
        self.assertEqual((await self.call("list"))["items"], [])

    async def test_device_and_project_revocation(self):
        await self.grant()
        first = (await self.call("create", await self.draft()))["item"]
        await self.api("save", {**self.item, "shared": False})
        self.assertNotIn(first["id"], self.hub.visitors.live)
        await self.api("save", self.item)
        await self.call("preview", status=400)
        await self.grant()
        second = (await self.call("create", await self.draft()))["item"]
        await self.api("revoke", dict(id=self.device))
        self.assertNotIn(second["id"], self.hub.visitors.live)
        await self.call("list", status=401)

    async def test_public_service_needs_two_confirmations_and_dedicated_port(self):
        request = await base.VisitorTests.public_options(self)
        await self.api("save", dict(id=self.key, kind="service", name="Backend", url=self.address, shared=True))
        info = await self.api("visitor/permissions", dict(id=self.key))
        await self.grant("public", id=self.key, source=info["source"])
        preview = await self.call("preview", dict(id=self.key))
        self.assertTrue(preview["quick"])
        request["preview"] = preview["preview"]
        for field in ("serviceConfirmed", "publicConfirmed"):
            await self.call("create", {**request, field: False}, status=400)
        row = (await self.call("create", request))["item"]
        row = await base.published(self, row)
        self.assertTrue(row["singleUse"])
        await base.VisitorTests.enter_public(self, row)
        await self.call("revoke", dict(id=row["id"]))
        self.assertNotIn(row["id"], self.hub.visitors.live)

    async def test_managed_services_cannot_receive_public_permission(self):
        await self.backend()
        config = self.hub.lib.find(self.key)["config"]
        await self.api("save", dict(id=self.key, kind="service", name="Backend", url=self.address,
                                    script=config["script"], runtime="python", trusted=True, shared=True))
        meta = await self.api("visitor/permissions", dict(id=self.key))
        self.assertTrue(meta["enabled"])
        self.assertFalse(meta["public"])
        await self.grant("public", id=self.key, source=meta["source"], status=400)
