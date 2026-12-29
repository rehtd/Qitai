"""Station-only release test. No manager, local projects, service keys or cloud access."""
import asyncio
import contextlib
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import tempfile
import unittest

import aiohttp

from sharing.client import Transport
from sharing.protocol import public_key, publisher_key

ROOT = Path(__file__).resolve().parents[1]


class StationDistribution(unittest.IsolatedAsyncioTestCase):
    async def run_cli(self, *args):
        env = dict(os.environ, PYTHONUTF8="1", QITAI_STATION_DATA=str(self.path/"数据"))
        env.pop("PYTHONPATH", None)
        return await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-u", "share_station.py", *args, env=env, cwd=self.release,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

    async def call(self, *args):
        p = await self.run_cli(*args)
        out, err = await asyncio.wait_for(p.communicate(), timeout=20)
        self.assertEqual(p.returncode, 0, err.decode("utf8", "replace"))
        return out.decode("utf8")

    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve()
        self.release = self.path/"standalone"
        recipe = (ROOT/"packaging/station/Dockerfile").read_text("utf8")
        self.assertIn("USER 10001:10001", recipe)
        context = (ROOT/".dockerignore").read_text("utf8").splitlines()
        self.assertIn("**", context)
        names = [name for row in recipe.splitlines() if row.startswith("COPY ") for name in row.split()[1:-1]]
        self.assertEqual(len(names), 10)
        for name in names:
            self.assertIn("!" + name, context)
            self.assertTrue(re.fullmatch(r"share_station\.py|sharing/[a-z_]+\.py|sharing/assets/[a-z.]+", name))
            path = self.release/name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/name, path)

    async def test_standalone_cli_and_private_storage(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        p = await self.run_cli("serve", "--port", str(port))
        try:
            ready = (await asyncio.wait_for(p.stdout.readline(), 20)).decode("utf8")
            base = f"http://127.0.0.1:{port}"
            self.assertIn(base, ready)
            invite = await self.call("invite", "--name", "示例", "--seconds", "180")
            key = public_key(publisher_key(self.path/"publisher"))
            async with Transport(base) as c:
                info = await c._call("/v1/status")
                self.assertEqual(info, {"app": "qitai-station", "protocol": 1, "web": True})
                owner = await c.publisher("bind", {"code": invite.split()[-1], "key": key})
            async with aiohttp.ClientSession() as c:
                for route in ("/", "/gate.js", "/gate.css", "/api/state", "/.station/station.sqlite3"):
                    async with c.get(base+route) as reply:
                        self.assertEqual(reply.status, 200 if route in ("/", "/gate.js", "/gate.css") else 404)
                        await reply.read()
            self.assertIn(owner["owner"], await self.call("owners"))
            self.assertEqual(await self.call("reports"), "")
            await self.call("disable", owner["owner"])
            self.assertIn("禁用", await self.call("owners"))
            with self.assertRaises(ValueError):
                async with Transport(base, owner["token"]) as c:
                    await c.publisher("list", {})
            self.assertFalse((self.release/".station").exists())
            self.assertTrue((self.path/"数据"/"station.sqlite3").is_file())
        finally:
            with contextlib.suppress(ProcessLookupError):
                p.terminate()
            try:
                await asyncio.wait_for(p.communicate(), 12)
            except asyncio.TimeoutError:
                p.kill()
                await p.communicate()

    async def test_never_uses_manager_root_or_public_plaintext(self):
        for args in (("--data", str(self.path/".state"), "owners"),
                     ("serve", "--bind", "0.0.0.0", "--port", "0")):
            p = await self.run_cli(*args)
            try:
                await asyncio.wait_for(p.communicate(), 15)
                self.assertNotEqual(p.returncode, 0)
            finally:
                if p.returncode is None:
                    p.kill()
                    await p.communicate()
        self.assertFalse((self.path/".state").exists())
