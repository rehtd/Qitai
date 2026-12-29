"""Offline contract tests. All children are disposable Python fixtures."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import tunnels


class OriginTests(unittest.TestCase):
    def test_https_origin(self):
        for raw, expected in [
            ("HTTPS://Share.Example.com:443/", "https://share.example.com"),
            ("https://demo.tail.ts.net:8443", "https://demo.tail.ts.net:8443"),
            ("https://demo.tail.ts.net:10000/", "https://demo.tail.ts.net:10000"),
            ("https://share-123.example.org", "https://share-123.example.org"),
        ]:
            self.assertEqual(tunnels.validate_origin(raw), expected)

    def test_reject_ambiguous_or_nonpublic_origin(self):
        for value in [
            None, [], "", "http://example.org", "//example.org", " https://example.org",
            "https://example.org\n", "https://example.org:", "https://example.org:8787",
            "https://example.org:0443", "https://example.org:65536", "https://example.org/manager",
            "https://example.org//", "https://example.org?", "https://example.org#token",
            "https://user:secret@example.org", "https://x.foo\\@example.org",
            "https://foo%2eexample.org", "https://one", "https://a.lan", "https://local.host.local",
            "https://admin.localhost", "https://dev.internal", "https://device.home.arpa",
            "https://example.org.", "https://-x.example.org", "https://x-.example.org",
            "https://a..example.org", "https://example.123", "https://127.0.0.1", "https://[::1]",
            "https://0x7f.0x1", "https://8.8.8.8", "https://100.64.1.1", "https://trycloudflare.com",
            "https://real.trycloudflare.com", "https://" + "a" * 64 + ".example.org",
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                tunnels.validate_origin(value)

    def test_only_dedicated_guest_port(self):
        for port in (True, "21000", 21999.5, 8787, 18701, 20999, 32000, -1, 65536, "12345 --url"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                tunnels.QuickTunnel(port)
        for port in (21000, 31999):
            self.assertFalse(tunnels.QuickTunnel(port).running)

    def test_binary_discovery_ignores_current_and_relative_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
            with patch.object(os, "get_exec_path", return_value=["", ".", "tools", str(Path.cwd()), folder]):
                self.assertFalse(tunnels.cloudflared_available())
                exe.write_text("test only")
                exe.chmod(0o700)
                self.assertEqual(tunnels._executable(), str(exe))
                with patch.object(Path, "cwd", return_value=Path(folder)):
                    self.assertFalse(tunnels.cloudflared_available())


ADDR = "https://blue-apples-123.trycloudflare.com"
BANNER = f"2026-01-01T00:00:00Z INF |  {ADDR}    |"
REGISTERED = "2026-01-01T00:00:01Z INF Registered tunnel connection connIndex=0"
READY = f"print({BANNER!r}, file=sys.stderr)\nprint({REGISTERED!r})\n"


class TunnelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tunnel = tunnels.QuickTunnel(23180)
        self.script = READY + "time.sleep(30)"
        self.started = asyncio.Event()
        self.allow_handle = asyncio.Event()
        self.allow_handle.set()
        self.calls = []
        real_exec = asyncio.create_subprocess_exec

        async def fake(executable, *args, **kwargs):
            self.assertEqual(executable, "fake-provider")
            self.assertEqual(Path(args[args.index("--config") + 1]).read_text("ascii").strip(), "{}")
            self.calls.append((args, kwargs))
            self.proc = await real_exec(sys.executable, "-I", "-u", "-c", "import time,sys\n" + self.script, **kwargs)
            self.started.set()
            await self.allow_handle.wait()
            return self.proc

        for stub in (patch.object(tunnels, "_executable", return_value="fake-provider"),
                     patch.object(asyncio, "create_subprocess_exec", side_effect=fake)):
            stub.start()
            self.addCleanup(stub.stop)
        self.addAsyncCleanup(self.tunnel.close)
        self.addCleanup(self.allow_handle.set)

    async def test_fixed_origin_registration_and_cleanup(self):
        self.script = "print('x'*100000)\n" + READY + "print('drain\\n'*50000)\ntime.sleep(30)"
        with patch.dict(os.environ, {"TUNNEL_TOKEN": "secret", "TUNNEL_URL": "other", "HTTPS_PROXY": "other"}):
            self.assertEqual(await self.tunnel.start(), ADDR)
        self.assertTrue(self.tunnel.running)
        with self.assertRaises(ValueError):
            await self.tunnel.start()
        self.assertEqual(len(self.calls), 1)
        args, options = self.calls[0]
        self.assertEqual(args[0], "tunnel")
        self.assertEqual(args[args.index("--url") + 1], "http://127.0.0.1:23180")
        self.assertEqual(args[args.index("--http-host-header") + 1], "127.0.0.1:23180")
        self.assertEqual(args[args.index("--metrics") + 1], "127.0.0.1:0")
        self.assertIn("--no-autoupdate", args)
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(options["stderr"], subprocess.STDOUT)
        self.assertFalse(options.get("shell"))
        self.assertFalse({"TUNNEL_URL", "TUNNEL_TOKEN", "HTTPS_PROXY"} & options["env"].keys())
        folder = Path(options["cwd"])
        self.assertEqual(folder, Path(options["env"]["HOME"]))
        self.assertTrue(folder.exists())
        await asyncio.gather(self.tunnel.close(), self.tunnel.close())
        self.assertFalse(self.tunnel.running)
        self.assertFalse(folder.exists())
        self.assertIsNotNone(self.proc.returncode)
        with self.assertRaises(ValueError):
            await self.tunnel.start()

    async def test_fake_urls_and_early_exit(self):
        self.script = f"print({REGISTERED!r})\n"
        for url in (
            "https://other.example.org", "http://test.trycloudflare.com",
            ADDR + ".bad.example", "https://x.y.trycloudflare.com", ADDR + "/private",
            ADDR + "?key=secret", "https://-bad.trycloudflare.com", "https://test.trycloudflare.com:1234",
            "https://example.org/path/" + ADDR, "https://example.org?url=" + ADDR,
        ):
            self.script += f"print({url!r})\n"
        self.script += "sys.exit(17)"
        with self.assertRaises(ValueError) as raised:
            await self.tunnel.start()
        self.assertNotIn("secret", str(raised.exception))
        self.assertFalse(self.tunnel.running)
        self.assertIsNotNone(self.proc.returncode)

    async def test_no_registration_times_out(self):
        self.script = f"print({BANNER!r})\ntime.sleep(30)"
        with patch.object(tunnels, "_START_TIMEOUT", 0.4):
            with self.assertRaisesRegex(ValueError, "超时"):
                await self.tunnel.start()
        self.assertIsNotNone(self.proc.returncode)
        self.assertFalse(self.tunnel.running)

    async def test_cancel_during_spawn_still_reaps(self):
        self.allow_handle.clear()
        task = asyncio.create_task(self.tunnel.start())
        await asyncio.wait_for(self.started.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        self.allow_handle.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNotNone(self.proc.returncode)
        self.assertFalse(self.tunnel.running)

    async def test_close_interrupts_pending_registration(self):
        self.script = "time.sleep(30)"
        task = asyncio.create_task(self.tunnel.start())
        await asyncio.wait_for(self.started.wait(), 5)
        await self.tunnel.close()
        with self.assertRaises(ValueError):
            await task
        self.assertIsNotNone(self.proc.returncode)
        self.assertFalse(self.tunnel.running)

    async def test_provider_exit_clears_live_state(self):
        self.script = READY + "time.sleep(.3)"
        await self.tunnel.start()
        await asyncio.wait_for(self.tunnel._task, 5)
        self.assertFalse(self.tunnel.running)
        self.assertEqual(self.proc.returncode, 0)

    async def test_no_binary_and_launch_error(self):
        with patch.object(tunnels, "_executable", return_value=None):
            with self.assertRaisesRegex(ValueError, "cloudflared"):
                await self.tunnel.start()
        with patch.object(tunnels, "_launch", side_effect=PermissionError("private diagnostic")):
            with self.assertRaises(ValueError) as raised:
                await self.tunnel.start()
        self.assertFalse(self.calls)
        self.assertNotIn("private", str(raised.exception))
        self.assertFalse(self.tunnel.running)

    async def test_kill_on_termination_timeout(self):
        class Stubborn:
            returncode = None
            def terminate(self):
                self.terminated = True

            async def wait(self):
                if self.returncode is None:
                    await asyncio.Event().wait()

            def kill(self):
                self.returncode = -1

        process = Stubborn()
        with patch.object(tunnels, "_STOP_TIMEOUT", .02):
            await tunnels._stop(process)
        self.assertTrue(process.terminated)
        self.assertEqual(process.returncode, -1)


if __name__ == "__main__":
    unittest.main()
