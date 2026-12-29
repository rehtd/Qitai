"""Read-only, account-scoped discovery in a disposable desktop manager."""
import asyncio
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import unused_port

import local_ports
import server


def listener(pid, port, host="127.0.0.1", status="LISTEN"):
    return SimpleNamespace(pid=pid, status=status, laddr=SimpleNamespace(ip=host, port=port))


class FixturePsutil:
    CONN_LISTEN = "LISTEN"
    Error = RuntimeError

    def __init__(self, rows):
        self.rows = rows

    def net_connections(self, *, kind):
        assert kind == "tcp"
        return self.rows

    @staticmethod
    def Process(pid=None):
        if pid == 105:
            raise PermissionError
        names = {101: "python3.12", 102: "NODE.EXE", 103: "internal-app-secret.exe",
                 104: "java.exe", 106: "com.docker.backend.exe"}
        if pid is not None and pid not in names:
            raise AssertionError("Unrelated process metadata must stay untouched")
        return SimpleNamespace(username=lambda: "other" if pid == 104 else "person",
                               name=lambda: names[pid])


class LocalListeners(unittest.TestCase):
    def test_user_runtime_port_and_interface_must_all_match(self):
        data = [
            listener(101, 8000, "::"), listener(101, 8000), listener(101, 8000, "0.0.0.0"),
            listener(102, 5173, "::1"), listener(106, 8080, "0.0.0.0"),
            listener(103, 5000), listener(104, 3000), listener(105, 3001),
            listener(None, 3002), listener(12345678, 3003), listener(0, 3004),
            listener(101, 3005), listener(102, 3005, "::1"),
            listener(999, 3006, "192.168.1.2"), listener(999, 3007, status="ESTABLISHED"),
            *(listener(999, p) for p in (22, 443, 2375, 3306, 5432, 6379, 8787, 9229, 27017)),
        ]
        with patch("local_ports.os.getpid", return_value=12345678), \
                patch.object(local_ports, "psutil", FixturePsutil(data)), \
                patch("socket.socket", side_effect=AssertionError("must not probe")), \
                patch("subprocess.Popen", side_effect=AssertionError("must not run commands")):
            self.assertEqual(local_ports.development_ports(), [
                dict(label="Node.js", port=5173, url="http://[::1]:5173"),
                dict(label="Python", port=8000, url="http://127.0.0.1:8000"),
                dict(label="Docker Desktop", port=8080, url="http://127.0.0.1:8080"),
            ])

    def test_optional_module_and_restricted_operating_system(self):
        with patch.object(local_ports, "psutil", None):
            self.assertIsNone(local_ports.development_ports())
        denied = FixturePsutil([])
        with patch.object(local_ports, "psutil", denied), patch.object(
                denied, "net_connections", side_effect=PermissionError):
            self.assertIsNone(local_ports.development_ports())


class DesktopDiscovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.hub = server.Hub(data=self.root / ".state", port=unused_port())
        self.lib = self.hub.lib
        self.req = SimpleNamespace(headers={})

    def file(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")
        return path

    async def call(self, action, **data):
        return await self.hub.api(self.req, server.LOOP, "smart/" + action, data)

    async def test_manager_proxies_registered_services_and_visitors_are_excluded(self):
        target = self.lib.build(dict(kind="service", url="3000"), True)
        self.lib.replace(target)
        self.lib.visitor_ports.add(5000)
        ports = (self.lib.port, target["port"], 3000, 5000, 5173)
        hints = [dict(label="Node.js", port=p, url=f"http://127.0.0.1:{p}") for p in ports]
        before = self.lib.path.read_bytes()
        with patch("smart.development_ports", return_value=hints) as discover, \
                patch("smart.listening", side_effect=AssertionError("no network probes")):
            self.assertEqual((await self.call("ports"))["rows"], hints[-1:])
            args = dict(value=hints[-1]["url"], template="port", detected="Node.js")
            row, = (await self.call("inspect", **args))["rows"]
            self.assertEqual(row["name"], "Node.js · 5173")
            self.assertIn("未验证", row["warnings"][0])
            self.assertFalse(row["shared"] or row["bulk"])
            self.assertFalse(set(row).intersection({"pid", "script", "path", "trusted"}))
            discover.return_value = [dict(hints[-1], label="Python")]
            with self.assertRaisesRegex(ValueError, "刷新"):
                await self.call("inspect", **args)
            discover.return_value = []
            with self.assertRaisesRegex(ValueError, "刷新"):
                await self.call("inspect", **args)
            discover.return_value = None
            self.assertEqual(await self.call("ports"), dict(rows=[], available=False))
            self.assertTrue((await self.call("inspect", value="50123"))["rows"][0]["canCheckPort"])
        self.assertEqual(self.lib.path.read_bytes(), before)

    async def test_paired_device_cannot_read_or_modify_discovery_scope(self):
        token = "test"
        self.req.headers["X-Device"] = token
        self.lib.state["devices"] = [dict(id="device", digest=server.fingerprint(token),
                                          expires=time.time() + 60)]
        with patch("smart.development_ports", side_effect=AssertionError("not desktop")):
            for action in ("smart/ports", "smart/add-root", "smart/inspect"):
                with self.assertRaises(web.HTTPForbidden):
                    await self.hub.api(self.req, "127.0.0.2", action, {"path": str(self.root)})
        self.assertEqual(self.lib.state["roots"], [])

    async def test_workspace_discovery_respects_manifest_and_confirmed_scope(self):
        self.file("集合/suite/package.json", "{}")
        self.file("集合/suite/apps/notes/app.py", "app = Flask(__name__)\nraise SystemExit(54)")
        self.file("集合/suite/packages/view/package.json", '{"devDependencies":{"vite":"6"}}')
        self.file("集合/suite/projects/site/index.html", "<title>Demo</title>")
        for excluded in ("private", ".hidden", "shadow", "nested/deep"):
            self.file(f"集合/suite/apps/{excluded}/main.py", "app = FastAPI()")
        self.file("集合/suite/apps/shadow/qitai.json", "{}")
        self.file("隔离/apps/other/app.py", "app = Flask(__name__)")
        with patch("subprocess.Popen", side_effect=AssertionError("no script execution")), \
                patch("smart.development_ports", side_effect=AssertionError("no background enumeration")):
            self.assertEqual((await self.call("scan"))["rows"], [])
            root = str(self.root / "集合")
            await self.call("add-root", path=root)
            await self.call("add-root", path=root)
            await self.call("add-root", path=str(self.root / "集合/suite"))
            self.assertEqual(len(self.lib.state["roots"]), 2)
            rows = (await self.call("scan"))["rows"]
            self.assertEqual(sorted(row.get("runtime", row["kind"]) for row in rows),
                             ["flask", "static", "vite"])
            self.assertFalse(any(row["shared"] for row in rows))
            self.assertFalse(any(row["bulk"] for row in rows if row["kind"] == "service"))
            self.assertFalse(self.lib.state["items"])
            self.assertFalse((await self.call("status"))["watch"])

    async def test_new_roots_are_atomic_and_validate_paths(self):
        for name in ("A", "B"):
            (self.root / name).mkdir()
        await asyncio.gather(*(self.call("add-root", path=str(self.root / p)) for p in ("A", "B")))
        before = self.lib.path.read_bytes()
        self.assertEqual(set(self.lib.state["roots"]), {str(self.root / n) for n in ("A", "B")})
        for value in (self.root.anchor, str(self.root / ".state"), "relative", "", "//host/path"):
            with self.assertRaises(ValueError):
                await self.call("add-root", path=value)
        with patch.object(self.lib, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            await self.call("add-root", path=str(self.root))
        self.assertEqual(len(self.lib.state["roots"]), 2)
        self.assertEqual(self.lib.path.read_bytes(), before)
