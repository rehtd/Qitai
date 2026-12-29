import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from entry_hints import suggest_entry


class EntryHintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "project"
        self.base.mkdir()

    def put(self, name, data=""):
        path = self.base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def test_next_for_ssr_and_static_export(self):
        for meta in ({"dependencies": {"next": "15"}},
                     {"devDependencies": {"next": "latest"}},
                     {"scripts": {"start": "next start -p 4587"}}):
            self.put("package.json", json.dumps(meta))
            hint = suggest_entry(self.base)
            for expected in ("Next.js", "服务端渲染", "HTTP 端口", "静态导出", "out"):
                self.assertIn(expected, hint)
            self.assertNotRegex(hint, r"\d{2,}")
        config = self.put("next.config.ts", "export default {output: 'export'}")
        self.assertIn("Next.js", suggest_entry(config))

    def test_compose_uses_published_port_without_reading_secrets(self):
        for name in ("compose.yaml", "docker-compose.yml", "docker-compose.yaml", "compose.yml"):
            path = self.put(name, "services:\n  web:\n    environment:\n      PASSWORD: secret")
            with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
                hint = suggest_entry(path)
                self.assertIn("Docker Compose", hint)
                self.assertIn("映射到电脑", hint)
                self.assertNotIn("secret", hint)

    def test_python_frameworks_and_local_only_interfaces(self):
        for name, code, expected in (
            ("manage.py", "from django.core.management import execute_from_command_line", "Django"),
            ("app.py", "import gradio as gr\ngr.Interface().launch()", "Gradio"),
            ("demo.py", "from gradio import Blocks", "Gradio"),
            ("main.py", "print(123)", "终端"),
            ("cli.py", "import argparse", "命令行"),
            ("gui.py", "from PyQt6.QtWidgets import QApplication", "桌面"),
            ("main.py", "import tkinter as tk", "桌面"),
        ):
            with self.subTest(code=code):
                file = self.put(name, code)
                hint = suggest_entry(file)
                self.assertIn(expected, hint)
                self.assertIn("HTTP 端口", hint)
                self.assertNotRegex(hint, r"\d{2,}")
        self.assertIn("Django", suggest_entry(self.base))

    def test_split_requires_both_project_markers(self):
        self.put("frontend/package.json", "{}")
        self.put("backend/notes.txt", "nothing")
        self.assertEqual(suggest_entry(self.base), "")
        self.put("backend/main.py", "from fastapi import FastAPI")
        hint = suggest_entry(self.base)
        self.assertIn("前端网页", hint)
        self.assertIn("同源代理", hint)
        self.assertNotIn("后端端口", hint)

    def test_other_common_project_types(self):
        for package, expected in (
            ({"dependencies": {"express": "^4"}}, "Node.js"),
            ({"devDependencies": {"electron": "^30"}}, "桌面"),
            ({"bin": {"tool": "tool.js"}}, "命令行"),
            ({"dependencies": {"astro": "latest"}}, "前端"),
        ):
            file = self.put("package.json", json.dumps(package))
            self.assertIn(expected, suggest_entry(file))
        for marker in ("pom.xml", "go.mod", "build.gradle.kts", "Cargo.toml"):
            self.assertIn("若项目提供网页", suggest_entry(self.put(marker)))

    def test_no_match_is_empty(self):
        self.assertEqual(suggest_entry(self.base), "")
        self.assertEqual(suggest_entry(self.base / "missing"), "")
        for invalid in ("{", "[]", "null", "[" * 8000 + "]" * 8000,
                        '{"name":"next", "dependencies": ["next"], "scripts":{"dev":42}}',
                        '{"description":"next dev", "scripts":{"test":"echo next dev"}}',
                        '{"dependencies":{"next":""}}'):
            self.put("package.json", invalid)
            self.assertEqual(suggest_entry(self.base), "")
        self.put("manage.py", "# import gradio\nimport django_tools")
        self.assertEqual(suggest_entry(self.base), "")

    def test_only_small_text_entry_files(self):
        path = self.put("app.py", "import gradio\n" + "x" * 65536)
        self.assertEqual(suggest_entry(self.base), "")
        for bad in (b"import gradio\n\xff", b"import gradio\x00"):
            path.write_bytes(bad)
            self.assertEqual(suggest_entry(self.base), "")
        with patch.object(Path, "open", side_effect=PermissionError):
            self.assertEqual(suggest_entry(path), "")

    def test_no_execution_or_untrusted_values_in_hint(self):
        self.put("app.py", "import gradio as gr\nraise AssertionError('private-value')")
        with (patch("subprocess.Popen", side_effect=AssertionError),
              patch("socket.socket", side_effect=AssertionError)):
            hint = suggest_entry(self.base)
        self.assertIn("Gradio", hint)
        self.assertNotIn("private-value", hint)
        self.assertNotIn(str(self.base), hint)

    def test_no_hidden_parent_escape_or_arbitrary_file_reads(self):
        hidden = self.put(".private/child/app.py", "import gradio")
        unusual = self.put("secrets.py", "import gradio")
        self.put(".env", "secret")
        self.put("app.py.bak", "import gradio")
        outside = self.put("../app.py", "import gradio")
        with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
            for path in (self.base, hidden, hidden.parent, unusual, outside, outside.parent):
                self.assertEqual(suggest_entry(path), "")

    def test_linked_files_are_not_read(self):
        outside = self.put("../real.py", "import gradio")
        alias = self.base / "app.py"
        try:
            alias.hardlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Hard links unavailable")
        with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
            self.assertEqual(suggest_entry(alias), "")
            self.assertEqual(suggest_entry(self.base), "")

    def test_linked_subdirectory_is_ignored(self):
        outside = self.put("../web/package.json", '{"dependencies":{"next":"14"}}')
        self.put("backend/main.py")
        alias = self.base / "frontend"
        try:
            alias.symlink_to(outside.parent, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Symbolic links unavailable")
        self.assertEqual(suggest_entry(self.base), "")
        self.assertEqual(suggest_entry(alias), "")
        self.assertEqual(suggest_entry(alias / "package.json"), "")


if __name__ == "__main__":
    unittest.main()
