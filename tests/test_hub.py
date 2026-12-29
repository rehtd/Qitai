"""Exercise the actual manager and project HTTP endpoints on loopback only."""
import asyncio
import base64
import hashlib
import json
import secrets
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import DEFAULT, patch

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from yarl import URL

import server


PHONE = "127.0.0.2"  # A second loopback address exercises the non-desktop listener.


def free_port():
    # The system may return hundreds of sequential ephemeral ports above 64990.
    # Pick within the project's allocatable range and probe both test interfaces.
    for _ in range(100):
        port = 33000 + secrets.randbelow(14000)
        with socket.socket() as pc, socket.socket() as phone:
            try:
                pc.bind((server.LOOP, port))
                phone.bind((PHONE, port))
            except OSError:
                continue
            return port
    raise RuntimeError("No common loopback test port available")


class HubTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.data = self.base / "state"
        self.folder = self.base / "合成网页"
        self.folder.mkdir()
        self.page = "<title>随身笔记</title><link rel=stylesheet href=main.css>"
        (self.folder / "index.html").write_bytes(self.page.encode())
        (self.folder / "main.css").write_bytes(b"body{color:blue}")
        addresses = patch.object(server, "addresses", return_value=[
            {"ip": PHONE, "label": "测试回环", "rank": 0},
        ])
        addresses.start()
        self.addCleanup(addresses.stop)
        # Keep the real edition flags and data paths. Replace only OS interactions.
        desktop = patch.multiple(server.desktop, autostart_enabled=DEFAULT, set_autostart=DEFAULT, pick_path=DEFAULT)
        desktop.start()
        self.desktop = server.desktop
        self.desktop.autostart_enabled.return_value = False
        self.addCleanup(desktop.stop)
        self.port = free_port()
        self.pc = f"http://{server.LOOP}:{self.port}"
        self.mobile = f"http://{PHONE}:{self.port}"
        self.hub = self.new_hub()
        self.addAsyncCleanup(self.close_hub)
        await self.hub.start()
        self.hub.state["nextPort"] = free_port()
        # Real browsers accept IP-address cookies. Use a stateless second
        # client to check the unauthenticated view independently.
        self.browser = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        self.guest = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        self.addAsyncCleanup(self.browser.close)
        self.addAsyncCleanup(self.guest.close)

    def new_hub(self):
        return server.Hub(data=self.data, base=self.base, port=self.port)

    async def close_hub(self):
        await self.hub.close()

    async def api(self, action, data=None, *, phone=None, status=200):
        base = self.pc if phone is None else self.mobile
        headers = {"Origin": base, "X-Qitai": "1", "User-Agent": "iPhone"}
        if phone:
            headers["X-Device"] = phone
        async with self.browser.post(f"{base}/api/{action}", json=data or {}, headers=headers) as res:
            self.assertEqual(res.status, status, f"{action}: {await res.text()}")
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            return await res.json() if res.content_type == "application/json" else None

    async def pair(self):
        await self.api("share", {"ip": PHONE})
        invite = await self.api("invite")
        result = await self.api("pair", {"code": invite["token"]}, phone="")
        return result["token"]

    async def add_static(self):
        result = await self.api("save", {"kind": "static", "path": str(self.folder), "shared": True})
        self.assertEqual(result["item"]["name"], "随身笔记")
        return {"id": result["item"]["id"]}

    async def signed_files(self, key, token, nonce):
        request = {**key, "nonce": nonce, "files": ["ignored.txt"], "name": "ignored"}
        envelope = await self.api("offline/manifest", request, phone=token)
        payload = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        public = serialization.load_der_public_key(base64.b64decode(self.hub.mobile.releases.public_key()))
        public.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
        snapshot = json.loads(payload)
        self.assertEqual(snapshot["nonce"], nonce)
        self.assertEqual(snapshot["schema"], 1)
        self.assertEqual(snapshot["id"], key["id"])
        self.assertEqual(snapshot["entry"], "index.html")
        self.assertEqual(snapshot["name"], "随身笔记")
        self.assertNotIn("config", snapshot)
        self.assertNotIn(token.encode(), payload)
        self.assertNotIn(self.base.name.encode(), payload)
        return {row["path"]: row for row in snapshot["files"]}

    async def fetch_offline(self, key, token, row):
        params = {**key, "path": row["path"], "sha256": row["sha256"]}
        headers = {"X-Device": token, "X-Qitai": "1", "Origin": self.mobile}
        async with self.browser.post(self.mobile + "/api/offline/file", json=params, headers=headers) as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertEqual(res.content_type, "application/octet-stream")
            self.assertEqual(res.content_length, row["size"])
            data = await res.read()
            self.assertEqual(hashlib.sha256(data).hexdigest(), row["sha256"])
            return data

    async def test_explicit_port_edit_releases_old_listener_and_keeps_identity(self):
        key = await self.add_static()
        token = await self.pair()
        old_url = (await self.api("open", key, phone=token))["url"]
        async with self.browser.get(old_url) as res:
            self.assertEqual(await res.text(), self.page)
        new_port = free_port()
        saved = (await self.api("save", {**key, "projectPort": new_port}))["item"]
        self.assertEqual(saved["id"], key["id"])
        self.assertEqual(saved["projectPort"], new_port)
        self.assertFalse(self.hub.tickets or self.hub.grants)
        self.assertNotIn((PHONE, key["id"]), self.hub.sites)
        new_url = (await self.api("open", key, phone=token))["url"]
        self.assertEqual(URL(new_url).port, new_port)
        async with self.browser.get(new_url) as res:
            self.assertEqual(await res.text(), self.page)
        self.assertEqual(self.new_hub().lib.find(key["id"])["port"], new_port)

    async def test_offline_signed_manifest_and_incremental_files(self):
        key = await self.add_static()
        token = await self.pair()
        media = b"\x00\xff\xab" * 400000
        (self.folder / "原声 1.mp3").write_bytes(media)
        (self.folder / "empty.txt").write_bytes(b"")
        (self.folder / "old.txt").write_bytes(b"to be removed")
        (self.folder / "qitai.json").write_bytes(b"{}")
        first = await self.signed_files(key, token, "a" * 32)
        self.assertEqual(set(first), {"index.html", "main.css", "原声 1.mp3", "empty.txt", "old.txt"})
        self.assertEqual(first, await self.signed_files(key, token, "b" * 32))
        self.assertEqual(await self.fetch_offline(key, token, first["原声 1.mp3"]), media)
        self.assertEqual(await self.fetch_offline(key, token, first["empty.txt"]), b"")
        (self.folder / "main.css").write_bytes(b"body{color:pink}")
        (self.folder / "old.txt").unlink()
        (self.folder / "copy.html").write_bytes(self.page.encode())
        for name in ("main.css", "old.txt"):
            await self.api("offline/file", {**key, **first[name]}, phone=token, status=400)
        updated = await self.signed_files(key, token, "c" * 32)
        self.assertNotIn("old.txt", updated)
        self.assertEqual(updated["原声 1.mp3"], first["原声 1.mp3"])
        known = {row["sha256"] for row in first.values()}
        changed = [row for row in updated.values() if row["sha256"] not in known]
        self.assertEqual(changed, [updated["main.css"]])
        self.assertEqual(await self.fetch_offline(key, token, changed[0]), b"body{color:pink}")
        self.assertEqual((await self.api("state"))["items"][0]["last"], 0)

    async def test_offline_authentication_access_scope_and_revocation(self):
        key = await self.add_static()
        token = await self.pair()
        manifest = {**key, "nonce": "f" * 32}
        file = {**key, "path": "index.html", "sha256": hashlib.sha256(self.page.encode()).hexdigest()}
        requests = [("offline/manifest", manifest), ("offline/file", file)]
        for action, data in requests:
            await self.api(action, data, status=403)
            await self.api(action, data, phone="", status=401)
        for nonce in ("", "g" * 32, "a" * 33, None):
            await self.api("offline/manifest", {**key, "nonce": nonce}, phone=token, status=400)
        for path in ("../outside.txt", "/index.html", "qitai.json", "credentials.json", "index.html:alternate"):
            await self.api("offline/file", {**file, "path": path}, phone=token, status=400)
        for kind, url in (("link", "https://example.invalid"), ("service", f"http://127.0.0.1:{free_port()}")):
            project = await self.api("save", dict(kind=kind, url=url, shared=True))
            for action, data in requests:
                await self.api(action, {**data, "id": project["item"]["id"]}, phone=token, status=400)
        await self.api("save", {**key, "shared": False})
        for action, data in requests:
            await self.api(action, data, phone=token, status=400)
        await self.api("save", {**key, "shared": True})
        await self.api("offline/manifest", manifest, phone=token)
        device = (await self.api("state"))["devices"][0]
        await self.api("revoke", {"id": device["id"]})
        for action, data in requests:
            await self.api(action, data, phone=token, status=401)

    async def test_offline_permission_rechecked_after_file_preparation(self):
        key = await self.add_static()
        token = await self.pair()
        row = (await self.signed_files(key, token, "0" * 32))["index.html"]
        original = self.hub.offline.stream
        started, release = threading.Event(), threading.Event()

        def slow_stream(*args):
            result = original(*args)
            started.set()
            release.wait(5)
            return result

        with patch.object(self.hub.offline, "stream", side_effect=slow_stream):
            transfer = asyncio.create_task(self.api("offline/file", {**key, **row}, phone=token, status=403))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                await self.api("save", {**key, "shared": False})
            finally:
                release.set()
                await transfer

    async def test_empty_first_run_and_legacy_library(self):
        isolated = self.base / "new"
        hub = server.Hub(data=isolated)
        self.assertEqual(hub.state["items"], [])
        self.assertEqual(hub.state["roots"], [])
        self.assertEqual(hub.lib.suggestions(), [])
        item = hub.lib.build(dict(kind="static", path=str(self.folder)), True)
        hub.lib.replace(item)
        del hub.state["roots"]
        hub.lib.save()
        reopened = server.Hub(data=isolated)
        self.assertEqual(reopened.state["items"], [item])
        self.assertEqual(reopened.state["roots"], [])
        self.assertNotIn("profiles", reopened.overview(False))

    async def test_manage_roots_and_preview_without_granting_access(self):
        path = self.folder / "qitai.json"
        path.write_text(json.dumps(dict(name="工具", version="2", shared=True, trusted=True,
                                       runtime={"type": "static"})), encoding="utf-8")
        roots = [str(self.folder), str(self.base)]
        result = await self.api("roots", {"roots": roots + roots})
        self.assertEqual(result["roots"], roots)
        for invalid in ("text", ["/"], [str(self.base.anchor)], ["relative"], ["//host/share"],
                        [str(self.folder / "missing")], [str(self.base)] * 13):
            await self.api("roots", {"roots": invalid}, status=400)
        self.assertEqual(self.new_hub().state["roots"], roots)
        preview = (await self.api("manifest", {"path": str(path)}))["item"]
        self.assertFalse(preview["shared"])
        self.assertNotIn("trusted", preview)
        self.assertEqual((await self.api("discover"))["items"], [preview])
        self.assertEqual(self.hub.state["items"], [])
        item = (await self.api("save", {**preview, "shared": True}))["item"]
        self.assertEqual(item["manifest"], str(path))
        self.assertEqual(item["version"], "2")
        self.assertEqual((await self.api("discover"))["items"], [])
        phone = await self.pair()
        for action in ("roots", "manifest", "pick", "discover"):
            await self.api(action, {"path": str(path), "roots": []}, phone=phone, status=403)
        public = await self.api("state", phone=phone)
        for field in ("roots", "base"):
            self.assertNotIn(field, public)
        for field in ("manifest", "source", "config"):
            self.assertNotIn(field, public["items"][0])
        await self.api("save", {"id": item["id"], "manifest": "ignored", "name": "新版工具"}, phone=phone)
        self.assertEqual(self.hub.state["items"][0]["manifest"], str(path))
        self.assertEqual((await self.api("state"))["roots"], roots)

    async def test_disconnected_roots_can_be_removed_individually(self):
        paths = [self.base / "drive1", self.base / "drive2"]
        for path in paths:
            path.mkdir()
        await self.api("roots", {"roots": list(map(str, paths))})
        for path in paths:
            path.rmdir()
        await self.api("roots", {"roots": [str(paths[1])]})
        self.assertEqual((await self.api("discover"))["items"], [])
        await self.api("roots", {"roots": []})
        self.assertEqual(self.new_hub().state["roots"], [])

    async def test_private_profile_limits_assets_and_only_adapts_phone(self):
        page = self.folder / "index.html"
        page.write_text("<title>随身笔记</title><body></body>", encoding="utf-8")
        profile = self.data / "profiles.json"
        adapters = self.data / "adapters"
        adapters.mkdir()
        (adapters / "small.js").write_bytes(b"let smallScreen=true;")
        (self.folder / "small.js").write_bytes(b"untrusted")
        profile.write_text(json.dumps({"sites": [{
            "entry": str(page), "allow": r"index\.html", "preferredPort": free_port(),
            "mobile": {"index.html": "small.js"}
        }]}), encoding="utf-8")
        await self.hub.close()
        self.hub = self.new_hub()
        await self.hub.start()
        key = await self.add_static()
        token = await self.pair()
        desktop = URL((await self.api("open", key))["url"]).with_host(server.LOOP)
        async with self.browser.get(desktop) as res:
            self.assertEqual(await res.read(), page.read_bytes())
        ticket = URL((await self.api("open", key, phone=token))["url"])
        async with self.browser.get(ticket) as res:
            self.assertIn(b"<script>let smallScreen=true;</script>", await res.read())
        for origin in (desktop, ticket.origin()):
            async with self.browser.get(origin / "main.css") as res:
                self.assertEqual(res.status, 404)
        self.hub.lib.profiles.sites.clear()
        async with self.browser.get(desktop) as res:
            self.assertEqual(res.status, 404)
        private = self.base / ".state/mobile/password.txt"
        private.parent.mkdir(parents=True)
        private.write_text("dummy", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.hub.lib.build(dict(kind="static", path=str(private)), True)

    async def test_request_guards(self):
        async with self.browser.get(self.pc + "/health", headers={"Host": f"localhost:{self.port}"}) as res:
            self.assertEqual((await res.json())["app"], "qitai")
            self.assertEqual(res.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(res.headers["Referrer-Policy"], "no-referrer")
        for change in ({"Host": "unexpected.invalid"}, {"Origin": "https://other.invalid"},
                       {"Origin": "null"}, {"Content-Type": "text/plain"}, {"X-Qitai": ""}):
            async with self.browser.post(self.pc + "/api/state", json={},
                                         headers={"X-Qitai": "1", **change}) as res:
                self.assertEqual(res.status, 403, change)
        async with self.browser.get(self.pc + "/api/state", headers={"X-Qitai": "1"}) as res:
            self.assertEqual(res.status, 403)
        await self.api("share", {"ip": "127.0.0.3"}, status=400)
        self.assertEqual((await self.api("network"))["addresses"][0]["ip"], PHONE)
        await self.api("share", {"ip": PHONE})
        async with self.browser.post(self.mobile + "/api/state", json={},
                                     headers={"Host": f"localhost:{self.port}", "X-Qitai": "1"}) as res:
            self.assertEqual(res.status, 403)
        for action in ("state", "invite", "save", "open", "remove"):
            await self.api(action, phone="", status=401)

    async def test_pair_once_remember_device_and_library_across_restart(self):
        key = await self.add_static()
        await self.api("share", {"ip": PHONE})
        invite = await self.api("invite")
        self.assertRegex(invite["code"], r"^\d{8}$")
        await self.api("pair", {"code": "incorrect"}, phone="", status=400)
        code = {"code": invite["code"]}
        token = (await self.api("pair", code, phone=""))["token"]
        await self.api("pair", code, phone="", status=400)
        self.assertNotIn(token, self.hub.lib.path.read_text(encoding="utf-8"))
        await self.api("pin", {**key, "pin": True}, phone=token)
        opened = await self.api("open", key, phone=token)
        await self.hub.close()
        self.hub = self.new_hub()
        await self.hub.start()
        state = await self.api("state", phone=token)
        self.assertTrue(state["items"][0]["pin"])
        self.assertGreater(state["items"][0]["last"], 0)
        reopened = await self.api("open", key, phone=token)
        self.assertEqual(URL(opened["url"]).port, URL(reopened["url"]).port)
        async with self.guest.get(opened["url"]) as res:
            self.assertEqual(res.status, 401)  # Unused tickets do not survive a restart.
        await self.api("forget", phone=token)
        await self.api("state", phone=token, status=401)
        self.assertFalse((await self.api("state"))["devices"])

    async def test_invite_replacement_expiry_and_attempt_limit(self):
        await self.api("share", {"ip": PHONE})
        old = await self.api("invite")
        active = await self.api("invite")
        await self.api("pair", {"code": old["token"]}, phone="", status=400)
        self.hub.invite["expires"] = 0
        await self.api("pair", {"code": active["code"]}, phone="", status=400)
        fresh = await self.api("invite")
        for _ in range(fresh["attempts"]):
            await self.api("pair", {"code": "invalid"}, phone="", status=400)
        await self.api("pair", {"code": fresh["code"]}, phone="", status=400)
        self.assertFalse((await self.api("state"))["devices"])

    async def test_phone_management_limits(self):
        key = await self.add_static()
        private = (await self.api("save", {"kind": "link", "url": "https://hidden.invalid/",
                                          "shared": False}))["item"]
        token = await self.pair()
        state = await self.api("state", phone=token)
        self.assertFalse(state["local"])
        self.assertFalse({"base", "devices", "address", "startup"} & state.keys())
        self.assertEqual([it["id"] for it in state["items"]], [key["id"]])
        self.assertFalse({"source", "config"} & state["items"][0].keys())
        for action in ("share", "network", "invite", "pick", "discover", "revoke", "startup", "quit"):
            await self.api(action, phone=token, status=403)
        self.desktop.set_autostart.assert_not_called()
        self.desktop.pick_path.assert_not_called()
        for action in ("save", "open", "pin", "remove", "stop"):
            await self.api(action, {"id": private["id"]}, phone=token, status=400)
        for kind in ("static", "service"):
            await self.api("save", {"kind": kind, "path": str(self.folder),
                                    "url": "http://127.0.0.1:4545"}, phone=token, status=400)
        await self.api("save", {**key, "name": "重命名", "path": str(self.data),
                                "kind": "link", "shared": False, "spa": True}, phone=token)
        first = (await self.api("state"))["items"][0]
        self.assertEqual((first["name"], first["kind"], first["shared"]), ("重命名", "static", True))
        self.assertEqual(first["source"], str(self.folder))
        self.assertFalse(first["config"]["spa"])
        link = (await self.api("save", {"kind": "link", "url": "https://example.invalid/"},
                               phone=token))["item"]
        await self.api("remove", {"id": link["id"]}, phone=token)
        self.assertEqual(len((await self.api("state"))["items"]), 2)

    async def test_static_entry_cookie_reuse_and_device_revocation(self):
        key = await self.add_static()
        token = await self.pair()
        ticket = URL((await self.api("open", key, phone=token))["url"])
        self.assertEqual(ticket.host, PHONE)
        project = ticket.origin()
        async with self.guest.get(project) as res:
            self.assertEqual(res.status, 401)
        async with self.browser.get(ticket) as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(await res.text(), self.page)
            self.assertEqual(res.url.path_qs, "/")
            self.assertIn("HttpOnly", res.history[0].headers["Set-Cookie"])
        async with self.guest.get(ticket) as res:
            self.assertEqual(res.status, 401)  # Another client cannot reuse that ticket.
        async with self.browser.get(project / "main.css") as res:
            self.assertEqual(await res.read(), b"body{color:blue}")
        async with self.browser.get(project, headers={"Origin": self.mobile}) as res:
            self.assertEqual(res.status, 403)
        device = (await self.api("state"))["devices"][0]
        self.assertNotIn("digest", device)
        await self.api("revoke", {"id": device["id"]})
        await self.api("state", phone=token, status=401)
        self.assertFalse(self.hub.grants)
        # Reopen the same port with fresh authorization. The previous
        # browser cookie alone must no longer grant project access.
        replacement = await self.pair()
        await self.api("open", key, phone=replacement)
        async with self.browser.get(project) as res:
            self.assertEqual(res.status, 401)

    async def test_disable_sharing_keeps_desktop_site(self):
        key = await self.add_static()
        token = await self.pair()
        local = URL((await self.api("open", key))["url"]).with_host(server.LOOP)
        ticket = await self.api("open", key, phone=token)
        async with self.browser.get(ticket["url"]) as res:
            self.assertEqual(await res.text(), self.page)
        await self.api("share", {"ip": ""})
        self.assertFalse((await self.api("state"))["address"])
        self.assertNotIn(PHONE, self.hub.managers)
        self.assertNotIn((PHONE, key["id"]), self.hub.sites)
        self.assertFalse(self.hub.grants or self.hub.tickets)
        async with self.browser.get(local) as res:
            self.assertEqual(await res.text(), self.page)
        await self.api("share", {"ip": PHONE})
        await self.api("save", {**key, "shared": False})
        self.assertFalse((await self.api("state", phone=token))["items"])
        await self.api("open", key, phone=token, status=400)


if __name__ == "__main__":
    unittest.main()
