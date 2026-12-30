"""Exercise setup, upgrade and removal in a disposable account layout, on Windows.

The installer is compiled with ISOLATED. The real Start menu, desktop, registry,
running Qitai and user data are never targets. The packaged launcher is unmodified.
"""
import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

from build_setup import BUNDLE, build


class Check:
    def __init__(self, root):
        self.root = root
        (root / "isolated-check.txt").touch()
        self.env = dict(os.environ, QITAI_INSTALL_CHECK=str(root), LOCALAPPDATA=str(root),
                        PATH=os.environ["SystemRoot"] + "\\System32", PYTHONHOME="unused", PYTHONPATH="unused")
        self.app = root / "Programs/Qitai"
        self.data = root / "Qitai/.state"
        self.start = root / "Start/栖台 Qitai.lnk"
        self.desktop = root / "Desktop/栖台 Qitai.lnk"
        self.error = root / "error.txt"

    def run(self, exe, *args, expected=0):
        self.error.unlink(missing_ok=True)
        result = subprocess.run([exe, "--quiet", *args], cwd=self.root, env=self.env, timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        assert result.returncode == expected, (result.returncode,
            self.error.read_text("utf-8") if self.error.exists() else "No diagnostic")

    def check(self, source, current, older):
        archive_entry = self.app / "Qitai.exe"
        build(source, current, qa=True)
        self.run(current, "--verify")
        assert not self.app.exists() and not self.data.exists()
        tampered = self.root / "bad.exe"
        body = bytearray(older.read_bytes())
        body[body.index(b"app/obsolete.txt")] ^= 1
        tampered.write_bytes(body)
        self.run(tampered, "--verify", expected=1)
        self.app.mkdir(parents=True)
        extra = self.app / "custom.txt"
        extra.write_text("owner", "utf-8")
        self.run(current, expected=1)
        assert extra.read_text("utf-8") == "owner" and not self.start.exists()
        extra.unlink()
        self.app.rmdir()
        self.run(older, "--desktop")
        assert self.start.is_file() and self.desktop.is_file() and archive_entry.is_file()
        self.data.mkdir(parents=True)
        preserved = self.data / "owner.bin"
        marker = os.urandom(24)
        preserved.write_bytes(marker)
        inventory = self.app / ".qitai-installed"
        valid = inventory.read_bytes()
        inventory.write_bytes(valid + b"\n" + b"0" * 64 + b" ../owner.bin")
        self.run(current, expected=1)
        inventory.write_bytes(valid)
        link = self.app / "foreign"
        try:
            link.symlink_to(self.data, target_is_directory=True)
        except OSError:
            link.mkdir()
        self.run(current, expected=1)
        if link.is_symlink():
            link.unlink()
            print("PASS reparse point refusal")
        else:
            link.rmdir()
        assert preserved.read_bytes() == marker
        extra.write_text("owner", "utf-8")
        self.run(current, expected=1)
        assert extra.read_text("utf-8") == "owner"
        extra.unlink()
        backup = archive_entry.read_bytes()
        archive_entry.write_bytes(b"custom")
        self.run(current, expected=1)
        assert archive_entry.read_bytes() == b"custom"
        archive_entry.write_bytes(backup)
        record = self.root / "registered.txt"
        record.unlink()
        record.mkdir()
        self.run(current, expected=1)
        assert archive_entry.read_bytes() == backup and (self.app / "app/obsolete.txt").exists()
        record.rmdir()
        print("PASS tampered embedded payload, path traversal, rollback after registration failure")
        self.run(current)
        assert not (self.app / "app/obsolete.txt").exists() and self.desktop.is_file()
        assert archive_entry.read_bytes() == (source / "Qitai.exe").read_bytes()
        self.run(older, expected=1)
        assert preserved.read_bytes() == marker
        print("PASS fresh install, both shortcuts, foreign folder, extra files, edited files, upgrade, downgrade denial")

    def check_foreign_shortcut(self, current):
        # The first installation provides a genuine same-named .lnk to another target.
        root = self.root / "另一个用户"
        root.mkdir()
        other = Check(root)
        other.desktop.parent.mkdir()
        original = self.desktop.read_bytes()
        other.desktop.write_bytes(original)
        other.run(current, "--desktop")
        assert other.start.is_file() and other.desktop.read_bytes() == original
        other.data.mkdir(parents=True)
        (other.data / "owner.bin").write_bytes(os.urandom(24))
        other.uninstall(foreign=original)
        print("PASS same-name shortcut to another target preserved on install and removal")

    def uninstall(self, *, foreign=None):
        files = {p: sha256(p.read_bytes()).digest() for p in self.data.rglob("*") if p.is_file()}
        self.run(self.app / "Uninstall.exe")
        for _ in range(300):
            if not (self.root / "registered.txt").exists() and not any((self.root / "Programs").iterdir()):
                break
            time.sleep(.1)
        assert not self.app.exists() and not self.start.exists()
        if foreign is None:
            assert not self.desktop.exists()
        else:
            assert self.desktop.read_bytes() == foreign
        assert not (self.root / "registered.txt").exists()
        assert not any((self.root / "Programs").iterdir())
        assert files and all(sha256(p.read_bytes()).digest() == digest for p, digest in files.items())
        # The installed uninstaller hands off to a temporary executable which
        # waits for its parent. Registry cleanup can finish before it exits.
        deadline = time.monotonic() + 30
        for helper in self.root.glob("Qitai-Uninstall-*.exe"):
            if helper.resolve().parent != self.root.resolve() or helper.is_symlink():
                raise RuntimeError("Invalid disposable uninstaller path")
            while True:
                try:
                    helper.unlink(missing_ok=True)
                    break
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32, 33) or time.monotonic() >= deadline:
                        raise
                    time.sleep(.1)
        print("PASS uninstall, retained every user-data file", len(files))

    @contextmanager
    def hub(self):
        # Use a private port and require the child PID in our own data directory.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = subprocess.Popen([self.app / "Qitai.exe", "--background", "--port", str(port)],
                                cwd=self.app, env=self.env, creationflags=subprocess.CREATE_NO_WINDOW)

        def api(action, payload=None):
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("POST", "/api/" + action, json.dumps(payload or {}).encode(), {
                    "Content-Type": "application/json", "X-Qitai": "1", "Origin": f"http://127.0.0.1:{port}"})
                response = conn.getresponse()
                data = json.load(response)
                assert response.status == 200, (action, data)
                return data
            finally:
                conn.close()

        owned = False
        try:
            for _ in range(250):
                if proc.poll() is not None:
                    raise RuntimeError((self.data / "launcher.log").read_text("utf-8")[-800:])
                if (self.data / "desktop.pid").is_file() and (self.data / "desktop.port").read_text() == str(port):
                    import psutil
                    child = psutil.Process(int((self.data / "desktop.pid").read_text()))
                    assert child.ppid() == proc.pid
                    assert any(c.laddr == ("127.0.0.1", port) and c.status == psutil.CONN_LISTEN
                               for c in child.net_connections("tcp4"))
                    owned = True
                    break
                time.sleep(.1)
            assert owned
            yield api
        finally:
            if owned and proc.poll() is None:
                api("quit")
            assert proc.wait(timeout=15) == 0

    def launch(self, current):
        path = self.root / "示例网页.htm"
        path.write_text("<title>Setup QA</title>", "utf-8")
        with self.hub() as api:
            s = api("state")
            assert s["bundled"] and not s["items"]
            item = api("save", {"kind": "static", "name": "安装保留示例", "path": str(path)})["item"]
            assert s["sharing"] and not api("sharing/status")["received"]
            checked = api("sharing/review", dict(project=item["id"], title="安装回归", author="本机"))
            sent = api("sharing/publish", dict(draft=checked["draft"], confirm=True, ip="127.0.0.1",
                                                 indices=[0], policy=dict(download=True, follow=True)))
            incoming = api("sharing/receive/inspect", dict(url=sent["url"]))["item"]
            key = incoming["id"]
            api("sharing/receive/remember", dict(id=key, subscribe=True))
            plan = api("sharing/receive/diff", dict(id=key))
            saved = api("sharing/receive/save", dict(id=key, hash=plan["hash"], confirm=True))
            assert saved["downloaded"] == 1
            self.run(current, expected=1)
            assert api("state")["items"][0]["id"] == item["id"]
        self.run(current)
        with self.hub() as api:
            loaded = api("state")["items"]
            assert len(loaded) == 1 and loaded[0]["id"] == item["id"] and loaded[0]["projectPort"] == item["projectPort"]
            current_link = api("sharing/link", dict(work=sent["work"]))
            assert current_link["url"] == sent["url"]
            after = api("sharing/receive/diff", dict(id=key))
            assert after["bytes"] == 0 and not after["dirty"]
            assert after["item"]["current"] == saved["item"]["current"] and after["item"]["subscribed"]
            api("sharing/manage", dict(work=sent["work"], action="revoke", confirm=True))
        assert (self.app/"Qitai-Station.cmd").is_file()
        cli = [self.app/"runtime/python.exe", "-I", "-B", "-X", "utf8", self.app/"app/share_station.py",
               "--data", self.root/"test-station"]
        for op in ("invite", "owners", "reports"):
            subprocess.run([*cli, op], check=True, cwd=self.root, capture_output=True, env=self.env, timeout=15)
        print("PASS packaged sharing, station CLI, links, saved copy and subscription preserved")
        print("PASS no Python in PATH, live upgrade denied, existing project and port retained after reinstall")


def fake(root):
    site = root / "fixture"
    (site / "app").mkdir(parents=True)
    (site / "runtime").mkdir()
    (site / "Qitai.exe").write_bytes(b"fixture")
    (site / "app/obsolete.txt").write_text("Old release")
    (site / "runtime/placeholder").touch()
    return site


def exercise(source=None):
    with tempfile.TemporaryDirectory(prefix="Qitai 安装测试 ") as temp:
        # .NET expands Windows short names during containment checks.
        c = Check(Path(temp).resolve(strict=True))
        current, older = c.root / "installer.exe", c.root / "previous.exe"
        fixture = fake(c.root)
        build(fixture, older, qa=True, release="0.0.1")
        if source is None:
            source = fixture
            (source / "app/obsolete.txt").unlink()
            (source / "app/home.htm").touch()
            (source / "Qitai.exe").write_bytes(b"replacement")
            c.check(source, current, older)
            c.check_foreign_shortcut(current)
        else:
            c.check(source, current, older)
            c.launch(current)
        c.uninstall()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=BUNDLE)
    args = parser.parse_args()
    exercise(args.source.resolve())
