"""Release evidence, report scope and automatic regression controls, with no live test command."""
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from quality import Quality, recommend
from qa import __main__ as center
from qa.__main__ import exclusive
from qa.suite import plan, snapshot, source_id


class QualityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.hub = SimpleNamespace(lib=SimpleNamespace(path=self.root / "library.json"))
        with patch.dict(os.environ, {"QITAI_TEST_RUN": "0"}):
            self.quality = Quality(self.hub, self.root)
        self.addAsyncCleanup(self.quality.close)
        (self.root / "web").mkdir()
        (self.root / "web/app.js").write_text("demo", encoding="utf8")

    def report(self, status="passed", number=1, suite="full", stale=False, truncate=False):
        key = f"20261226-080000-{number:06d}"
        folder = self.quality.output / key
        folder.mkdir(parents=True)
        sources = snapshot(self.root)
        stages = [dict(stage, status=status, exit=0 if status == "passed" else 1) for stage in plan(suite)]
        if truncate:
            stages.pop()
        data = dict(id=key, status=status, suite=suite, sources=sources,
                    fingerprint=source_id(sources), stages=stages, stale=stale)
        (folder / "report.json").write_text(json.dumps(data), encoding="utf8")
        (folder / "index.html").write_text("<title>Sample</title>", encoding="utf8")
        return data

    async def test_release_marker_expires_on_source_change(self):
        report = self.report()
        state = await self.quality.handle("quality/status", {})
        self.assertTrue(state["eligible"])
        with self.assertRaises(ValueError):
            await self.quality.check_release({"tested": "other"})
        await self.quality.check_release({"tested": report["fingerprint"]})
        (self.root / "web/app.js").write_text("next", encoding="utf8")
        state = await self.quality.handle("quality/status", {})
        self.assertEqual(state["changed"], ["手机界面"])
        self.assertFalse(state["eligible"])
        with self.assertRaises(ValueError):
            await self.quality.check_release({"tested": report["fingerprint"]})
        # Legacy/manual publishing never claims that a run has verified this source.
        await self.quality.check_release({"notes": "manual"})

    async def test_compatibility_neither_replaces_nor_grants_release(self):
        self.report(suite="compat")
        state = self.quality._status()
        self.assertFalse(state["eligible"])
        self.assertFalse(state["baseline"])
        self.report(number=2)
        self.report(number=3, suite="compat-local", status="failed")
        self.assertTrue(self.quality._status()["eligible"])

    async def test_passing_summary_alone_is_insufficient(self):
        self.report(suite="quick")
        self.report(number=2, truncate=True)
        self.report(number=3, stale=True)
        self.assertFalse((await self.quality.handle("quality/status", {}))["eligible"])
        self.report(number=4)
        self.report(number=5, suite="browser", status="failed")
        self.assertFalse((await self.quality.handle("quality/status", {}))["eligible"])
        self.report(number=6)
        self.report(number=7, stale=True)
        self.assertFalse((await self.quality.handle("quality/status", {}))["eligible"])

    async def test_reverted_drift_between_stages_does_not_recapture_pass(self):
        original = snapshot(self.root)
        changed = dict(original, web="b" * 64)
        samples = iter((original, original, changed, original))

        def passing(stage, _):
            stage.update(status="passed", exit=0, elapsed=.1)

        # Start at A, see B on a later stage, then return to A before completion.
        with (patch.object(center, "snapshot", side_effect=lambda: next(samples, original)),
              patch.object(center, "execute", side_effect=passing),
              patch.object(center, "revision", return_value="fixture"),
              patch("qa.__main__.print")):
            self.quality.output.mkdir()
            self.assertEqual(center.run("full", self.quality.output), 0)
        record = json.loads(next(self.quality.output.glob("*/report.json")).read_text("utf8"))
        self.assertTrue(record["stale"])
        self.assertFalse((await self.quality.handle("quality/status", {}))["eligible"])

    async def test_watch_requires_consent_debounces_and_ignores_outputs(self):
        with self.assertRaises(ValueError):
            await self.quality.handle("quality/watch", {"enabled": True})
        await self.quality.handle("quality/watch", {"enabled": True, "confirmed": True})
        with patch.object(self.quality, "_launch") as launch:
            for name in ("dist/web/app.js", ".state/library.json", "test-output/report.json",
                         "android/build/generated.java", "web/__pycache__/ignore.py"):
                file = self.root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("ignored", encoding="utf8")
            self.quality._observe(5)
            self.quality._observe(50)
            launch.assert_not_called()
            file = self.root / "web/quality.js"
            file.write_text("new", encoding="utf8")
            self.quality._observe(55)
            file.write_text("updated", encoding="utf8")
            self.quality._observe(69)
            self.quality._observe(83)
            launch.assert_not_called()
            with exclusive(self.quality.output):
                self.quality._observe(99)
                launch.assert_not_called()
            self.quality._observe(102)
            self.quality._observe(200)
            launch.assert_called_once_with("browser")
        state = await self.quality.handle("quality/watch", {"enabled": False})
        self.assertFalse(state["watch"])
        self.assertIsNone(self.quality.task)

    async def test_fixed_cli_and_no_recursion(self):
        with patch("quality.subprocess.Popen") as start:
            start.return_value.poll.return_value = None
            with self.assertRaises(ValueError):
                await self.quality.handle("quality/run", {"suite": "quick extra"})
            await self.quality.handle("quality/run", {"suite": "quick", "command": "ignored"})
            self.assertEqual(start.call_args.args[0], [sys.executable, "-B", "-m", "qa", "--suite", "quick"])
            self.assertEqual(start.call_args.kwargs["env"]["QITAI_TEST_RUN"], "1")
            with self.assertRaises(ValueError):
                await self.quality.handle("quality/run", {"suite": "quick"})
            with patch.dict(os.environ, {"QITAI_TEST_RUN": "1"}):
                nested = Quality(self.hub, self.root)
            for action in ("watch", "run"):
                with self.assertRaises(ValueError):
                    await nested.handle("quality/" + action, {"suite": "full", "enabled": True, "confirmed": True})
            self.assertEqual(start.call_count, 1)

    async def test_pythonw_uses_same_environment_without_a_console(self):
        with (patch("desktop.sys.executable", str(self.root / "pythonw.exe")),
              patch("quality.subprocess.Popen") as start):
            self.quality._launch("quick")
            args, kwargs = start.call_args
            self.assertEqual(args[0][0], str(self.root / "python.exe"))
            self.assertEqual(kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.assertEqual(kwargs["cwd"], self.root)

    async def test_open_is_contained_and_history_is_sanitized(self):
        past = self.report("running")
        bad = self.quality.output / "20261226-110000-000123"
        bad.mkdir()
        (bad / "report.json").write_text("{", encoding="utf8")
        history = (await self.quality.handle("quality/status", {}))["history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "interrupted")
        self.assertNotIn("command", json.dumps(history))
        with patch("quality.webbrowser.open", return_value=True) as opener:
            for key in ("..", "file:///tmp", "/tmp/foo.html", 42, bad.name):
                with self.assertRaises(ValueError):
                    await self.quality.handle("quality/open", {"id": key})
            await self.quality.handle("quality/open", {"id": past["id"], "url": "invalid"})
            opener.assert_called_once_with((self.quality.output / past["id"] / "index.html").as_uri())

    async def test_recommended_scope(self):
        self.assertEqual(recommend(["desktop"]), "browser")
        self.assertEqual(recommend(["native"]), "android")
        self.assertEqual(recommend(["qa"]), "quick")
        for groups in ([], ["server"], ["web"], ["desktop", "native"]):
            self.assertEqual(recommend(groups), "full")
