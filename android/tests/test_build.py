"""Tool discovery using empty local fixture files, with no Android SDK required."""
import os
import io
import zipfile
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from android import build


class ToolchainTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def files(self, directory, *names):
        for name in names:
            path = directory / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        return directory

    def test_paths_from_android_studio_and_relative_dirs(self):
        props = self.root / "local.properties"
        self.assertEqual(build.local_paths(props), {})
        sdk = self.root / "Android SDK"
        escaped = str(sdk).replace("\\", "\\\\").replace(":", r"\:")
        props.write_text(f"# private paths\nsdk.dir={escaped}\njava.home = tools/jdk\n"
                         "other=value\n", encoding="utf-8-sig")
        paths = build.local_paths(props)
        self.assertEqual(paths, {"sdk.dir": sdk, "java.home": self.root / "tools/jdk"})
        with patch.dict(os.environ, {"ANDROID_HOME": str(self.root / "alternate")}):
            self.assertEqual(next(build.sdk_roots(paths)), self.root / "alternate")

    def test_studio_jdk_and_newest_complete_stable_tools(self):
        studio = self.root / "Studio"
        jdk = self.files(studio / "jbr/bin", *(name + build.EXE for name in ("javac", "java", "keytool")))
        sdk = self.root / "sdk"
        platform = sdk / f"platforms/android-{build.COMPILE_SDK}/android.jar"
        self.files(platform.parent, platform.name)
        tools = sdk / "build-tools"
        for version in ("35.9.0", "35.10.0", "36.0.0-rc1"):
            self.files(tools / version, "aapt2" + build.EXE, "zipalign" + build.EXE,
                       "lib/d8.jar", "lib/apksigner.jar", "core-lambda-stubs.jar")
        self.files(tools / "36.0.0", "aapt2" + build.EXE)
        with patch.dict(os.environ, {"ANDROID_STUDIO": str(studio), "ANDROID_SDK_ROOT": str(sdk)},
                        clear=True), patch.object(build, "local_paths", return_value={}), \
                patch.object(build.shutil, "which", return_value=None):
            self.assertEqual(build.toolchain(), (jdk, platform, tools / "35.10.0"))


    def test_universal_manifest_and_personal_version_are_separate(self):
        personal = build.MANIFEST.read_bytes()
        universal = build.ElementTree.parse(build.universal_manifest(self.root)).getroot()
        self.assertEqual(personal, build.MANIFEST.read_bytes())
        self.assertNotEqual(universal.get("package"), build.PACKAGE)
        self.assertEqual(universal.get("package"), "cn.qitai.universal")
        self.assertGreater(build.UNIVERSAL_CODE, 13)  # Universal 2.6.0
        self.assertGreater(build.SHELL_VERSION, 12)  # Migration 2.6.0
        attr = build._android
        self.assertEqual(universal.get(attr + "versionName"), build.UNIVERSAL_VERSION)
        self.assertEqual(int(universal.get(attr + "versionCode")), build.UNIVERSAL_CODE)
        app = universal.find("application")
        self.assertEqual(app.get(attr + "allowBackup"), "false")
        self.assertEqual(app.find("activity").get(attr + "name"), "cn.qitai.hub.MainActivity")
        self.assertEqual(app.find("activity/intent-filter/data").get(attr + "scheme"), "qitai-universal")
        self.assertEqual(app.find("activity/intent-filter/data").get(attr + "host"), "pair")
        self.assertEqual([node.get(attr + "name") for node in universal.findall("uses-permission")],
                         ["android.permission.INTERNET", "android.permission.RECORD_AUDIO",
                          "android.permission.MODIFY_AUDIO_SETTINGS", "android.permission.ACCESS_NETWORK_STATE",
                          "android.permission.POST_NOTIFICATIONS", "android.permission.RECEIVE_BOOT_COMPLETED"])
        for name in ("MessageJob", "ReaderActivity"):
            component = next(c for c in app if c.get(attr + "name") == f"cn.qitai.hub.{name}")
            self.assertEqual(component.get(attr + "exported"), "false")
            if name == "MessageJob":
                self.assertEqual(component.get(attr + "permission"), "android.permission.BIND_JOB_SERVICE")

    def test_universal_resources_have_no_server_identity(self):
        from releases import WEB_FILES, web_asset
        assets, gen, data = (self.root / item for item in ("assets", "gen", "state"))
        assets.mkdir()
        with patch("releases.Releases", side_effect=AssertionError("Unexpected server identity")):
            version, content = build.generate(gen, assets, data, universal=True)
        self.assertFalse(data.exists())
        self.assertEqual(version, build.UNIVERSAL_CODE)
        self.assertEqual((assets / "builtin.zip").read_bytes(), content)
        self.assertEqual((assets / "qitai-sync.js").read_bytes(), (build.ROOT / "web/qitai-sync.js").read_bytes())
        self.assertEqual((assets / "universal-version.txt").read_bytes(), build.UNIVERSAL_VERSION.encode("ascii"))
        self.assertGreater(build.UNIVERSAL_CODE, 1)
        self.assertGreater(build.SHELL_VERSION, 2)
        self.assertRegex(build.SHELL_NAME, r"^\d+\.\d+\.\d+$")
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            self.assertEqual(z.namelist(), list(WEB_FILES))
            for name in WEB_FILES:
                self.assertEqual(z.read(name), web_asset(build.ROOT / "web", name))
            self.assertIn(b"window.qitaiOpenMessage", z.read("app.js"))
            self.assertIn(b"window.QitaiInbox", z.read("app.js"))
            self.assertIn(b".in-box", z.read("style.css"))
        info = (gen / "cn/qitai/hub/BuildInfo.java").read_text(encoding="ascii")
        self.assertIn("UNIVERSAL = true", info)
        self.assertIn('UPDATE_KEY = ""', info)
        self.assertIn('FEED = ""', info)
        self.assertIn('FEED_KEY = ""', info)

        self.assertIn("FEED_FLOOR = 0", info)

    def test_publisher_floor_requires_explicit_publisher(self):
        assets, gen, data = (self.root / item for item in ("assets", "gen", "state"))
        assets.mkdir()
        for invalid in (1, -1, True, 2**31):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                build.generate(gen, assets, data, universal=True, publisher_floor=invalid)
        with patch.object(build, "publisher_config", return_value=("https://example.org/ui", "pin")):
            build.generate(gen, assets, data, universal=True, publisher="publisher.json", publisher_floor=2)
        info = (gen / "cn/qitai/hub/BuildInfo.java").read_text(encoding="ascii")
        self.assertIn('FEED_KEY = "pin"', info)
        self.assertIn("FEED_FLOOR = 2", info)

    def test_universal_build_guards_existing_state_and_apk(self):
        with patch.object(build, "ROOT", self.root), patch.object(build, "toolchain", side_effect=AssertionError):
            with self.assertRaises(SystemExit):
                build.build(self.root / ".state", self.root / "dist/test.apk", universal=True)
            with self.assertRaises(SystemExit):
                build.build(self.root / ".universal-signing", self.root / "dist/Qitai.apk", universal=True)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
