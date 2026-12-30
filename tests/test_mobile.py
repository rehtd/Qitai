"""Exercise real client and admin HTTP paths on two temporary loopback listeners."""
import asyncio
import base64
import hashlib
import html
import io
import json
from pathlib import Path
import shutil
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from releases import WEB_FILES
import server


PHONE = "127.0.0.2"
FAKE_APK = b"stub APK for local integration tests"


def loopback_port():
    for _ in range(25):
        with socket.socket() as pc, socket.socket() as phone:
            pc.bind((server.LOOP, 0))
            port = pc.getsockname()[1]
            try:
                phone.bind((PHONE, port))
            except OSError:
                continue
            return port
    raise RuntimeError("Unable to reserve a common loopback port")


class MobileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Windows may supply an 8.3 TEMP alias. Keep the APK path canonical.
        folder = Path(tmp.name).resolve(strict=True)
        self.web = folder / "web"
        for name in WEB_FILES:
            target = self.web / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(server.ROOT / "web" / name, target)
        for stub in (patch.object(server, "ROOT", folder),
                     patch.object(server, "addresses", return_value=[{"ip": PHONE}]),
                     patch.object(server.desktop, "autostart_enabled", return_value=False)):
            stub.start()
            self.addCleanup(stub.stop)

        port = loopback_port()
        self.pc = f"http://{server.LOOP}:{port}"
        self.phone = f"http://{PHONE}:{port}"
        self.app = server.Hub(data=folder / "state", base=folder, port=port)
        self.app.mobile.apk = folder / "fake.apk"
        self.app.mobile.apk.write_bytes(FAKE_APK)
        self.app.mobile.universal = folder / "universal.apk"
        self.addAsyncCleanup(self.app.close)
        await self.app.start()
        self.client = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6))
        self.addAsyncCleanup(self.client.close)
        await self.api("share", {"ip": PHONE})
        self.invite = await self.api("invite")
        self.install = self.phone + "/android/" + self.invite["token"]

    async def api(self, action, data=None, *, phone=None, expected=200):
        origin = self.pc if phone is None else self.phone
        headers = {"Origin": origin, "X-Qitai": "1", "User-Agent": "Android Test"}
        if phone:
            headers["X-Device"] = phone
        async with self.client.post(f"{origin}/api/{action}", headers=headers,
                                    json=data or {}, allow_redirects=False) as response:
            self.assertEqual(response.status, expected, action)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            if response.content_type == "application/json":
                return await response.json()
            if expected == 200:
                self.assertEqual(response.content_type, "application/zip")
            return await response.read()

    async def pair(self):
        response = await self.api("pair", {"code": self.invite["token"]}, phone="")
        return response["token"]

    async def check_gone(self):
        for suffix in ("", "/Qitai.apk"):
            async with self.client.get(self.install + suffix, allow_redirects=False) as response:
                self.assertEqual(response.status, 410)
                self.assertEqual(response.headers["Cache-Control"], "no-store")

    async def test_install_link_apk_and_one_time_pairing(self):
        async with self.client.get(self.install) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
            page = html.unescape(await response.text())
            link = f"qitai://pair?host={PHONE}&port={self.app.port}&code={self.invite['token']}"
            self.assertIn(link, page)
            self.assertIn(f'/android/{self.invite["token"]}/Qitai.apk', page)
        async with self.client.get(self.install + "/Qitai.apk") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_type, "application/vnd.android.package-archive")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(await response.read(), FAKE_APK)
        await self.pair()
        await self.check_gone()

    async def test_universal_and_personal_downloads_are_independent(self):
        self.app.mobile.universal.write_bytes(b"generic")
        status = await self.api("mobile/status")
        self.assertTrue(status["universal"] and status["personal"] and status["apk"])
        async with self.client.get(self.install + "/universal") as response:
            page = html.unescape(await response.text())
            self.assertIn("qitai-universal://pair?", page)
            self.assertIn('href="/android/Qitai-Universal.apk"', page)
            self.assertNotIn(status["fingerprint"], page)
        async with self.client.get(self.install + "/Qitai-Universal.apk") as response:
            self.assertEqual(await response.read(), b"generic")
        self.app.mobile.apk.unlink()
        async with self.client.get(self.install + "/Qitai.apk") as response:
            self.assertEqual(response.status, 404)
        self.assertFalse((await self.api("mobile/status"))["personal"])
        self.app.mobile.universal.unlink()
        async with self.client.get(self.install + "/universal") as response:
            page = await response.text()
            self.assertIn("qitai-universal://pair?", page)
            self.assertNotIn("download=", page)
        await self.pair()
        for suffix in ("/universal", "/Qitai-Universal.apk"):
            async with self.client.get(self.install + suffix) as response:
                self.assertEqual(response.status, 410)

    async def test_personal_update_needs_pairing_and_device_stays_authorized(self):
        action = "mobile/personal-update"
        await self.api(action, expected=403)
        for credential in ("", self.invite["token"], "invalid"):
            await self.api(action, phone=credential, expected=401)
        token = await self.pair()
        # The new link has no companion pairing rights and does not consume another invitation.
        invite = await self.api("invite")
        current = dict(self.app.invite)
        ticket = await self.api(action, phone=token)
        self.assertEqual(set(ticket), {"path", "expires"})
        self.assertRegex(ticket["path"], r"^/android/update/[A-Za-z0-9_-]{43}/Qitai\.apk$")
        self.assertAlmostEqual(ticket["expires"], time.time() + 300, delta=2)
        code = ticket["path"].split("/")[3]
        for private in (token, server.fingerprint(token), invite["token"], self.invite["token"]):
            self.assertNotIn(private, json.dumps(ticket))
        url = self.phone + ticket["path"]
        async with self.client.get(url) as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertEqual(res.headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(res.headers["Content-Disposition"], 'attachment; filename="Qitai.apk"')
            self.assertEqual(res.content_type, "application/vnd.android.package-archive")
            self.assertEqual(await res.read(), FAKE_APK)
        self.assertEqual(current, self.app.invite)
        await self.api(action, phone=code, expected=401)
        await self.api("pair", {"code": code}, phone="", expected=400)
        async with self.client.get(self.pc + ticket["path"]) as res:
            self.assertEqual(res.status, 404)
        owner = (await self.api("state"))["devices"][0]
        await self.api("revoke", {"id": owner["id"]})
        await self.api(action, phone=token, expected=401)
        async with self.client.get(url, headers={"Range": "bytes=3-"}) as res:
            self.assertEqual(res.status, 410)
            self.assertNotIn(code, await res.text())

    async def test_personal_update_retries_and_build_change(self):
        token = await self.pair()
        mobile = self.app.mobile
        mobile.universal.write_bytes(b"generic")
        mobile.apk.with_suffix(".apk.gz").write_bytes(b"wrong artifact")
        path = (await self.api("mobile/personal-update", phone=token))["path"]
        url = self.phone + path
        async with self.client.head(url) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_length, len(FAKE_APK))
        for _ in range(2):
            async with self.client.get(url, headers={"Range": "bytes=0-3", "Accept-Encoding": "gzip"}) as res:
                self.assertEqual(res.status, 206)
                self.assertEqual(res.headers["Content-Range"], f"bytes 0-3/{len(FAKE_APK)}")
                self.assertEqual(await res.read(), FAKE_APK[:4])
        async with self.client.post(url) as res:
            self.assertEqual(res.status, 404)
        for bad in (path + "/extra", path.replace("Qitai.apk", "Qitai-Universal.apk")):
            async with self.client.get(self.phone + bad) as res:
                self.assertEqual(res.status, 404)
        mobile.apk.write_bytes(b"rebuilt")
        async with self.client.get(url) as res:
            self.assertEqual(res.status, 410)
        mobile.apk.unlink()
        await self.api("mobile/personal-update", phone=token, expected=400)
        async with self.client.get(self.phone + "/android/Qitai-Universal.apk") as res:
            self.assertEqual(await res.read(), b"generic")

    async def test_personal_update_ticket_limits_expiry_and_address(self):
        token = await self.pair()
        mobile = self.app.mobile
        digest = server.fingerprint(token)
        first = mobile.personal_ticket(PHONE, digest)
        for _ in range(64):
            last = mobile.personal_ticket(PHONE, digest)
        async with self.client.get(self.phone + first["path"]) as res:
            self.assertEqual(res.status, 410)
        request = SimpleNamespace(path=last["path"], method="GET")
        with self.assertRaises(aiohttp.web.HTTPGone):
            mobile.personal_download(request, "127.0.0.3", self.app.device)
        async with self.client.get(self.phone + last["path"]) as res:
            self.assertEqual(res.status, 200)
        with patch("mobile.time") as clock:
            clock.time.return_value = last["expires"]
            with self.assertRaises(aiohttp.web.HTTPGone):
                mobile.personal_download(request, PHONE, self.app.device)
            mobile.personal_ticket(PHONE, digest)
            self.assertEqual(len(mobile._personal_downloads), 1)

    async def test_permanent_public_install_is_separate_from_pairing(self):
        self.app.mobile.universal.write_bytes(b"generic")
        self.app.invite["expires"] = 0
        async with self.client.get(self.install + "/universal") as res:
            self.assertEqual(res.status, 410)
            page = await res.text()
            self.assertIn("配对已过期", page)
            self.assertNotIn(self.invite["token"], page)
        async with self.client.get(self.phone + "/android/Qitai-Universal.apk") as res:
            self.assertEqual(await res.read(), b"generic")
            self.assertEqual(res.headers["Cache-Control"], "no-store")
        for path in ("/android/Qitai.apk", "/android/Qitai-Universal.apk/extra"):
            async with self.client.get(self.phone + path) as res:
                self.assertIn(res.status, (404, 410))
        await self.api("mobile/check-update", phone="", expected=401)
        nonce = "95" * 16
        proof = await self.api("mobile/probe", {"nonce": nonce}, phone="")
        payload = base64.b64decode(proof["payload"])
        obj = json.loads(payload)
        self.assertEqual((obj["app"], obj["origin"], obj["nonce"]), ("qitai-probe-v1", self.phone, nonce))
        key = serialization.load_der_public_key(base64.b64decode(proof["publicKey"]))
        key.verify(base64.b64decode(proof["signature"]), payload, ec.ECDSA(hashes.SHA256()))
        self.assertFalse(self.app.state["devices"])

    async def test_pair_identity_only_during_live_invite(self):
        for nonce in [None, "bad", 37, "z"*32, "0"*33]:
            await self.api("mobile/identity", dict(nonce=nonce), phone="", expected=400)
        nonce = "a5" * 16
        proof = await self.api("mobile/identity", dict(nonce=nonce), phone="")
        key = base64.b64decode(proof["publicKey"], validate=True)
        payload = base64.b64decode(proof["payload"], validate=True)
        serialization.load_der_public_key(key).verify(base64.b64decode(proof["signature"]),
                                                      payload, ec.ECDSA(hashes.SHA256()))
        self.assertEqual(json.loads(payload), dict(app="qitai-pair-v1", nonce=nonce, publicKey=proof["publicKey"]))
        fingerprint = (await self.api("mobile/status"))["fingerprint"]
        self.assertEqual(fingerprint.replace(" ", ""), hashlib.sha256(key).hexdigest()[:16].upper())
        self.assertEqual(self.app.invite["attempts"], 8)
        self.assertFalse(self.app.state["devices"])
        device = await self.pair()
        await self.api("mobile/identity", dict(nonce=nonce), phone="", expected=410)
        await self.api("mobile/watch", dict(version=0, active=0, universal=True), phone=device)
        self.assertFalse(self.app.mobile.versions)

    async def test_packaged_edition_hides_developer_actions(self):
        with patch("desktop.BUNDLED", True):
            self.assertTrue((await self.api("state"))["bundled"])
            async with self.client.get(self.pc + "/") as r:
                page = await r.text()
                self.assertNotIn('src="/quality.js"', page)
                self.assertIn('src="/desktop.js"', page)
            for action in ("quality/run", "quality/watch", "mobile/publish", "mobile/rollback"):
                await self.api(action, expected=403)

    async def test_expired_and_replaced_install_links(self):
        await self.api("invite")
        await self.check_gone()
        self.install = self.phone + "/android/" + self.app.invite["token"]
        self.app.invite["expires"] = 0
        await self.check_gone()

    async def test_admin_only_publish_and_pairing_required(self):
        for action in ("status", "publish", "rollback", "watch", "package"):
            await self.api("mobile/" + action, phone="", expected=401)
        device = await self.pair()
        for action in ("status", "publish", "rollback"):
            await self.api("mobile/" + action, phone=device, expected=403)
        await self.api("mobile/package", {"version": True}, phone=device, expected=400)
        await self.api("mobile/watch", {"version": 0, "active": 1}, phone=device, expected=400)
        await self.api("mobile/publish", {"notes": "a" * 501}, expected=400)
        status = await self.api("mobile/status")
        self.assertTrue(status["apk"])
        self.assertEqual(status["version"], 1)

    async def assert_download(self, token, envelope, expected):
        payload = base64.b64decode(envelope["payload"], validate=True)
        key = base64.b64decode(self.app.mobile.releases.public_key(), validate=True)
        serialization.load_der_public_key(key).verify(
            base64.b64decode(envelope["signature"], validate=True), payload, ec.ECDSA(hashes.SHA256()))
        meta = json.loads(payload)
        self.assertEqual(meta["version"], expected)
        data = await self.api("mobile/package", {"version": expected}, phone=token)
        self.assertEqual(len(data), meta["size"])
        self.assertEqual(hashlib.sha256(data).hexdigest(), meta["sha256"])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(set(archive.namelist()), set(WEB_FILES))
            return archive.read("app.js")

    async def waiting_phone(self, device, expected):
        # Wait for the handler to begin listening, without a timing-dependent sleep.
        listening = asyncio.Event()
        event = self.app.mobile.published
        wait = event.wait

        async def watching():
            listening.set()
            return await wait()

        with patch.object(event, "wait", watching):
            call = asyncio.create_task(self.api("mobile/watch", {"version": 1, "active": 1, "wait": True},
                                                phone=device, expected=expected))
            self.addCleanup(call.cancel)
            await asyncio.wait_for(listening.wait(), 4)
            self.assertFalse(call.done())
        return call

    async def test_listener_shutdown_finishes_pending_watches_and_keeps_pairing(self):
        token = await self.pair()
        waiting = [await self.waiting_phone(token, 204) for _ in range(3)]
        event = self.app.mobile.published
        with self.assertNoLogs("aiohttp.server", level="ERROR"):
            await asyncio.wait_for(self.app.share(""), 3)
            self.assertEqual(await asyncio.gather(*waiting), [b""]*3)
        self.assertFalse(event.is_set())
        await self.app.share(PHONE)
        self.assertEqual(await self.api("mobile/watch", {"version": 1, "active": 1},
                                        phone=token, expected=204), b"")
        waiting = await self.waiting_phone(token, 200)
        await self.api("mobile/publish", {"notes": "恢复原地址"})
        self.assertIn("signature", await waiting)

    async def test_publish_wakes_watch_download_then_rollback(self):
        token = await self.pair()
        original = (self.web / "app.js").read_bytes()
        first = await self.api("mobile/watch", {"version": 0, "active": 0}, phone=token)
        self.assertEqual(await self.assert_download(token, first, 1), original)
        body = await self.api("mobile/watch", {"version": 1, "active": 1}, phone=token, expected=204)
        self.assertEqual(body, b"")
        waiting = await self.waiting_phone(token, 200)
        state = await self.api("state")
        self.assertEqual(state["devices"][0]["version"], 1)
        draft = original + b"\n// new UI"
        (self.web / "app.js").write_bytes(draft)
        self.assertTrue((await self.api("mobile/status"))["changed"])
        status = await self.api("mobile/publish", {"notes": "新版"})
        self.assertEqual(status["version"], 2)
        self.assertEqual(await self.assert_download(token, await waiting, 2), draft)
        status = await self.api("mobile/rollback")
        self.assertEqual(status["version"], 3)
        rollback = await self.api("mobile/watch", {"version": 2, "active": 2}, phone=token)
        self.assertEqual(await self.assert_download(token, rollback, 3), original)

    async def test_revocation_blocks_pending_watch_and_download(self):
        token = await self.pair()
        waiting = await self.waiting_phone(token, 401)
        device = (await self.api("state"))["devices"][0]
        await self.api("revoke", {"id": device["id"]})
        await self.api("mobile/publish", {"notes": "仅限已授权手机"})
        await waiting
        await self.api("mobile/package", {"version": 2}, phone=token, expected=401)
        await self.api("mobile/watch", {"version": 1, "active": 1}, phone=token, expected=401)


if __name__ == "__main__":
    unittest.main()
