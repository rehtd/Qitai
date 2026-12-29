"""Everything, including both synthetic signing identities, lives in a temporary directory."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from aiohttp import web
from aiohttp.test_utils import unused_port

from migration import Archive, _encrypt
from server import Hub

PASSWORD = "temporary-passphrase"


class Transfers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.sender = Hub(self.base / "source" / ".state")
        self.receiver = Hub(self.base / "target" / ".state")
        self.options = dict(folder=str(self.base), password=PASSWORD)

    def add(self, **kwargs):
        item = self.sender.lib.build(kwargs, True)
        self.sender.lib.replace(item)
        return item

    async def call(self, action, **extra):
        owner = self.sender if action == "export" else self.receiver
        return await owner.migration.handle("migration/" + action, dict(self.options, **extra))

    async def backup(self, *ids):
        info = await self.call("export", selected=list(ids))
        self.options["path"] = info["path"]
        return Path(info["path"])

    async def test_transfer(self):
        src = self.sender
        data = src.lib.path.parent
        site = self.base / "sample"
        site.mkdir()
        entry = site / "index.html"
        entry.write_text("private reader text")
        (site / "viewer.js").write_text("window.ready=true")
        (site / "tokens.json").write_text("do not export")
        (site / "exclude.txt").write_text("do not export")
        (site / ".env").write_text("do not export")
        (site / "app.py").write_text("raise AssertionError()")
        (data / "adapters").mkdir()
        (data / "adapters" / "demo.js").write_text("window.adapt=true")
        (data / "profiles.json").write_text(json.dumps({"sites": [
            dict(entry=str(entry), allow=r"index\.html|viewer\.js", mobile={"viewer.js": "demo.js"})]}))
        self.sender = src = Hub(data)
        static = self.add(kind="static", path=str(site), exclude=["exclude.txt"], pin=True,
                          name="Dashboard", icon="coffee", cover="orbit", projectPort=unused_port())
        key = static["id"]
        src.state["progressEnabled"] = [key]
        snapshot = {"version": 1, "revision": 3, "values": {"lesson": 12}}
        src.progress.write(key, snapshot)
        self.add(kind="service", url=f"http://localhost:{unused_port()}", runtime="python",
                 script=str(site / "app.py"), trusted=True, projectPort=unused_port())
        self.add(kind="link", url="https://example.test/")
        (data / "imports").mkdir()
        personal = data / "imports" / "notes.txt"
        personal.write_text("private sample")
        imported = self.add(kind="static", path=str(personal), projectPort=unused_port())
        imported["imported"] = True
        src.state.update(address="192.0.2.4", devices=[dict(id="personal-device")],
                         servicePolicies={"example": dict(restart=True)})
        src.lib.save()
        fingerprint = src.mobile.releases.identity_fingerprint()
        version = src.mobile.releases.publish("Demo")["version"]
        before = src.lib.path.read_bytes()
        archive = await self.backup(key)
        for value in (b"Dashboard", b"catalog.json", b"private reader text", b"BEGIN PRIVATE KEY"):
            self.assertNotIn(value, archive.read_bytes())
        self.assertEqual(src.lib.path.read_bytes(), before)
        self.assertFalse(zipfile.is_zipfile(archive))
        original = self.receiver.mobile.releases.identity_fingerprint()
        preview = await self.call("preview")
        self.assertFalse(preview["errors"])
        self.assertFalse(preview["blocked"])
        self.assertEqual(preview["identity"]["fingerprint"], fingerprint)
        self.assertEqual(preview["progress"], 1)
        self.assertEqual(preview["adapters"], 1)
        self.assertEqual(len(preview["scripts"]), 1)
        self.assertFalse(Path(preview["destination"]).exists())
        self.assertEqual(self.receiver.state["items"], [])
        result = await self.call("restore", confirmed=True, token=preview["token"])
        self.assertEqual(result["count"], 4)
        self.assertIs(self.receiver.visitors.files.profiles, self.receiver.lib.profiles)
        self.assertIs(self.receiver.offline.profiles, self.receiver.lib.profiles)
        restored = Hub(self.receiver.lib.path.parent)
        self.assertEqual(restored.mobile.releases.identity_fingerprint(), fingerprint)
        self.assertEqual(restored.mobile.releases.status()["version"], version)
        self.assertEqual(restored.state["devices"], [])
        self.assertEqual(restored.state["address"], "")
        self.assertNotIn("servicePolicies", restored.state)
        self.assertTrue(all(not i["shared"] and not i["config"].get("script") for i in restored.state["items"]))
        received = restored.lib.find(key)
        self.assertTrue(received["pin"])
        self.assertEqual((received["icon"], received["cover"]), ("coffee", "orbit"))
        self.assertTrue(received["config"]["restricted"])
        self.assertEqual(received["port"], static["port"])
        self.assertEqual(restored.progress.read(key), snapshot)
        self.assertEqual(restored.state["progressEnabled"], [key])
        self.assertNotIn("mobile", restored.lib.profiles.site(received["config"]))
        files = Path(received["config"]["root"])
        self.assertEqual({f.name for f in files.iterdir()}, {"index.html", "viewer.js"})
        self.assertEqual(Path(restored.lib.find(imported["id"])["config"]["path"]).read_text(), "private sample")
        self.assertTrue(Path(result["rollback"]).exists())
        rollback = await self.call("preview", path=result["rollback"])
        self.assertEqual(rollback["identity"]["fingerprint"], original)
        self.assertTrue(rollback["blocked"])
        with self.assertRaises(ValueError):
            await self.call("restore", confirmed=True, token=preview["token"])

    async def test_missing_then_move_and_consent(self):
        html = self.base / "app.html"
        html.write_text("test")
        key = self.add(kind="static", path=str(html), projectPort=unused_port())["id"]
        self.sender.state["progressEnabled"] = [key]
        await self.backup()
        destination = self.base / "new.html"
        html.rename(destination)
        missing = await self.call("preview")
        self.assertTrue(missing["errors"])
        self.assertNotIn("token", missing)
        self.options["paths"] = {key: str(destination)}
        preview = await self.call("preview")
        self.assertTrue(preview["warnings"])
        with self.assertRaises(ValueError):
            await self.call("restore", token=preview["token"], confirmed=True, adapters=True)
        preview = await self.call("preview")
        await self.call("restore", token=preview["token"], confirmed=True)
        self.assertEqual(self.receiver.lib.find(key)["config"]["path"], str(destination))
        self.assertEqual(self.receiver.state["progressEnabled"], [])

    async def test_authentication_and_private_endpoints(self):
        with self.assertRaises(ValueError):
            await self.call("export", password="short")
        archive = await self.backup()
        with self.assertRaisesRegex(ValueError, "密码"):
            await self.call("preview", password="wrong-password")
        damaged = bytearray(archive.read_bytes())
        damaged[-1] ^= 1
        archive.write_bytes(damaged)
        with self.assertRaisesRegex(ValueError, "损坏"):
            await self.call("preview")
        self.assertFalse(self.receiver.state["items"])
        with patch.object(self.sender, "device", return_value={"id": "test"}), \
                patch.object(self.sender.maintenance, "seen"):
            request = type("Request", (), {"headers": {}})()
            with self.assertRaises(web.HTTPForbidden):
                await self.sender.api(request, "192.0.2.1", "migration/options", {})

    async def test_rollback_if_install_interrupted(self):
        self.sender.mobile.releases.identity_fingerprint()
        previous = self.receiver.mobile.releases.identity_fingerprint()
        self.add(kind="link", url="https://example.test")
        await self.backup()
        preview = await self.call("preview")
        original = Path.rename
        target = self.receiver.lib.path
        before = target.read_bytes()

        def fail(src, dst):
            if dst == target and src.parent.name != "original":
                raise OSError("simulate disk failure")
            return original(src, dst)

        with patch.object(Path, "rename", fail), self.assertRaises(ValueError):
            await self.call("restore", token=preview["token"], confirmed=True)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(self.receiver.mobile.releases.identity_fingerprint(), previous)
        self.assertFalse(self.receiver.state["items"])

    async def test_path_and_zip_guards(self):
        for name in ("../unsafe", "imports/../a.txt", "mobile/data.txt", "profiles.json:other",
                     r"imports/a\file", "projects/fff/secret.txt", "android/other.p12", "visitors.json"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    Archive(None).count(name, 1)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("../bad", "bad")
        dest = self.base / "bad.qitai"
        _encrypt(output, dest, PASSWORD)
        with self.assertRaises(ValueError):
            await self.call("preview", path=str(dest))
        self.assertFalse((self.receiver.lib.path.parent / "bad").exists())


if __name__ == "__main__":
    unittest.main()
