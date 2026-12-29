"""Run the staged EXE with no user Python or application data, including Unicode paths."""
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler, Request


ROOT = Path(__file__).resolve().parents[2]
HTTP = build_opener(ProxyHandler({}))


def api(port, name, data=None):
    req = Request(f"http://127.0.0.1:{port}/api/{name}", json.dumps(data or {}).encode("utf-8"),
                  {"Content-Type": "application/json", "X-Qitai": "1"})
    with HTTP.open(req, timeout=4) as response:
        return json.load(response)


def test(root, trial):
    local = root / "用户 数据"
    state = local / "Qitai/.state"
    exe = root / "栖台 测试/Qitai.exe"
    if trial:
        shutil.copytree(ROOT / "dist/windows-trial/Qitai", exe.parent)
    else:
        from zipfile import ZipFile
        with ZipFile(ROOT / "dist/Qitai-Windows-x64.zip") as z:
            z.extractall(root)
        (root / "Qitai").rename(exe.parent)
        assert (exe.parent / "app/dist/Qitai-Universal.apk").is_file()
        assert not (exe.parent / "app/dist/Qitai.apk").exists()
    before = {p: p.stat().st_mtime_ns for p in exe.parent.rglob("*") if p.is_file()}
    profile = root / "profile"
    profile.mkdir()
    decoy = root / "PYTHONPATH"
    decoy.mkdir()
    (decoy / "server.py").write_text("raise RuntimeError('host dependency leak')", encoding="ascii")
    env = {**os.environ, "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
           "LOCALAPPDATA": str(local), "USERPROFILE": str(profile), "PYTHONPATH": str(decoy),
           "PYTHONHOME": str(decoy)}
    with socket.socket() as conflict:
        conflict.bind(("127.0.0.1", 0))
        conflict.listen()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        cmd = [exe, "--background", "--port", str(port)]
        kwargs = dict(env=env, cwd=profile, creationflags=subprocess.CREATE_NO_WINDOW)
        failure = subprocess.run([*cmd[:-1], str(conflict.getsockname()[1])], **kwargs, timeout=25)
        assert failure.returncode and not (state / "library.json").exists()
        print("PASS clean refusal on occupied explicit port")

    page = root / "网页"
    page.mkdir()
    source = page / "index.html"
    source.write_text("<title>桌面验证</title>win64-ok", encoding="utf-8")
    for turn in range(2):
        process = subprocess.Popen(cmd if not turn else [exe, "--background"], **kwargs)
        ready = False
        try:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError((state / "launcher.log").read_text("utf-8")[-1600:])
                if (state / "desktop.pid").is_file():
                    if (state / "desktop.port").read_text("ascii") != str(port):
                        raise RuntimeError("Unexpected server port")
                    ready = True
                    break
                time.sleep(.15)
            assert ready, "Server start timed out"
            with HTTP.open(f"http://127.0.0.1:{port}/", timeout=4) as response:
                assert "desktop.js" in response.read().decode("utf-8")
            overview = api(port, "state")
            assert overview["port"] == port
            mobile = api(port, "mobile/status")
            assert overview["bundled"] and mobile["universal"] == (not trial)
            assert not mobile["personal"] and mobile["uiGeneration"] == 1 and not mobile["changed"]
            if not turn:
                candidate = "5173" if port != 5173 else "5174"
                row = api(port, "smart/inspect", {"value": candidate})["rows"][0]
                assert row["url"] == f"http://127.0.0.1:{candidate}" and not row["shared"]
                assert row["canCheckPort"] and "script" not in row
                assert all((exe.parent / f).is_file() for f in ("LICENSE", "PRIVACY.md", "SECURITY.md"))
                print("PASS bare port, default scope and distribution notices")
            identity = (mobile["fingerprint"], mobile["sha256"], mobile["version"])
            if not turn:
                first_identity = identity
            else:
                assert identity == first_identity
                print("PASS stable mobile identity, signed UI and no duplicate publication on restart")
            if not turn:
                assert not overview["items"] and not overview["address"]
                key = api(port, "save", {"kind": "static", "path": str(page)})["item"]["id"]
                print("PASS clean isolated profile, hidden service, Unicode project")
            else:
                assert len(overview["items"]) == 1 and overview["items"][0]["id"] == key
                print("PASS retained project and management port after restart")
            url = api(port, "open", {"id": key})["url"]
            with HTTP.open(url, timeout=4) as response:
                assert b"win64-ok" in response.read()
            pid = (state / "desktop.pid").read_text("ascii")
            subprocess.run(cmd, **kwargs, timeout=20, check=True)
            assert (state / "desktop.pid").read_text("ascii") == pid and process.poll() is None
            print("PASS static page, single instance, launcher re-entry")
            if turn:
                demo = api(port, "welcome/demo")
                assert demo["created"] and not demo["item"]["shared"]
                assert api(port, "welcome/demo")["created"] is False
                url = api(port, "open", {"id": demo["item"]["id"]})["url"]
                with HTTP.open(url, timeout=4) as response:
                    assert "随手计数" in response.read().decode("utf-8")
                info = api(port, "ops/support")
                assert info["edition"] == "bundle" and info["pairing"] == "none"
                assert info["access"] == "off" and info["apk"] == ("absent" if trial else "available")
                assert isinstance(api(port, "smart/ports")["rows"], list)
                assert api(port, "distribution/status")["repository"] == ""
                for css in ("welcome25.css", "diagnostics25.css"):
                    with HTTP.open(f"http://127.0.0.1:{port}/{css}", timeout=4) as response:
                        assert response.headers.get_content_type() == "text/css" and len(response.read()) > 60
                print("PASS packaged demo, discovery, private feedback, offline updates default and UI assets")
        finally:
            if ready and process.poll() is None:
                api(port, "quit")
            if process.wait(timeout=25) != 0:
                raise RuntimeError((state / "launcher.log").read_text("utf-8")[-1600:])
    assert before == {p: p.stat().st_mtime_ns for p in exe.parent.rglob("*") if p.is_file()}
    print("PASS no writes to the program tree")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", action="store_true")
    with tempfile.TemporaryDirectory(prefix="qitai-win-") as scratch:
        test(Path(scratch), parser.parse_args().trial)
