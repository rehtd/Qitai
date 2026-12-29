"""Exercise desktop and paired phone data isolation using the real HTTP stack."""
import asyncio
import json
import unittest

from test_hub import HubTests as _Fixture
import progress


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _Fixture.asyncSetUp
    new_hub = _Fixture.new_hub
    close_hub = _Fixture.close_hub
    api = _Fixture.api
    pair = _Fixture.pair
    add_static = _Fixture.add_static

    async def exchange(self, root, payload, status=200, client=None, origin=None):
        headers = {"X-Qitai-Sync": "1", "Origin": origin or root[:-1]}
        async with (client or self.browser).post(root + "__qitai_progress", json=payload, headers=headers) as res:
            self.assertEqual(res.status, status, await res.text())
            if status in (200, 409):
                self.assertEqual(res.headers["Cache-Control"], "no-store")
                return await res.json()

    async def test_opt_in_concurrent_writes_and_corruption(self):
        item = await self.add_static()
        pc = (await self.api("open", item))["url"]
        await self.exchange(pc, {}, 403)
        await self.api("progress/config", dict(item, enabled=True), status=400)
        await self.api("progress/config", dict(item, enabled=True, confirm=True))
        result = await self.exchange(pc, {})
        self.assertEqual(result["revision"], 0)
        await self.exchange(pc, {}, 403, origin=self.pc)
        await self.exchange(pc, {"values": {}, "revision": False}, 400)
        await self.exchange(pc, {"values": {"s": "大" * 24000}, "revision": 0}, 413)
        async with self.browser.get(pc + "__qitai_sync.js") as r:
            self.assertIn("window.QitaiProgress", await r.text())
        phone = await self.pair()
        await self.api("progress/config", item, phone=phone, status=403)
        async with self.browser.get((await self.api("open", item, phone=phone))["url"]) as res:
            remote = str(res.url)
        await self.exchange(remote, {}, 401, client=self.guest)
        payload = {"values": {"lesson": "口语", "score": 5}, "revision": 0}
        responses = await asyncio.gather(*(self.browser.post(url + "__qitai_progress", json=payload, headers={
            "Origin": url[:-1], "X-Qitai-Sync": "1"}) for url in (pc, remote)))
        self.assertEqual(sorted(r.status for r in responses), [200, 409])
        for r in responses:
            self.assertEqual((await r.json())["revision"], 1)
            r.release()
        self.assertEqual((await self.exchange(remote, {}))["values"], payload["values"])
        self.assertEqual((await self.exchange(pc, payload, 409))["revision"], 1)
        await self.api("progress/config", dict(item, enabled=False))
        await self.exchange(remote, {}, 403)
        self.assertEqual(self.new_hub().progress.read(item["id"])["revision"], 1)
        await self.api("progress/config", dict(item, enabled=True, confirm=True))
        file = self.hub.progress.file(item["id"])
        file.write_bytes(b"damaged")
        await self.exchange(pc, payload, 400)
        self.assertEqual(file.read_bytes(), b"damaged")
        await self.api("remove", item)
        self.assertNotIn(item["id"], self.hub.state["progressEnabled"])

    async def test_retarget_and_snapshot_validation(self):
        item = await self.add_static()
        await self.api("progress/config", dict(item, enabled=True, confirm=True))
        await self.api("save", dict(item, name="保留名称编辑"))
        self.assertTrue((await self.api("progress/status", item))["enabled"])
        file = self.base / "elsewhere.html"
        file.write_text("another", encoding="utf8")
        await self.api("save", dict(item, path=str(file)))
        self.assertFalse((await self.api("progress/status", item))["enabled"])
        for invalid in ("../../escape", "x" * 16, None):
            with self.assertRaises(ValueError):
                self.hub.progress.file(invalid)
        valid = dict(version=1, revision=0, values={})
        for change in (dict(values=[]), dict(revision=-1), dict(revision=True), dict(extra=3),
                       dict(values={"a": float("nan")}), dict(values={"s": "大" * 24000})):
            with self.assertRaises(ValueError):
                progress.validate_snapshot(dict(valid, **change))


del _Fixture
