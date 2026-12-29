"""Release metadata checks use only the checkout and synthetic APK fixtures."""

from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import check_version as versions


class VersionCheckTests(unittest.TestCase):
    def test_current_source_matches_release_without_sdk(self):
        with patch("subprocess.run", side_effect=AssertionError("Unexpected SDK invocation")):
            self.assertEqual(versions.check(), [])

    def test_server_literal_is_unique_and_never_executed(self):
        self.assertEqual(versions.server_version('VERSION = "1.2.3"\nraise RuntimeError'), "1.2.3")
        for body in ("", 'VERSION = "1.2.3"\nVERSION = "1.2.3"', "VERSION = lookup()"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                versions.server_version(body)

    def test_detects_stale_desktop_builders_and_independent_android_codes(self):
        scripts = [
            {"VERSION": "old"},
            {"version": lambda: "old"},
            {"SHELL_NAME": versions.VERSION, "SHELL_VERSION": versions.MIGRATION_CODE - 1,
             "UNIVERSAL_VERSION": "old", "UNIVERSAL_CODE": float(versions.UNIVERSAL_CODE),
             "UNIVERSAL_PACKAGE": versions.MIGRATION_PACKAGE},
        ]
        with patch.object(versions.runpy, "run_path", side_effect=scripts), \
                patch.object(versions, "server_version", return_value="old"):
            issues = "\n".join(versions.check())
        for label in ("server.py", "Windows portable", "Windows installer", "SHELL_VERSION",
                      "UNIVERSAL_VERSION", "UNIVERSAL_CODE", "UNIVERSAL_PACKAGE"):
            self.assertIn(label, issues)

    def test_manifest_drift_and_malformed_versions_fail_closed(self):
        manifest = versions.ElementTree.Element("manifest")
        with patch.object(versions.ElementTree, "parse", return_value=versions.ElementTree.ElementTree(manifest)), \
                patch.object(versions.runpy, "run_path", side_effect=[
                    {"VERSION": versions.VERSION}, {"version": lambda: versions.VERSION},
                    {"SHELL_NAME": versions.VERSION, "SHELL_VERSION": versions.MIGRATION_CODE,
                     "UNIVERSAL_VERSION": versions.VERSION, "UNIVERSAL_CODE": versions.UNIVERSAL_CODE,
                     "UNIVERSAL_PACKAGE": versions.UNIVERSAL_PACKAGE}]):
            issues = "\n".join(versions.check())
        self.assertIn("manifest versionCode", issues)
        self.assertIn("manifest versionName", issues)
        with patch.object(versions, "source_versions", side_effect=ValueError("private-path")), \
                patch("sys.argv", ["check_version.py"]), patch("sys.stdout", new_callable=StringIO) as out:
            self.assertEqual(versions.main(), 1)
            self.assertNotIn("private-path", out.getvalue())

    def test_apk_checks_package_code_name_and_bundled_version(self):
        with tempfile.TemporaryDirectory() as temp, patch("subprocess.run") as run:
            apk = Path(temp) / "Qitai Universal.apk"
            asset = "assets/universal-version.txt"
            with ZipFile(apk, "w") as package:
                package.writestr(asset, versions.VERSION)
            run.return_value.stdout = (f"package: name='{versions.UNIVERSAL_PACKAGE}' "
                                       f"versionCode='{versions.UNIVERSAL_CODE}' "
                                       f"versionName='{versions.VERSION}' platformBuildVersionCode='36'\n").encode()
            self.assertEqual(versions.check(apk, "sdk-aapt2"), [])
            self.assertEqual(run.call_args.args[0], ["sdk-aapt2", "dump", "badging", str(apk.resolve())])
            with ZipFile(apk, "w") as package:
                package.writestr(asset, "old")
            run.return_value.stdout = b"package: name='other' versionCode='1' versionName='old'\n"
            issues = "\n".join(versions.check(apk))
            for label in ("APK package", "APK versionCode", "APK versionName", "APK universal-version.txt"):
                self.assertIn(label, issues)
            run.return_value.stdout = b"missing metadata"
            self.assertTrue(versions.check(apk))
            run.side_effect = subprocess.TimeoutExpired("aapt2", 45)
            self.assertTrue(versions.check(apk))
            apk.write_bytes(b"not an APK")
            self.assertTrue(versions.check(apk))


if __name__ == "__main__":
    unittest.main()
