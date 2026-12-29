"""Wire tests for offset validation, discovery scope and signed publication interoperability."""
import asyncio
import hashlib
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from sharing.client import Transport
from sharing.nearby import Nearby, lan
from sharing.protocol import token
from sharing.station import Station


class DirectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = secrets.token_bytes(990_001)
        self.row = dict(size=len(self.data), sha256=hashlib.sha256(self.data).hexdigest())
        self.part = self.root/"test.part"
        self.result = self.root/"test.dat"
        self.work = secrets.token_hex(12)
        self.version = secrets.token_hex(32)
        self.ranges = []

    async def download(self, mode="partial", interrupt=None):
        async def send(req):
            self.assertEqual(req.match_info["work"], self.work)
            header = req.headers.get("Range")
            self.ranges.append(header)
            if not header or mode == "full":
                return web.Response(body=self.data)
            start = int(header[6:-1])
            offset = start + int(mode == "bad")
            size = len(self.data)
            return web.Response(status=206, body=self.data[start:],
                                headers={"Content-Range": f"bytes {offset}-{size-1}/{size}"})

        app = web.Application()
        app.router.add_get("/s/{work}/file/{version}/0", send)
        async with TestServer(app) as site, Transport(str(site.make_url("/")).rstrip("/")) as t:
            return await t.fetch(self.work, self.version, 0, self.row, self.result, interrupt, partial=self.part)

    async def test_resume_from_actual_interruption(self):
        def stop(count):
            if count > 99000:
                raise RuntimeError("interrupt")

        with self.assertRaisesRegex(RuntimeError, "interrupt"):
            await self.download(interrupt=stop)
        self.assertFalse(self.result.exists())
        got = self.part.stat().st_size
        self.assertTrue(0 < got < len(self.data))
        self.assertEqual(await self.download(), len(self.data)-got)
        self.assertEqual(self.ranges, [None, f"bytes={got}-"])
        self.assertEqual(self.result.read_bytes(), self.data)
        self.assertFalse(self.part.exists())

    async def test_misaligned_ranges_and_legacy_station(self):
        self.part.write_bytes(self.data[:17])
        with self.assertRaisesRegex(ValueError, "断点"):
            await self.download("bad")
        self.assertEqual(self.part.read_bytes(), self.data[:17])
        self.assertEqual(await self.download("full"), len(self.data))
        self.assertEqual(self.result.read_bytes(), self.data)

    async def test_reject_corrupt_prefix(self):
        self.part.write_bytes(b"invalid")
        with self.assertRaisesRegex(ValueError, "校验"):
            await self.download()
        self.assertFalse(self.part.exists())
        self.assertFalse(self.result.exists())

    async def test_reuse_completed_blob(self):
        self.part.write_bytes(self.data)
        self.assertEqual(await self.download(), 0)
        self.assertEqual(self.ranges, [])
        self.assertEqual(self.result.read_bytes(), self.data)

    async def test_reject_aliased_file(self):
        original = self.root/"preserve"
        original.write_bytes(b"keep")
        self.part.hardlink_to(original)
        with self.assertRaises(ValueError):
            await self.download()
        self.assertEqual(original.read_bytes(), b"keep")

    async def test_probe_filters_unrelated_replies_and_duplicates(self):
        n = Nearby()
        loop = asyncio.get_running_loop()
        closed = []
        work = self.work

        async def endpoint(factory, **kwargs):
            protocol = factory()

            class TransportStub:
                def sendto(self, request, dest):
                    nonce = request.split()[-1].decode()
                    reply = f"QT22 HERE {nonce} {work} 6123".encode()
                    for payload, host in [(reply, "8.8.8.8"), (reply, "127.0.0.1"),
                                          (reply.replace(nonce.encode(), b"0"*24), "192.168.1.8"),
                                          (reply[:-4]+b"99999", "192.168.1.9"),
                                          (reply, "192.168.1.10")]:
                        protocol.datagram_received(payload, (host, 46500))

                def close(self):
                    closed.append(True)

            return TransportStub(), protocol

        with patch.object(loop, "create_datagram_endpoint", side_effect=endpoint):
            result = await n.scan([dict(ip="192.168.1.6"), dict(ip="100.64.1.2")])
        self.assertEqual(closed, [True])
        self.assertEqual(len(result["offers"]), 1)
        self.assertEqual(result["offers"][0]["address"], "192.168.1.10:6123")
        self.assertEqual(result["offers"][0]["tag"], self.work[-6:])

    async def test_gate_lifetime_and_attempt_budget(self):
        self.assertFalse(lan("127.0.0.1"))
        self.assertFalse(lan("8.8.8.8"))
        self.assertTrue(lan("192.168.43.10"))
        n = Nearby()
        secret = token()
        site = await Station(self.root/"site", port=0, embedded=True).start()
        self.addAsyncCleanup(site.close)
        self.addCleanup(n.close)
        with self.assertRaises(ValueError):
            await n.advertise(site, self.work, lambda: secret)
        with patch("sharing.nearby.lan", return_value=True), patch("sharing.nearby.PORT", 0):
            info = await n.advertise(site, self.work, lambda: secret)
        self.assertNotIn(secret, str(info))
        key = secrets.token_hex(12)
        n.seen[key] = (site.host, site.port, self.work, time.monotonic()+10)
        pin = info["pin"]
        response = await n.accept(key, pin)
        self.assertEqual(response["url"], site.url+"/s/"+self.work+"#"+secret)
        with self.assertRaises(ValueError):
            await n.accept("not-a-scan", pin)
        for _ in range(8):
            with self.assertRaises(ValueError):
                n.exchange(self.work, f"{(int(pin)+1) % 100000000:08d}")
        with self.assertRaises(ValueError):
            n.exchange(self.work, pin)
        n.close()
        self.assertIsNone(site.nearby)
        with self.assertRaises(ValueError):
            await n.accept(key, pin)
