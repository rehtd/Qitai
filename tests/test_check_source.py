from io import BytesIO, StringIO
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from tools import check_source as source


class CheckSourceTests(unittest.TestCase):
    def setUp(self):
        self.files = {name: b"example\n" for name in source.REQUIRED}
        self.files["LICENSE"] = (source.ROOT / "LICENSE").read_bytes()
        self.files["android/local.properties.example"] = b"# sdk.dir=~/Android/Sdk"
        self.files[".github/workflows/tests.yml"] = b"name: Tests"

    def archive(self, extra=None, prefix=""):
        result = BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as package:
            if prefix:
                package.writestr(prefix, b"")
            for name, data in self.files.items():
                package.writestr(prefix + name, data)
            for name, data in (extra or {}).items():
                package.writestr(name, data)
        result.seek(0)
        return result

    def test_clean_zip_flat_and_top_level_folder_without_git(self):
        with patch("subprocess.check_output", side_effect=AssertionError):
            for prefix in ("", "Qitai-2.3.0/"):
                self.assertEqual([], source.check(self.archive(prefix=prefix)))

    def test_missing_empty_and_wrong_license(self):
        del self.files["PRIVACY.md"]
        self.files["CONTRIBUTING.md"] = b"  "
        self.files["LICENSE"] = b"Apache License Version 2.0"
        errors = "\n".join(source.check(self.archive()))
        for name in ("PRIVACY.md", "CONTRIBUTING.md", "LICENSE"):
            self.assertIn(name, errors)

    def test_private_state_local_configuration_credentials_and_build_output(self):
        for name in (".state/cache.txt", ".env.production", "sharing/publisher.json",
                     "sharing/direct/preview.html", "examples/library.json", "profiles.json",
                     "secrets.txt", "android/local.properties", "android/app/BuildInfo.java",
                     "signing/password.txt", "release.p12", "secret.jks", "id_rsa",
                     "notes.py.bak", "adapter.pem", "debug.apk", "data.sqlite3-wal",
                     "test-output/file.md", "adapters/page.js", "a.zip", "a.tmp"):
            with self.subTest(name=name):
                self.assertTrue(source.check(self.archive({name: b"private"})))

    def test_credentials_and_local_paths_do_not_appear_in_diagnostics(self):
        for value in ("-----BEGIN " + "PRIVATE KEY-----", "ghp_" + "a" * 32,
                      "api_key = " + repr("example-user-token"),
                      "C:/Us" + "ers/LocalName/Android"):
            with self.subTest(kind=value[:2]):
                issues = source.check(self.archive({"personal-name.py": "# header\n" + value}))
                self.assertIn("line 2", str(issues))
                self.assertNotIn("personal-name", str(issues))
                self.assertNotIn(value, str(issues))

    def test_unsafe_mixed_duplicate_and_case_colliding_paths(self):
        for name in ("../outside.py", "/outside.py", "C:/outside.py", "x/./y.py",
                     "x//y.py", "x./y.py", "x/NUL.txt", "README.MD", "server.py/"):
            with self.subTest(name=name):
                self.assertTrue(source.check(self.archive({name: b""})))
        # Windows converts backslashes to slashes when writing ZipInfo. Test the raw archive.
        raw = self.archive({"x/y.py": b""}).getvalue().replace(b"x/y.py", b"x\\y.py")
        self.assertTrue(source.check(BytesIO(raw)))
        self.assertTrue(source.check(self.archive({"extra.md": b"abc"}, "root/")))

    def test_links_oversized_malformed_binary(self):
        link = ZipInfo("link.py")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.assertTrue(source.check(self.archive({link: "server.py"})))
        self.assertTrue(source.check(BytesIO(b"not a zip")))
        self.assertTrue(source.check(self.archive({"text.py": b"\0hidden"})))
        with patch.object(source, "MAX_FILE", 16):
            self.assertTrue(source.check(self.archive()))
        with patch.object(source, "MAX_TOTAL", 16):
            self.assertTrue(source.check(self.archive()))

    def test_git_uses_tracked_working_files_and_blocks_index_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            records = bytearray()
            for name, data in self.files.items():
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
                records += b"100644 hash 0\t" + name.encode() + b"\0"
            (root / ".env").write_text("untracked", encoding="utf-8")
            with patch("subprocess.check_output", return_value=bytes(records)) as git:
                self.assertEqual(source.check(root=root), [])
                self.assertEqual(git.call_args.args[0][:2], ["git", "ls-files"])
                git.return_value += b"120000 hash 0\tlink.py\0"
                self.assertTrue(source.check(root=root))
                git.return_value = bytes(records) + b"100644 hash 0\t.env\0"
                self.assertTrue(source.check(root=root))
                git.side_effect = FileNotFoundError("sensitive-name")
                self.assertNotIn("sensitive-name", str(source.check(root=root)))

    def test_cli_status_and_redacted_failure(self):
        with patch("sys.argv", ["check_source.py", "private-project.zip"]), \
                patch("sys.stdout", new_callable=StringIO) as out, \
                patch("tools.check_source.zipfile.ZipFile", side_effect=OSError("private-key")):
            self.assertEqual(source.main(), 1)
            self.assertNotIn("private", out.getvalue())


if __name__ == "__main__":
    unittest.main()
