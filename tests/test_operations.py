"""Synthetic, loopback-only checks for environment diagnosis and service ownership."""
import asyncio
import json
import shutil
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import unused_port

from operations import _install, _plan, suggest_services
from server import Hub
from services import command, service_config


class ServiceHealth(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / "项目 文件夹"
        self.root.mkdir()
        self.hub = Hub(data=self.root / ".state", port=unused_port())
        self.addAsyncCleanup(self.hub.close)
        self.ops = self.hub.ops
        self.script = self.root / "app.py"
        self.script.write_text(
            "import os\nfrom http.server import HTTPServer, SimpleHTTPRequestHandler\n"
            "HTTPServer(('127.0.0.1', int(os.environ['PORT'])), SimpleHTTPRequestHandler).serve_forever()\n",
            "utf8")
        self.url = f"http://127.0.0.1:{unused_port()}"
        self.item = self.hub.lib.build(dict(kind="service", url=self.url, script=str(self.script),
                                             runtime="python", trusted=True), True)
        self.hub.lib.replace(self.item)
        self.key = self.item["id"]

    async def op(self, action, **data):
        return await self.ops.handle("ops/" + action, dict(id=self.key, **data))

    def test_packaged_python_is_never_the_service_runtime(self):
        from services import project_python
        import os
        with patch("desktop.BUNDLED", True), patch.dict(os.environ, {"PATH": ""}):
            with self.assertRaisesRegex(ValueError, "独立的 Python"):
                project_python(self.script)
            self.assertIn("独立的 Python", _plan(self.item["config"])[-1])
            path = self.root / "可移植环境"
            path.mkdir()
            (path / "python.exe").touch()
            os.environ["PATH"] = str(path)
            self.assertEqual(project_python(self.script), str(path / "python.exe"))
            (self.root / "requirements.txt").write_text("demo-tool==1", encoding="utf8")
            plan = _plan(self.item["config"])
            self.assertEqual(plan, ([], ["demo-tool==1"], str(self.root / ".venv"), ""))
            from operations import PYTHON
            exe = self.root / ".venv" / PYTHON
            exe.parent.mkdir(parents=True)
            exe.touch()
            self.assertEqual(project_python(self.script), str(exe))

    def test_read_only_suggestions(self):
        for code, mode in (("app = Flask(__name__)", "flask"), ("api = FastAPI()", "fastapi"),
                           ("import streamlit as st", "streamlit"), ("HTTPServer(1)", "python")):
            self.script.write_text("raise RuntimeError('never execute')\n" + code, "utf8")
            with patch("subprocess.Popen", side_effect=AssertionError):
                row, = suggest_services(self.root)
            self.assertEqual(row["runtime"], mode)
            self.assertFalse(row["shared"])
            self.assertNotIn("trusted", row)
            with self.assertRaises(ValueError):
                self.hub.lib.build(row, True)
            argv = command(service_config(row["url"], row["script"], mode))
            if mode == "fastapi":
                self.assertIn("app:api", argv)
            if mode == "flask":
                self.assertIn("--no-reload", argv)
        self.assertEqual(suggest_services(self.root / ".state"), [])
        self.assertEqual(suggest_services(self.script)[0]["runtime"], "python")

    def test_node_and_vite(self):
        pkg = self.root / "package.json"
        pkg.write_text('{"devDependencies":{"vite":"^5.1.2"},"scripts":{"dev":"unsafe"}}', "utf8")
        row, = suggest_services(pkg)
        self.assertEqual(row["runtime"], "vite")
        config = service_config(row["url"], row["script"], row["runtime"])
        with self.assertRaises(ValueError):
            command(config)
        tool = self.root / "node_modules/vite/bin/vite.js"
        tool.parent.mkdir(parents=True)
        tool.write_text("// dummy", "utf8")
        with patch("services.shutil.which", return_value="node"):
            argv = command(config)
        self.assertEqual(argv[:2], ["node", str(tool)])
        self.assertIn("--strictPort", argv)
        script = self.root / "server.mjs"
        script.write_text("server.listen(7011)", "utf8")
        self.assertEqual(suggest_services(script)[0]["url"], "http://127.0.0.1:7011")
        with self.assertRaises(ValueError):
            service_config(self.url, str(script), "vite")

    def nested_node(self):
        path = self.root / "backend" / "src" / "entry.mjs"
        path.parent.mkdir(parents=True)
        path.write_text("import './boot.mjs';", "utf8")
        pkg = self.root / "package.json"
        pkg.write_text(json.dumps({
            "scripts": {"start": "node ./backend/src/entry.mjs"},
            "dependencies": {"required-demo": "^1.0.0"},
            "devDependencies": {"build-only": "^1.0.0"},
        }), "utf8")
        return pkg, path

    def test_node_package_entry_trust_and_runtime_dependencies(self):
        from services import service_directory
        pkg, entry = self.nested_node()
        with patch("subprocess.Popen", side_effect=AssertionError):
            row, = suggest_services(pkg)
            self.assertEqual(row, suggest_services(self.root)[0])
        self.assertEqual(row["nodeRoot"], str(self.root))
        self.assertEqual(row["script"], str(entry))
        with self.assertRaisesRegex(ValueError, "信任"):
            self.hub.lib.build(row, True)
        config = self.hub.lib.build(dict(row, trusted=True), True)["config"]
        self.assertEqual(service_directory(config), self.root)
        with patch("operations._npm", return_value=["node", "npm-cli.js"]):
            missing, packages, destination, issue = _plan(config)
        self.assertEqual((missing, packages), (["required-demo"], ["required-demo@^1.0.0"]))
        self.assertEqual(destination, str(self.root / "node_modules"))
        self.assertFalse(issue)
        existing = service_config(self.url, str(entry), "node")
        self.assertEqual(service_directory(existing), entry.parent)
        pkg.write_text('{"scripts":{"start":"node other.mjs"}}', "utf8")
        self.assertIn("入口已变化", _plan(config)[3])
        with self.assertRaisesRegex(ValueError, "入口已变化"):
            service_directory(config)

    def test_node_package_only_accepts_a_local_direct_entry(self):
        pkg, entry = self.nested_node()
        for start in ("npm start", "node ../entry.mjs", "node ./backend/src/entry.mjs --extra",
                      "node ./backend/src/entry.mjs && other", "node ./.hidden/entry.mjs", "node /entry.mjs",
                      "node ./node_modules/lib/server.js", ["node"], "node " + str(entry)):
            pkg.write_text(json.dumps({"scripts": {"start": start}}), "utf8")
            with self.subTest(start=start):
                self.assertEqual(suggest_services(pkg), [])
        pkg.write_text('{"scripts":{"start":"node ./backend/src/entry.mjs"}}', "utf8")
        with self.assertRaisesRegex(ValueError, "入口已变化"):
            service_config(self.url, str(self.script), "python", str(self.root))
        with self.assertRaisesRegex(ValueError, "入口已变化"):
            service_config(self.url, str(entry), "node", str(self.root / "backend"))

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    async def test_managed_node_project_directory_and_host(self):
        import aiohttp
        pkg, entry = self.nested_node()
        entry.write_text("import http from 'node:http';\n"
                         "http.createServer((req, res) => res.end(JSON.stringify({cwd:process.cwd(),"
                         "host:process.env.HOST}))).listen(+process.env.PORT, process.env.HOST);", "utf8")
        row, = suggest_services(pkg)
        item = self.hub.lib.build(dict(row, trusted=True, url=f"http://127.0.0.1:{unused_port()}"), True)
        await self.hub.processes.start(item)
        try:
            async with aiohttp.ClientSession() as session, session.get(item["config"]["url"]) as response:
                data = await response.json(content_type=None)
                self.assertEqual(Path(data["cwd"]), self.root)
                self.assertEqual(data["host"], "127.0.0.1")
        finally:
            await self.hub.processes.stop(item["id"])

    async def test_diagnosis_and_explicit_installation(self):
        requirements = self.root / "requirements.txt"
        requirements.write_text("qitai-fixture-not-installed==1.2.3\n", "utf8")
        (self.hub.lib.path.parent / f"{self.key}.log").write_text("secret\nModuleNotFoundError: No module named 'foo'")
        result = await self.op("status")
        self.assertEqual(result["level"], "warn")
        self.assertIn("foo", result["hint"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(result["missing"], ["qitai-fixture-not-installed==1.2.3"])
        with self.assertRaises(ValueError):
            await self.op("install", confirmed=True)
        plan = await self.op("preview")
        self.assertFalse((self.root / ".venv").exists())
        with self.assertRaises(ValueError):
            await self.op("install", token=plan["token"])
        plan = await self.op("preview")
        requirements.write_text("qitai-fixture-not-installed==1.2.4\n", "utf8")
        with self.assertRaises(ValueError):
            await self.op("install", token=plan["token"], confirmed=True)
        plan = await self.op("preview")
        with patch("operations._install", new_callable=AsyncMock) as install:
            await self.op("install", token=plan["token"], confirmed=True)
            await self.ops.jobs[self.key]
            install.assert_awaited_once()
            with self.assertRaises(ValueError):
                await self.op("install", token=plan["token"], confirmed=True)
        self.assertFalse((self.root / ".venv").exists())
        requirements.write_text("--index-url https://example.invalid/\nqitai-unknown\n", "utf8")
        with self.assertRaises(ValueError):
            await self.op("preview")

    async def test_failed_new_environment_is_not_activated(self):
        env = self.root / ".venv"
        plan = (["demo"], ["demo"], str(env), "")
        with patch("operations._process", side_effect=ValueError("fixture")):
            with self.assertRaisesRegex(ValueError, "fixture"):
                await _install(self.item["config"], plan)
            self.assertFalse(env.exists())
            self.assertEqual(len(list(self.root.glob(".venv-incomplete-*"))), 1)
            env.mkdir()
            (env / "pyvenv.cfg").write_text("original")
            with self.assertRaisesRegex(ValueError, "fixture"):
                await _install(self.item["config"], plan)
            self.assertEqual((env / "pyvenv.cfg").read_text(), "original")

    async def test_install_command_scope(self):
        pkg = self.root / "package.json"
        pkg.write_text('{"dependencies":{"demo":"^1.2.3"}}')
        config = service_config(self.url, str(pkg), "vite")
        with patch("operations._npm", return_value=["node", "npm-cli.js"]):
            self.assertFalse(_plan(config)[1])
            pkg.write_text('{"devDependencies":{"vite":"^5.2.1"}}')
            plan = _plan(config)
            self.assertEqual(plan[1], ["vite@^5.2.1"])
            with patch("operations._process", new_callable=AsyncMock) as install:
                await _install(config, plan)
            argv, folder = install.await_args.args
            self.assertIn("--ignore-scripts", argv)
            self.assertIn("--no-save", argv)
            self.assertEqual(folder, self.root)
            pkg.write_text('{"dependencies":{"vite":"file:./unsafe"}}')
            self.assertFalse(_plan(config)[1])

    async def test_policy_idle_and_busy_connections(self):
        self.assertEqual(self.ops.policy(self.item), {"idle": 0, "restart": False})
        for invalid in (1, "5", True):
            with self.assertRaises(ValueError):
                await self.op("configure", idle=invalid, restart=True)
        await self.op("configure", idle=5, restart=True)
        changed = dict(self.item, config=dict(self.item["config"], url="http://127.0.0.1:3001"))
        self.assertFalse(self.ops.policy(changed)["restart"])
        await self.op("start")
        manager = self.hub.processes
        self.assertTrue(manager.owned(self.key))
        manager.access[self.key] = time.monotonic() - 400
        with patch("operations.listener_state", return_value=(True, True)):
            await self.ops.tick()
        self.assertTrue(manager.owned(self.key))
        manager.access[self.key] = time.monotonic() - 400
        await self.ops.tick()
        self.assertFalse(manager.owned(self.key))
        await self.ops.tick()
        self.assertFalse(manager.owned(self.key))

    async def test_restart_budget_and_stale_route(self):
        manager = self.hub.processes
        await self.op("configure", idle=0, restart=True)
        await self.op("start")
        for attempt in range(3):
            child = manager.children[self.key]
            child.kill()
            await asyncio.to_thread(child.wait, timeout=5)
            with self.assertRaises(web.HTTPBadGateway):
                manager.upstream(self.item)
            await self.ops.tick()
            self.assertEqual(manager.owned(self.key), attempt < 2)
        self.assertIn("两次", self.ops.messages[self.key])

    async def test_early_exit_without_web_service_is_actionable(self):
        self.script.write_text("print('finished')", "utf8")
        with self.assertRaisesRegex(ValueError, "命令行"):
            await self.op("start")
        report = await self.op("status")
        self.assertEqual(report["level"], "warn")
        self.assertIn("未提供持续运行", report["message"])
        self.assertIn("重新检查", report["nextStep"])
        self.assertFalse(report["owned"] or report["listening"])
        await self.hub.processes.stop(self.key)
        self.assertNotIn(self.key, self.hub.processes.failures)

    async def test_log_diagnostics_never_echo_paths_or_arguments(self):
        log = self.hub.lib.path.parent / f"{self.key}.log"
        cases = [
            ("Cannot find module '/private-home/secret/key'", "文件未找到"),
            ("ERR_REQUIRE_ESM: require of secret", "模块格式"),
            ("Error loading ASGI app. Could not import module secret", "应用"),
            ("Unhandled ENOSPC /volume/secret", "磁盘"),
            ("traceback\nEACCES: secret", "权限"),
        ]
        for line, hint in cases:
            log.write_text(line, "utf8")
            with self.subTest(hint=hint):
                report = await self.op("status")
                self.assertIn(hint, report["hint"])
                self.assertNotIn("secret", report["hint"])
                self.assertEqual(report["level"], "warn")

    async def test_desktop_boundary_and_external_service(self):
        with self.assertRaises(web.HTTPForbidden):
            with patch.object(self.hub, "device", return_value={"id": "demo"}):
                await self.hub.api(type("R", (), {"headers": {}})(), "127.0.0.2", "ops/start", {"id": self.key})
        self.item["config"] = service_config(self.url)
        self.assertFalse((await self.op("status"))["managed"])
        with self.assertRaises(ValueError):
            await self.op("configure", idle=5, restart=True)
        with self.assertRaises(ValueError):
            await self.op("start")
        row, = await self.ops.summary()
        self.assertEqual(row["level"], "warn")
        self.assertFalse(self.hub.processes.children)
