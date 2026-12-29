"""Offline infrastructure checks; no downloads, browsers, model weights or Docker."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from qa import compat, compat_docker, suite


class ContainerTests(unittest.IsolatedAsyncioTestCase):
    def test_remote_engines_are_excluded(self):
        with patch("shutil.which", return_value="docker"), patch.dict(
                "os.environ", {"DOCKER_HOST": "tcp://example.invalid:2375"}), patch.object(
                compat_docker, "command") as cmd:
            with self.assertRaisesRegex(RuntimeError, "远程"):
                compat_docker.local_cli("empty")
            cmd.assert_not_called()

    async def test_prepared_guest_never_contacts_host_docker(self):
        with tempfile.TemporaryDirectory() as work:
            case = Mock(cache=Path(work))
            (case.cache / "vm").mkdir()
            (case.cache / "image.txt").write_text(compat_docker.IMAGE, "ascii")
            with patch("qa.compat_guest.run", new_callable=AsyncMock) as guest, \
                    patch.object(compat_docker, "local_cli") as local:
                await compat_docker.run(case)
            guest.assert_awaited_once_with(case)
            local.assert_not_called()

    async def test_container_failure_only_removes_its_own_id(self):
        with tempfile.TemporaryDirectory() as work:
            case = Mock(cache=Path(work), tmp=Path(work))
            case.port.return_value = 12345
            (case.cache / "image.txt").write_text(compat_docker.IMAGE, "ascii")
            cid = "a" * 64
            with patch.object(compat_docker, "local_cli", return_value=["docker"]), \
                    patch.object(compat_docker, "command", side_effect=[cid, "", "127.0.0.1:12345", ""]) as cli, \
                    patch.object(compat_docker.compat_memos, "exercise", new_callable=AsyncMock,
                                 side_effect=RuntimeError("test failure")):
                with self.assertRaisesRegex(RuntimeError, "test failure"):
                    await compat_docker.run(case)
            create = cli.call_args_list[0].args[0]
            self.assertIn("--pull=never", create)
            self.assertIn("127.0.0.1:12345:5230", create)
            self.assertEqual(create[-1], compat_docker.IMAGE)
            self.assertEqual(cli.call_args.args[0], ["docker", "container", "rm", "--force", "--volumes", cid])


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root / "cache"
        cache = patch.object(compat, "CACHE", self.cache)
        cache.start()
        self.addCleanup(cache.stop)
        self.mod = compat.recipe("wbo")

    def test_opt_in_plans_only(self):
        ids = {stage["id"] for stage in suite.plan("compat")}
        self.assertEqual(ids, {"compat-" + key for key in ("vue", "react", "ai", "wbo", "memos", "tools", "docker")})
        self.assertEqual(ids - {"compat-docker"}, {s["id"] for s in suite.plan("compat-local")})
        for group in ("quick", "browser", "full", "android"):
            self.assertFalse(ids.intersection(s["id"] for s in suite.plan(group)))
        with self.assertRaises(ValueError):
            compat.recipe("../local")
        with self.assertRaises(ValueError):
            suite.plan("compat --prepare")

    def test_single_page_recipe_rejects_unexpected_bytes_without_network_retry(self):
        mod = compat.recipe("tools")
        self.assertEqual(set(mod.SHA256), {"LICENSE", "json-string-extractor.html"})
        with patch.object(mod, "urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = b"wrong version"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                compat.prepare("tools", mod)
            request.assert_called_once()
            url = request.call_args.args[0]
            self.assertIn(url, {f"https://raw.githubusercontent.com/simonw/tools/{mod.REVISION}/{name}"
                                for name in mod.SHA256})
        self.assertFalse(compat.folder("tools", mod).exists())

    def test_cache_requires_explicit_preparation_and_rejects_drift(self):
        def write(path):
            (path / "index.html").write_bytes(b"demo")

        with patch.object(self.mod, "prepare", side_effect=write) as call:
            with self.assertRaisesRegex(ValueError, "--prepare"):
                compat.verified("wbo", self.mod)
            call.assert_not_called()
            compat.prepare("wbo", self.mod)
            compat.prepare("wbo", self.mod)
            call.assert_called_once()
            target = compat.verified("wbo", self.mod)
            (target / "index.html").write_bytes(b"edit")
            with self.assertRaisesRegex(ValueError, "变化"):
                compat.verified("wbo", self.mod)
            self.assertEqual((target / "index.html").read_bytes(), b"edit")

    def test_failed_preparation_cannot_be_used_or_overwrite_prior_cache(self):
        target = compat.folder("wbo", self.mod)
        self.cache.mkdir()
        neighbor = self.cache / "other"
        neighbor.write_bytes(b"keep")
        with patch.object(self.mod, "prepare", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError):
                compat.prepare("wbo", self.mod)
        self.assertFalse(target.exists())
        target.mkdir()
        with self.assertRaisesRegex(ValueError, "--prepare"):
            compat.prepare("wbo", self.mod)
        self.assertTrue(target.is_dir())
        self.assertEqual(neighbor.read_bytes(), b"keep")

    def test_incomplete_or_foreign_evidence_fails(self):
        proof = self.root / "result.json"
        row = dict(**compat.receipt(self.mod), steps=["检查"] * 7, finished=True, images=["sample.png"])
        (self.root / "sample.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(72))
        for changes in ({"revision": "a" * 40}, {"finished": False}, {"steps": []},
                        {"images": ["../outside.png"]}, {"images": []}, {}):
            proof.write_text(json.dumps({**row, **changes}), "utf-8")
            with self.assertRaises(ValueError):
                suite.check_compat(self.root, "compat-wbo")

    def test_success_exit_without_evidence_is_not_a_pass(self):
        stage = next(s for s in suite.plan("compat") if s["id"] == "compat-wbo")
        process = Mock()
        process.wait.return_value = 0
        with patch("qa.suite.subprocess.Popen", return_value=process):
            suite.execute(stage, self.root)
        self.assertEqual(stage["status"], "failed")
        self.assertIn("result.json", stage["log"])
