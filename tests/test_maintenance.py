"""Desktop maintenance and retention tests with only throwaway libraries."""
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import unused_port

import server


class MaintenanceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.hub = server.Hub(data=self.root/".state", port=unused_port())
        self.lib = self.hub.lib
        self.history = self.hub.maintenance.history
        self.addr = server.LOOP
        self.req = type("Request", (), {"headers": {}})()
        self.file = self.root/"自测.html"
        self.file.write_text("<title>示例</title>", "utf8")

    def add(self, **cfg):
        item = self.lib.build(cfg or dict(kind="static", path=str(self.file), shared=True), True)
        self.lib.replace(item)
        return item

    async def call(self, action, **data):
        return await self.hub.api(self.req, server.LOOP, "health/"+action, data)

    async def test_preview_restore_preserves_new_items_and_device_revocation(self):
        item = self.add()
        self.lib.state["devices"] = [dict(id="a", digest="do-not-archive", expires=time.time()+60)]
        key = (await self.call("backup"))["id"]
        self.assertNotIn("do-not-archive", (self.history.root/(key+".json")).read_text("utf8"))
        self.lib.state["devices"] = []
        old_port = item["port"]
        self.lib.replace(self.lib.build(dict(name="覆盖",shared=False), True, item))
        new = self.add(kind="link",url="https://example.invalid/")
        report = await self.call("preview",id=key)
        self.assertEqual(report["retained"], 1)
        await self.call("restore",id=key,confirm=True,revision=report["revision"])
        current = self.lib.find(item["id"])
        self.assertFalse(current["shared"])
        self.assertEqual(current["name"],item["name"])
        self.assertEqual(current["port"], old_port)
        self.assertEqual(self.lib.find(new["id"]),new)
        self.assertEqual(self.lib.state["devices"],[])
        self.assertEqual(json.loads(self.lib.path.read_text("utf8")),self.lib.state)

    async def test_cover_history_keeps_legacy_shape_and_never_accepts_a_url(self):
        item = self.add()
        original = (await self.call("backup"))["id"]
        for bad in ("https://example.org/photo.png", "../cover", "HILLS", [], None):
            with self.assertRaises(ValueError):
                self.lib.build(dict(cover=bad), True, item)
        self.lib.replace(self.lib.build(dict(icon="spark", cover="hills"), True, item))
        changed = (await self.call("backup"))["id"]
        for key, expected in [(original, None), (changed, "hills")]:
            plan = await self.call("preview", id=key)
            await self.call("restore", id=key, confirm=True, revision=plan["revision"])
            restored = self.lib.find(item["id"])
            self.assertEqual(restored.get("cover"), expected)
            self.assertEqual(restored["port"], item["port"])
            self.assertEqual(restored["shared"], item["shared"])

    async def test_recover_deleted_entry_without_reenabling_sharing(self):
        old = self.add()
        key = self.history.list()[0]["id"]
        await self.hub.api(self.req, self.addr, "remove", {"id":old["id"]})
        report = await self.call("preview",id=key)
        self.assertEqual(report["added"], [old["name"]])
        await self.call("restore",id=key,confirm=True,revision=report["revision"])
        self.assertFalse(self.lib.find(old["id"])["shared"])
        self.assertTrue(self.file.is_file())

    async def test_no_overwrite_of_changed_config_or_forged_snapshot(self):
        old = self.add()
        key = self.history.list()[0]["id"]
        revision = (await self.call("preview",id=key))["revision"]
        self.lib.replace(self.lib.build(dict(name="新的名字"),True,old))
        with self.assertRaises(ValueError):
            await self.call("restore",id=key,confirm=True,revision=revision)
        (self.history.root/(key+".json")).write_text("{}", "utf8")
        for value in (key, "../library", "x", None):
            with self.assertRaises(ValueError):
                await self.call("preview",id=value)
        self.assertEqual(self.lib.find(old["id"])["name"],"新的名字")

    async def test_automatic_versions_pruned_and_last_access_not_versioned(self):
        item = self.add()
        for i in range(25):
            item = self.lib.build(dict(name=f"版本 {i}"),True,item)
            self.lib.replace(item)
        before = self.history.list()
        self.assertEqual(len(before),20)
        self.lib.opened(item)
        self.assertEqual(self.history.list(),before)

    async def test_service_restore_requires_explicit_trust_and_never_starts(self):
        script = self.root/"sample.py"
        script.write_text("raise AssertionError()", "utf8")
        item = self.add(kind="service",url=f"http://127.0.0.1:{unused_port()}",runtime="python",
                        script=str(script),trusted=True)
        key = self.history.list()[0]["id"]
        self.lib.state["items"]=[]
        self.lib.save()
        report = await self.call("preview",id=key)
        params = dict(id=key,confirm=True,revision=report["revision"])
        with self.assertRaises(ValueError):
            await self.call("restore",**params)
        await self.call("restore",trust=True,**params)
        self.assertFalse(self.lib.find(item["id"])["shared"])
        self.assertFalse(self.hub.processes.children)

    async def test_no_desktop_extensions_for_paired_users(self):
        self.req.headers["X-Device"]="sample"
        self.lib.state["devices"]=[dict(id="d",digest=server.fingerprint("sample"),expires=time.time()+60)]
        for name in ("quality/run","health/check","ops/install","smart/inspect","health/restore"):
            with self.assertRaises(web.HTTPForbidden):
                await self.hub.api(self.req,"127.0.0.2",name,{})

    async def test_diagnostics_missing_file_and_conflict_do_not_modify_library(self):
        item = self.add()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",item["port"]))
            sock.listen()
            result = await self.call("check")
            row = next(r for r in result["rows"] if r["action"]=="fix-port")
            self.assertNotEqual(row["port"],item["port"])
            self.assertEqual(item,self.lib.find(item["id"]))
        self.file.rename(self.root/"移动后.html")
        result = await self.call("check")
        self.assertEqual(next(r for r in result["rows"] if r["action"]=="repair")["id"],item["id"])

    async def test_reuse_invitation_preserves_limit_and_can_force_rotate(self):
        self.lib.state["address"]="127.0.0.2"
        self.hub.managers["127.0.0.2"]=object()
        async def invite(**data):
            return await self.hub.api(self.req,server.LOOP,"invite",data)
        old = await invite()
        old["attempts"] = 1
        self.assertIs(await invite(reuse=True),old)
        self.assertEqual(old["attempts"],1)
        current = await invite(reuse=False)
        self.assertNotEqual(current["token"],old["token"])
        current["expires"] = 0
        self.assertIsNot(await invite(reuse=True),current)
