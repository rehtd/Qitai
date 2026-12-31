"""No public HTTP calls or changes to an actual VPN during tests."""
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_hub import HubTests as _Fixture
import distribution
import server

NEXT = f"{int(server.VERSION.split('.')[0])+1}.0.0"


def release():
    return dict(tag_name="v"+NEXT, assets=[
        dict(name=name, browser_download_url=f"https://github.com/demo/qitai/releases/download/v{NEXT}/" + name,
             state="uploaded", digest="sha256:" + "f" * 64) for name in distribution._FILES.values()])


class DistributionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _Fixture.asyncSetUp
    new_hub = _Fixture.new_hub
    close_hub = _Fixture.close_hub
    api = _Fixture.api
    pair = _Fixture.pair

    async def test_version_checks_are_opt_in_and_have_no_implicit_public_repo(self):
        apk = self.hub.mobile.universal = self.base / "universal.apk"
        with ZipFile(apk, "w") as package:
            package.writestr("assets/universal-version.txt", "1.8.0")
        device = await self.pair()
        local = await self.api("mobile/check-update", phone=device)
        self.assertEqual(local["source"], "local")
        self.assertEqual(local["sha256"], hashlib.sha256(apk.read_bytes()).hexdigest())
        self.assertEqual(local["url"], self.mobile + "/android/Qitai-Universal.apk")
        await self.api("distribution/status", phone=device, status=403)
        self.assertEqual((await self.api("distribution/check"))["repository"], "")
        for repo in ("localhost", "org/..", "demo/x?ref=v", "org/a/b", "https://github.com/demo/qitai", []):
            await self.api("distribution/config", dict(repository=repo), status=400)
        await self.api("distribution/config", dict(repository="demo/qitai"))
        self.assertEqual(self.new_hub().distribution.repo(), "demo/qitai")
        valid = distribution.parse_release("demo/qitai", release())
        with patch.object(self.hub.distribution, "latest", return_value=valid):
            info = await self.api("distribution/check")
            self.assertTrue(info["newer"])
            with patch.object(self.hub.distribution, "latest", return_value=dict(valid, version="1.10.0")):
                self.assertFalse((await self.api("distribution/check"))["newer"])
            self.assertEqual(set(info["release"]["assets"]), {"windows", "android", "portable"})
            remote = await self.api("mobile/check-update", phone=device)
            self.assertEqual((remote["source"], remote["version"]), ("github", NEXT))
        with patch.object(self.hub.distribution, "latest", side_effect=ValueError()):
            self.assertEqual((await self.api("mobile/check-update", phone=device))["url"], local["url"])
        await self.api("distribution/config", dict(repository=""))

    async def test_older_public_release_does_not_replace_local_beta(self):
        repo = "demo/qitai"
        await self.api("distribution/config", dict(repository=repo, preview=True))
        apk = self.hub.mobile.universal = self.base / "universal.apk"
        with ZipFile(apk, "w") as package:
            package.writestr("assets/universal-version.txt", server.VERSION)
        device = await self.pair()
        published = distribution.parse_release(repo, release())
        # The local beta must win over older releases and same-version previews.
        for remote_version in ("2.5.0", "2.6.0", server.VERSION):
            remote = dict(published, version=remote_version, preview=True)
            with self.subTest(remote=remote_version), patch.object(self.hub.distribution, "latest", return_value=remote):
                self.assertFalse((await self.api("distribution/check"))["newer"])
                result = await self.api("mobile/check-update", phone=device)
                self.assertEqual((result["source"], result["version"]), ("local", server.VERSION))
                self.assertEqual(result["url"], self.mobile + "/android/Qitai-Universal.apk")

    async def test_channel_is_explicit_and_uses_complete_releases(self):
        repo = "demo/qitai"
        configured = await self.api("distribution/config", dict(repository=repo))
        self.assertFalse(configured["preview"])
        await self.api("distribution/config", dict(repository=repo, preview=True))
        self.assertTrue(self.new_hub().distribution.preview(repo))
        beta = dict(release(), prerelease=True)
        partial = dict(beta, assets=beta["assets"][:1])
        with self.assertRaises(ValueError):
            distribution.select_preview(repo, [None, partial, dict(beta, draft=True), dict(beta, assets=None)])
        parsed = distribution.select_preview(repo, [partial, beta])
        self.assertTrue(parsed["preview"])
        self.assertIn("portable", parsed["assets"])
        self.assertNotIn("preview", distribution.select_preview(repo, [beta, release()]))
        await self.api("distribution/config", dict(repository="", preview=True))
        self.assertFalse(self.hub.distribution.preview(repo))

    def test_untrusted_release_and_cli_output(self):
        for change in (dict(draft=True), dict(prerelease=True), dict(assets=[]), dict(tag_name="other")):
            with self.assertRaises(ValueError):
                distribution.parse_release("demo/qitai", dict(release(), **change))
        data = release()
        data["assets"][0]["browser_download_url"] = "https://example.org/setup"
        data["assets"][1]["digest"] = None
        with self.assertRaises(ValueError):
            distribution.parse_release("demo/qitai", data)
        rows = [{"ip":"100.64.0.7","rank":1}]
        with patch.object(distribution.Path, "is_file", return_value=False):
            self.assertEqual(distribution.tail_status(rows)["status"], "unverified")
        raw = b'{"TailscaleIPs":["100.64.0.7"],"BackendState":"Running","Peer":{"secret":{}}}'
        with patch.object(distribution.Path, "is_file", return_value=True), patch.object(
                distribution.subprocess, "run", return_value=SimpleNamespace(stdout=raw)):
            tail = distribution.tail_status(rows)
            self.assertEqual((tail["ip"], tail["status"]), ("100.64.0.7", "ready"))
            self.assertNotIn("secret", str(tail))


del _Fixture
