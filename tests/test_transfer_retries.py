"""End-to-end local Range behavior. Only dropped streams may be retried."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from aiohttp import web

from sharing.client import Transport, Unauthorized
from sharing.delivery import listen


class RangeRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name).resolve()
        self.partial = directory/"pending.part"
        self.target = directory/"verified"
        self.requests = []
        self.payload = bytes(range(256)) * 1024
        self.row = dict(size=len(self.payload), sha256=hashlib.sha256(self.payload).hexdigest())
        self.mode = "cut"
        app = web.Application()
        app.router.add_get("/s/{work}/file/{version}/0", self.handle)
        self.runner = await listen(app, "127.0.0.1", 0)
        self.addAsyncCleanup(self.runner.cleanup)
        self.url = "http://127.0.0.1:" + str(self.runner.addresses[0][1])

    async def handle(self, request):
        self.requests.append(request.headers.get("Range"))
        if self.mode == "revoke":
            return web.Response(status=410)
        if self.mode == "corrupt":
            return web.Response(body=b"X"*len(self.payload))
        if self.mode == "badRange":
            return web.Response(status=206, headers={"Content-Range": "bytes 0-1/2"}, body=b"aa")
        if len(self.requests) == 1:
            response = web.StreamResponse(headers={"Content-Length": str(len(self.payload))})
            await response.prepare(request)
            await response.write(self.payload[:65536])
            request.transport.close()
            return response
        return web.Response(status=206, headers={"Content-Range": "bytes 65536-262143/262144"},
                            body=self.payload[65536:])

    async def receive(self):
        async with Transport(self.url, "s"*43) as client:
            return await client.fetch("f"*24, "b"*64, 0, self.row, self.target, partial=self.partial)

    async def test_auto_retry_exact_offset(self):
        self.assertEqual(await self.receive(), len(self.payload))
        self.assertEqual(self.requests, [None, "bytes=65536-"])
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(self.partial.exists())

    async def test_refuse_revoked_or_changed(self):
        for mode in ("revoke", "badRange", "corrupt"):
            with self.subTest(response=mode):
                self.mode = mode
                self.requests.clear()
                self.partial.write_bytes(self.payload[:3])
                with self.assertRaises(Unauthorized if mode == "revoke" else ValueError):
                    await self.receive()
                self.assertEqual(self.requests, ["bytes=3-"])
                self.assertFalse(self.target.exists())
