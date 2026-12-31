"""Inventory guards are OS independent. The Windows test uses a disposable user layout."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "packaging/windows"
sys.path.insert(0, str(SCRIPTS))
try:
    import build_setup
    import smoke_setup
finally:
    sys.path.pop(0)


class WindowsSetupTests(unittest.TestCase):
    def test_staging_rejects_private_files_and_reserved_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "测试 staging"
            root.mkdir()
            for name in (".state", "password.txt", "private.key", "releases.p12",
                         "profiles.json", "signing-key.pem", "Uninstall.exe", ".qitai-installed"):
                private = root / name
                private.touch()
                with self.subTest(name=name), self.assertRaises(ValueError):
                    list(build_setup.entries(root))
                private.unlink()

    def test_private_official_directory_and_controller_are_not_installer_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app/official.py").write_text("# desktop client")
            self.assertEqual([name for name, _ in build_setup.entries(root)], ["app/official.py"])
            for name in ("official", "control", "App/Official", "app/control"):
                with self.subTest(name=name), tempfile.TemporaryDirectory() as data:
                    staging = Path(data)
                    (staging / name).mkdir(parents=True)
                    with self.assertRaises(ValueError):
                        list(build_setup.entries(staging))

    def test_nested_links_are_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            root.mkdir()
            try:
                (root / "link").symlink_to(Path(tmp), target_is_directory=True)
            except OSError:
                # Windows may prohibit unprivileged symlinks. Exercise the same
                # rejection path without requesting developer-mode changes.
                with patch.object(Path, "is_symlink", return_value=True), self.assertRaises(ValueError):
                    list(build_setup.entries(root))
                return
            with self.assertRaises(ValueError):
                list(build_setup.entries(root))

    def test_no_output_inside_application_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = smoke_setup.fake(Path(tmp))
            with self.assertRaises(ValueError):
                build_setup.build(source, source / "app/Qitai-Setup.exe")

    if os.name == "nt":
        def test_installer_upgrade_and_removal(self):
            smoke_setup.exercise()
