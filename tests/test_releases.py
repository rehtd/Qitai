import base64
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import releases


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data = root / "state"
        self.mobile = self.data / "mobile"
        self.web = root / "web"
        for name in releases.WEB_FILES:
            path = self.web / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"栖台 {name}".encode())
        self.app_js = self.web / "app.js"
        self.service = releases.Releases(self.data, self.web)

    def test_packaged_refresh_is_idempotent(self):
        initial = self.service.refresh_installed("2.3.0")
        self.assertEqual((initial["version"], initial["uiGeneration"]), (1, 1))
        self.assertEqual(self.service.refresh_installed("2.3.0")["version"], 1)
        self.app_js.write_bytes(b"next")
        self.assertEqual(self.service.refresh_installed("2.3.1")["version"], 2)
        self.assertEqual(self.service.refresh_installed("2.3.1")["version"], 2)
        self.assertEqual(self.service.bundle(2), releases._snapshot(self.web))

    def test_public_feed_is_separate_and_reproducible(self):
        from android.publish_feed import export
        from android.build import publisher_config
        url = "https://updates.example.org/ui"
        root = self.data.parent
        for i in (1, 2, 3):
            if i == 3:
                self.app_js.write_bytes(b"next")
            dest = root/f"feed-{i}"
            status = export(self.data, self.web, dest, url, "界面更新")
            self.assertEqual(status["version"], 2 if i == 3 else 1)
            name = status["sha256"] + ".zip"
            self.assertEqual(set(x.name for x in dest.iterdir()), {"publisher.json", "latest.json", name})
            self.assertEqual(publisher_config(dest/"publisher.json"), (url, self.service.public_key()))
            self.assertEqual((dest/name).read_bytes(), self.service.bundle(status["version"]))
            self.assertEqual(json.loads((dest/"latest.json").read_bytes()), self.service.envelope())
        with self.assertRaises(ValueError):
            export(self.data,self.web,self.data/"public",url,"")
        with self.assertRaises(ValueError):
            export(self.data,self.web,root/"feed-1",url,"")
        for bad in ("http://example.com", "https://u:p@example.org", "https://example.org/ui/../x",
                    "https://example.org/p?token=1", "https://evil.example:65536/"):
            with self.assertRaises(ValueError):
                export(self.data,self.web,root/"unsafe",bad,"")
        self.assertFalse((root/"unsafe").exists())

    def verified_bundle(self):
        envelope = self.service.envelope()
        self.assertEqual(set(envelope), {"signature", "payload"})
        key = serialization.load_der_public_key(base64.b64decode(self.service.public_key(), validate=True))
        self.assertIsInstance(key.curve, ec.SECP256R1)
        payload = base64.b64decode(envelope["payload"], validate=True)
        signature = base64.b64decode(envelope["signature"], validate=True)
        key.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
        meta = json.loads(payload)
        self.assertEqual(meta["app"], "qitai")
        self.assertEqual(meta["minShell"], 1)
        self.assertIsInstance(meta["created"], int)
        bundle = self.service.bundle(meta["version"])
        self.assertEqual(len(bundle), meta["size"])
        self.assertEqual(hashlib.sha256(bundle).hexdigest(), meta["sha256"])
        return meta, bundle

    def test_lazy_signed_zip_contains_only_whitelisted_assets(self):
        self.assertFalse(self.mobile.exists())
        (self.web / "private.txt").write_bytes(b"private")
        meta, bundle = self.verified_bundle()
        self.assertEqual(meta["version"], 1)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(tuple(archive.namelist()), releases.WEB_FILES)
            for name in archive.namelist():
                self.assertEqual(archive.read(name), (self.web / name).read_bytes())
        os.utime(self.app_js, (1, 1))
        status = self.service.status()
        self.assertFalse(status["changed"])
        self.assertFalse(status["canRollback"])
        with self.assertRaises(ValueError):
            self.service.rollback()

    def test_explicit_publish_restart_and_rollback(self):
        self.assertEqual(self.service.publish("首次发布")["version"], 1)
        public = self.service.public_key()
        meta, initial = self.verified_bundle()
        self.app_js.write_bytes(b"console.log(2)")
        self.service = releases.Releases(self.data, self.web)
        self.assertEqual(public, self.service.public_key())
        self.assertTrue(self.service.status()["changed"])
        self.assertEqual((meta, initial), self.verified_bundle())
        published = self.service.publish("第二版")
        self.assertEqual(published["version"], 2)
        self.assertTrue(published["canRollback"])
        self.assertFalse(published["changed"])
        self.assertEqual(self.verified_bundle()[0]["notes"], "第二版")
        rolled_back = self.service.rollback()
        self.assertEqual(rolled_back["version"], 3)
        self.assertTrue(rolled_back["changed"])
        self.assertEqual(self.verified_bundle()[1], initial)
        self.assertEqual(public, self.service.public_key())

    def test_new_versions_even_when_unchanged_and_expiry(self):
        for n in range(1, 6):
            self.assertEqual(self.service.publish(str(n))["version"], n)
        self.assertEqual(self.service.bundle(3), self.service.bundle(5))
        self.assertEqual(sorted(p.stem for p in self.mobile.glob("*.json")), ["3", "4", "5"])
        self.assertEqual(sorted(p.stem for p in self.mobile.glob("*.zip")), ["3", "4", "5"])
        for invalid in (-1, 0, 1, 2, 6, "3", "../5", True, 3.0):
            with self.subTest(version=invalid), self.assertRaises(ValueError):
                self.service.bundle(invalid)

    def test_probe_does_not_read_or_compress_assets(self):
        self.assertEqual(self.service.latest_version(), 1)
        self.service.publish("新版")
        with patch.object(releases, "_snapshot", side_effect=AssertionError), \
                patch.object(releases, "_read", side_effect=AssertionError):
            self.assertEqual(self.service.latest_version(), 2)

    def test_corrupt_manifest_and_modified_zip_are_rejected(self):
        original, bundle = self.verified_bundle()
        manifest = self.mobile / "1.json"
        envelope = self.service.envelope()
        modified = dict(original, notes="未经发布的内容")
        wrong = base64.b64encode(json.dumps(modified).encode()).decode()
        manifest.write_bytes(json.dumps(dict(envelope, payload=wrong)).encode())
        with self.assertRaises(ValueError):
            self.service.envelope()
        manifest.write_bytes(json.dumps(envelope).encode())
        (self.mobile / "1.zip").write_bytes(bundle[:-1] + bytes([bundle[-1] ^ 1]))
        with self.assertRaises(ValueError):
            self.service.bundle(1)

    def test_failed_commit_does_not_hide_or_reuse_a_committed_build(self):
        first = self.service.envelope()
        self.app_js.write_bytes(b"new")
        atomic = releases._atomic

        def fail_manifest(path, content):
            if path.name == "2.json":
                raise OSError("interrupted")
            atomic(path, content)

        with patch.object(releases, "_atomic", side_effect=fail_manifest):
            with self.assertRaises(OSError):
                self.service.publish("不会完成")
        self.service = releases.Releases(self.data, self.web)
        self.assertEqual(first, self.service.envelope())
        with self.assertRaises(ValueError):
            self.service.bundle(2)
        self.assertEqual(self.service.publish("恢复发布")["version"], 2)
        self.assertEqual(self.verified_bundle()[0]["notes"], "恢复发布")

    def test_missing_key_is_not_silently_regenerated(self):
        self.service.status()
        key = self.mobile / "signing-key.pem"
        key.unlink()
        with self.assertRaises(ValueError):
            self.service.public_key()
        self.assertFalse(key.exists())

    def test_draft_limit_and_missing_file_leave_live_version_usable(self):
        initial = self.service.bundle(1)
        self.app_js.write_bytes(b"x" * releases.LIMIT)
        with self.assertRaises(ValueError):
            self.service.publish("too large")
        self.app_js.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.service.publish("missing")
        self.assertTrue(self.service.status()["changed"])
        self.assertEqual(initial, self.service.bundle(1))

    def test_symlink_files_and_directories_are_not_published(self):
        self.service.status()
        outside = self.web.parent / "unrelated"
        outside.write_bytes(b"unrelated")
        self.app_js.unlink()
        try:
            self.app_js.symlink_to(outside)
        except OSError:
            self.skipTest("Windows symlinks are unavailable")
        with self.assertRaises(ValueError):
            self.service.publish("file link")
        self.app_js.unlink()
        self.app_js.write_bytes(b"valid")
        vendor = self.web / "vendor"
        moved = self.web.parent / "other"
        vendor.rename(moved)
        vendor.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.service.publish("directory link")
        self.assertEqual(self.service.status()["version"], 1)


if __name__ == "__main__":
    unittest.main()
