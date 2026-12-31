"""Portable-build boundaries. Runtime checks use tools/windows/smoke.py on Windows."""
import hashlib
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

import desktop
from tools.windows import build, qitai_windows


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def test_source_uses_original_profile_and_startup_key(self):
        self.assertFalse(desktop.BUNDLED)
        self.assertEqual(desktop.DATA, desktop.ROOT / ".state")
        self.assertEqual(desktop.RUN_NAME, "Qitai.ProjectHub")

    def test_installed_uses_launcher_for_picker_and_autostart(self):
        exe = self.data / "栖台 app" / "Qitai.exe"
        selected = str(self.data / "原文件.png")
        with (patch.object(desktop, "BUNDLED", True), patch.object(desktop, "LAUNCHER", exe),
              patch.object(desktop, "LOG", self.data / "launcher.log"),
              patch.object(desktop.subprocess, "run") as run):
            self.assertEqual(desktop._startup_command(), f'"{exe}" --background')
            run.return_value.stdout = selected.encode("utf-8")
            self.assertEqual(desktop.pick_path("file"), selected)
            self.assertEqual(run.call_args.args[0], [str(exe), "--pick", "file"])
            with self.assertRaises(ValueError):
                desktop.pick_path("bad-kind")
            run.assert_called_once()

    def test_busy_port_does_not_silently_relocate_existing_profile(self):
        with socket.socket() as bound:
            bound.bind(("127.0.0.1", 0))
            bound.listen()
            port = bound.getsockname()[1]
            (self.data / "desktop.port").write_text(str(port), "ascii")
            with self.assertRaisesRegex(RuntimeError, str(port)):
                qitai_windows.choose_port(self.data)
            with self.assertRaisesRegex(RuntimeError, str(port)):
                qitai_windows.choose_port(self.data, port)
        self.assertEqual(qitai_windows.choose_port(self.data), port)

    def test_new_profile_can_skip_another_instance(self):
        with patch.object(qitai_windows.socket, "socket") as constructor:
            bind = constructor.return_value.__enter__.return_value.bind
            bind.side_effect = [OSError(), None]
            self.assertEqual(qitai_windows.choose_port(self.data), 8788)
            self.assertEqual(bind.call_count, 2)
            bind.side_effect = OSError()
            (self.data / "library.json").write_text("{}", "ascii")
            with self.assertRaises(RuntimeError):
                qitai_windows.choose_port(self.data)
            self.assertEqual(bind.call_count, 3)

    def test_offline_cache_refuses_missing_corrupt_or_unapproved_artifacts(self):
        row = {"url": "https://files.pythonhosted.org/packages/test.whl",
               "sha256": hashlib.sha256(b"ok").hexdigest()}
        with patch.object(build, "CACHE", self.data):
            with self.assertRaises(FileNotFoundError):
                build.cached(row, True)
            file = self.data / "test.whl"
            file.write_bytes(b"broken")
            with self.assertRaises(ValueError):
                build.cached(row, True)
            file.write_bytes(b"ok")
            self.assertEqual(build.cached(row, True), file)
            with self.assertRaises(ValueError):
                build.cached(dict(row, url="https://mirror.invalid/test.whl"), True)

    def test_allowlist_excludes_private_artifacts(self):
        out = self.data / "bundle"
        build.application(out, True)
        self.assertTrue((out / "app/qitai_windows.py").is_file())
        self.assertFalse((out / "app/dist").exists())
        self.assertFalse((out / "app/.state").exists())
        self.assertFalse((out / "app/tests").exists())
        self.assertFalse((out / "app/test-output").exists())
        self.assertTrue((out / "app/web/app.js").is_file())
        self.assertTrue((out / "app/guest/gate.js").is_file())
        for module in ("visitor_probe", "official", "official_quota"):
            self.assertTrue((out / "app" / (module + ".py")).is_file(), module)
        self.assertFalse((out / "app/control").exists())
        self.assertFalse((out / "app/official.json").exists())
        self.assertEqual(build.APK, "dist/Qitai-Universal.apk")
