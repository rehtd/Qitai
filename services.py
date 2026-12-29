"""Explicit, local-only service recipes. Never accept shell commands over HTTP."""
import asyncio
from html.parser import HTMLParser
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

import aiohttp
import desktop
try:
    import psutil
except (ImportError, OSError, RuntimeError):
    psutil = None

from aiohttp import web
from multidict import CIMultiDict
from yarl import URL


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    # Windows venv/python.exe is often a launcher. The HTTP server actually
    # lives in its child. Scope cleanup to this launch, never a name or port.
    _win = ctypes.WinDLL("kernel32", use_last_error=True)
    _win.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _win.CreateJobObjectW.restype = wintypes.HANDLE
    _win.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _win.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _win.CloseHandle.argtypes = (wintypes.HANDLE,)

    _win.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _win.CreateFileW.restype = wintypes.HANDLE

    def _log_in_use(path):
        # A Job can report termination before its descendants release inherited log handles.
        # Zero desired access only asks for metadata and can succeed while a
        # child still has the file open. Probe for delete sharing, without
        # changing the file or requesting delete-on-close.
        delete_access = 0x00010000
        share_all = 1 | 2 | 4
        open_existing = 3
        handle = _win.CreateFileW(str(path), delete_access, share_all, None, open_existing, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            return ctypes.get_last_error() == 32
        _win.CloseHandle(handle)
        return False

    def _track_windows_child(process):
        job = _win.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        if not _win.AssignProcessToJobObject(job, process._handle):
            error = ctypes.get_last_error()
            _win.CloseHandle(job)
            raise ctypes.WinError(error)
        return job


def _origin(host, port):
    return f"http://{'[::1]' if host == '::1' else host}:{port}"


def service_directory(config):
    """Existing records keep their original script directory. New roots must match the approved entry."""
    from manifest import node_start

    script = Path(config["script"])
    if not config.get("nodeRoot"):
        return script.parent
    root = Path(config["nodeRoot"])
    if config.get("runtime") != "node" or node_start(root) != script:
        raise ValueError("项目启动入口已变化，请重新选择项目文件夹并核对脚本。")
    return root


def service_config(value, script="", runtime="", node_root=""):
    # A bare port always refers to this computer. Keep explicit localhost/IPv6
    # origins intact for projects already using browser storage there.
    if re.fullmatch(r"[0-9]+", value):
        if len(value) > 5 or value.startswith("0") or not 1024 <= int(value) <= 65535:
            raise ValueError("请填写 1024 至 65535 的本机 HTTP 端口，例如 5173。")
        value = "http://127.0.0.1:" + value
    elif re.match(r"^(?:localhost|127\.0\.0\.1|\[::1\]):[0-9]+(?:/|$)", value, re.I):
        value = "http://" + value
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("请检查本机 HTTP 地址和端口，端口范围为 1024 至 65535。") from None
    if (parts.scheme != "http" or parts.hostname not in ("localhost", "127.0.0.1", "::1")
            or parts.username is not None or not port or port < 1024
            or parts.path not in ("", "/") or parts.query or parts.fragment):
        raise ValueError("请填写本机 HTTP 根地址，例如 http://127.0.0.1:5173。"
                         "请勿带路径或参数，开放范围是整个端口。")
    config = {"url": _origin(parts.hostname, parts.port), "target": parts.port}
    if script:
        source = Path(script.strip('"'))
        if not source.is_absolute() or str(source).startswith("\\\\") or not source.is_file():
            raise ValueError("请指定本机已有的启动脚本。")
        source = source.resolve()
        if runtime == "vite":
            if source.name != "package.json":
                raise ValueError("Vite 项目请选择项目目录中的 package.json。")
        elif source.suffix.lower() not in {"node": {".js", ".mjs", ".cjs"}, "python": {".py"},
                                          "streamlit": {".py"}, "flask": {".py"},
                                          "fastapi": {".py"}}.get(runtime, ()):
            raise ValueError("脚本类型和启动方式不匹配。")
        if runtime in {"flask", "fastapi"} and not source.stem.isidentifier():
            raise ValueError("请选择有效的 Python 模块名，例如 app.py 或 main.py。")
        config.update(script=str(source), runtime=runtime)
        if node_root:
            config["nodeRoot"] = node_root
            service_directory(config)
    return config


def system_python():
    if not desktop.BUNDLED:
        return sys.executable
    # The isolated runtime ships without pip/venv. Never install user packages into it.
    runtime = Path(sys.executable).resolve().parent
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        directory = Path(entry.strip('"'))
        if not directory.is_absolute() or directory.name.casefold() == "windowsapps":
            continue
        candidate = directory / "python.exe"
        if candidate.is_file() and candidate.resolve().parent != runtime:
            return str(candidate)
    raise ValueError("此项目需要独立的 Python。请在项目旁准备 .venv，或安装 Python 并加入 PATH。")


def project_python(script):
    for name in (".venv", "venv"):
        env = script.parent / name
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if python.is_file() and (name == ".venv" or (env / "pyvenv.cfg").is_file()):
            return str(python)
    return system_python()


def command(config):
    script = Path(config["script"])
    if not script.is_file():
        raise ValueError("启动脚本已移动，请编辑项目。")
    runtime = config["runtime"]
    address = "::1" if urlsplit(config["url"]).hostname == "::1" else "127.0.0.1"
    bind = ["--host", address, "--port", str(config["target"])]
    if runtime in {"node", "vite"}:
        node = shutil.which("node")
        if not node:
            raise ValueError("未找到 Node.js，请先安装或改用已启动的服务。")
        if runtime == "vite":
            vite = script.parent / "node_modules/vite/bin/vite.js"
            if not vite.is_file():
                raise ValueError("未找到本项目的 Vite，请检查服务依赖。")
            return [node, str(vite), *bind, "--strictPort"]
        return [node, str(script)]
    exe = project_python(script)
    if runtime == "flask":
        return [exe, "-m", "flask", "--app", script.name, "run", "--no-reload", "--no-debugger", *bind]
    if runtime == "fastapi":
        with script.open("rb") as source:
            code = source.read(262144).decode("utf-8-sig", "replace")
        match = re.search(r"(?m)^([a-zA-Z_]\w*)\s*(?::[^=\n]+)?=\s*(?:fastapi\.)?FastAPI\s*\(", code)
        variable = match[1] if match else "app"
        return [exe, "-m", "uvicorn", f"{script.stem}:{variable}", *bind]
    if runtime == "streamlit":
        return [exe, "-m", "streamlit", "run", str(script), "--server.headless=true",
                f"--server.address={address}", f'--server.port={config["target"]}',
                "--browser.gatherUsageStats=false"]
    return [exe, str(script)]


async def listening(port, host="127.0.0.1", timeout=0.5):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        await writer.wait_closed()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


def listener_state(process, host, port):
    """Return (matching listener, active connections) for this launch and its children only."""
    if psutil is None or not process or process.poll() is not None:
        return False, False
    addresses = {host, "0.0.0.0" if host == "127.0.0.1" else "::"}
    owned = active = False
    try:
        owner = psutil.Process(process.pid)
        for child in [owner, *owner.children(recursive=True)]:
            try:
                for conn in child.net_connections(kind="tcp"):
                    if conn.laddr and conn.laddr.port == port and conn.laddr.ip in addresses:
                        owned |= conn.status == psutil.CONN_LISTEN
                        active |= conn.status == psutil.CONN_ESTABLISHED
            except psutil.NoSuchProcess:
                continue
    except (psutil.Error, OSError):
        return False, False
    return (owned, active) if process.poll() is None else (False, False)


class Services:
    def __init__(self, data):
        self.data = data
        self.children = {}
        self.locks = {}
        self._routes = {}
        self._jobs = {}
        self.access = {}
        self.installing = set()
        self.failures = {}

    def owned(self, key):
        process = self.children.get(key)
        return bool(process and process.poll() is None)

    async def _ready(self, key, config):
        # Pin a numeric loopback at open time. Never resolve localhost via DNS
        # or retry a failed proxy request against a different service.
        host = urlsplit(config["url"]).hostname
        hosts = ("127.0.0.1", "::1") if host == "localhost" else (host,)
        for address in hosts:
            if address in ("127.0.0.1", "::1") and await listening(config["target"], address):
                if config.get("script"):
                    process = self.children.get(key)
                    ours, _ = await asyncio.to_thread(listener_state, process, address, config["target"])
                    if not ours:
                        self._routes.pop(key, None)
                        raise ValueError(f"无法确认端口 {config['target']} 由本项目监听，已停止接入。"
                                         "请检查端口占用或选择使用已运行的服务。")
                self.failures.pop(key, None)
                self.access[key] = time.monotonic()
                self._routes[key] = (config["url"], address)
                return True
        return False

    def upstream(self, item):
        config = item["config"]
        source, address = self._routes.get(item["id"], (None, None))
        if source != config["url"] or (config.get("script") and not self.owned(item["id"])):
            raise web.HTTPBadGateway(text="请返回栖台重新打开此服务。")
        return dict(config, url=_origin(address, config["target"]), _manager=self)

    async def start(self, item):
        key, config = item["id"], item["config"]
        async with self.locks.setdefault(key, asyncio.Lock()):
            port = config["target"]
            if key in self.installing:
                raise ValueError("正在安装本项目的依赖，完成后请重新打开。")
            if key in self.children and not self.owned(key):
                await self._stop(key)
            if await self._ready(key, config):
                return
            if not config.get("script"):
                raise ValueError(f"电脑上的 {port} 端口没有响应。请先启动服务，或在电脑端配置启动脚本。")
            launching = not self.owned(key)
            if launching:
                directory = service_directory(config)
                args = command(config)
                env = {**os.environ, "PORT": str(port)}
                if config.get("nodeRoot"):
                    env["HOST"] = "::1" if urlsplit(config["url"]).hostname == "::1" else "127.0.0.1"
                try:
                    with (self.data / (key + ".log")).open("wb") as log:
                        self.children[key] = subprocess.Popen(
                            args, cwd=directory, stdin=subprocess.DEVNULL,
                            stdout=log, stderr=log, env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        if os.name == "nt":
                            self._jobs[key] = _track_windows_child(self.children[key])
                except OSError as exc:
                    await self._stop(key)
                    raise ValueError("无法启动服务，请检查运行环境、脚本目录和日志写入权限。") from exc
            deadline = time.monotonic() + 25
            try:
                while self.owned(key) and time.monotonic() < deadline:
                    await asyncio.sleep(.25)
                    if await self._ready(key, config):
                        return
            except (ValueError, asyncio.CancelledError):
                if launching:
                    await self._stop(key)
                raise
            code = self.children[key].poll()
            await self._stop(key)
            if code is None:
                reason = f"启动 25 秒后端口 {port} 仍无响应，请核对监听地址与端口。"
            elif code == 0:
                reason = "脚本已正常结束，未提供持续运行的网页服务。请检查是否选中了命令行或构建脚本。"
            else:
                reason = f"启动进程提前退出（退出码 {code}），请检查入口文件、环境和依赖。"
            self.failures[key] = reason
            raise ValueError(f"启动失败。{reason}电脑日志在 .state/{key}.log")

    async def _stop(self, key):
        self.failures.pop(key, None)
        self.access.pop(key, None)
        route = self._routes.pop(key, None)
        process = self.children.pop(key, None)
        job = self._jobs.pop(key, None)
        if job is not None:
            try:
                _win.TerminateJobObject(job, 1)
            finally:
                _win.CloseHandle(job)
        if process and process.poll() is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.to_thread(process.wait, timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        if job is not None:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and _log_in_use(self.data / (key + ".log")):
                await asyncio.sleep(.03)
        if job is not None and route:
            # Windows may accept TCP connections briefly even after the job's
            # process count reaches zero. Don't reuse that stale listener.
            url, host = route
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline and await listening(urlsplit(url).port, host, .1):
                await asyncio.sleep(.03)

    async def stop(self, key):
        async with self.locks.setdefault(key, asyncio.Lock()):
            await self._stop(key)


# Only a configured numeric loopback port is reachable.
HOP = {"connection", "keep-alive", "transfer-encoding", "upgrade", "proxy-authenticate",
       "proxy-authorization", "te", "trailer", "host", "content-length", "cookie",
       "set-cookie", "forwarded", "via", "access-control-allow-origin",
       "access-control-allow-credentials"}


def filtered(headers):
    exclude = HOP | {v.strip().lower() for v in headers.get("Connection", "").split(",")}
    return CIMultiDict((k, v) for k, v in headers.items()
                       if k.lower() not in exclude and not k.lower().startswith(
                           ("sec-websocket-", "x-forwarded-", "x-qitai", "x-real-ip")))


def _location(value, port, host):
    """Keep same-service redirects on the paired device's project port."""
    try:
        target = urlsplit(value)
        if (target.scheme not in ("", "http") or target.username is not None or target.port != port
                or target.hostname not in ("localhost", "127.0.0.1", "::1")):
            return value
    except ValueError:
        return value
    path = target.path or "/"
    if target.query:
        path += "?" + target.query
    if target.fragment:
        path += "#" + target.fragment
    # A path beginning with two slashes must not become a network-path URL.
    return "http://" + host + path if path.startswith(("//", "/\\")) else path


class _LocalLinks(HTMLParser):
    """Keep browser navigation on the proxy without changing scripts or request Host."""
    def __init__(self, text, origin):
        super().__init__(convert_charrefs=False)
        self.origin = origin
        self.lines = [0, *(m.end() for m in re.finditer("\n", text))]
        self.changes = []

    def handle_starttag(self, tag, attrs):
        if tag not in {"base", "link", "a", "form"}:
            return
        name = "action" if tag == "form" else "href"
        values = [v for key, v in attrs if key == name]
        if len(values) != 1 or not values[0] or not values[0].startswith(self.origin):
            return
        tail = values[0][len(self.origin):]
        if (tail and tail[0] not in "/?#") or tail.startswith("//") or "\\" in tail or not tail.isprintable():
            return
        source = self.get_starttag_text()
        # Change only one unambiguous, quoted URL. Retain the original entity encoding.
        matches = list(re.finditer(rf"""\s{name}\s*=\s*["']""", source, re.I))
        if len(matches) != 1:
            return
        pos = matches[0].end()
        if not source.startswith(self.origin, pos):
            return
        line, column = self.getpos()
        offset = self.lines[line - 1] + column + pos
        self.changes.append((offset, "" if tail.startswith("/") else "/"))


def _relative_document(body, origin):
    try:
        text = body.decode("utf-8")
        parser = _LocalLinks(text, origin)
        parser.feed(text)
        parser.close()
    except (AssertionError, ValueError):
        return body
    chunks, index = [], 0
    for pos, prefix in parser.changes:
        chunks.extend((text[index:pos], prefix))
        index = pos + len(origin)
    return "".join([*chunks, text[index:]]).encode("utf-8")


async def local_document(request, upstream, headers, origin):
    # Never buffer unbounded pages, streaming responses, signed documents or downloads.
    if (request.method != "GET" or upstream.status != 200 or upstream.content_type != "text/html"
            or upstream.content_length is None or upstream.content_length > 256 * 1024
            or upstream.charset and upstream.charset.lower() not in {"utf-8", "utf8", "us-ascii"}
            or "no-transform" in upstream.headers.get("Cache-Control", "").lower()
            or any(k in upstream.headers for k in ("Content-Encoding", "Content-Disposition", "Content-Range",
                                                    "Content-MD5", "Content-Digest", "Digest", "Signature"))):
        return None
    body = await upstream.read()
    if origin.encode("ascii") not in body:
        return body
    updated = await asyncio.to_thread(_relative_document, body, origin)
    if updated != body:
        for key in ("ETag", "Last-Modified", "Accept-Ranges"):
            headers.popall(key, None)
        headers["Cache-Control"] = "private, no-store"
        headers["Content-Length"] = str(len(updated))
    return updated


async def relay(src, dest):
    async for msg in src:
        if msg.type == aiohttp.WSMsgType.TEXT:
            await dest.send_str(msg.data)
        elif msg.type == aiohttp.WSMsgType.BINARY:
            await dest.send_bytes(msg.data)
        else:
            break


async def proxy(request, config, session, key):
    manager = config.get("_manager")
    if manager and config.get("script"):
        process = manager.children.get(key)
        ours, _ = await asyncio.to_thread(listener_state, process, urlsplit(config["url"]).hostname,
                                          config["target"])
        if not ours or process is not manager.children.get(key):
            raise web.HTTPBadGateway(text="服务已停止或端口归属改变，请在电脑上检查。")
        manager.access[key] = time.monotonic()
    if not request.raw_path.startswith("/") or request.raw_path.startswith("//"):
        raise web.HTTPBadRequest()
    address = "::1" if urlsplit(config["url"]).hostname == "::1" else "127.0.0.1"
    origin = _origin(address, config["target"])
    target = URL(origin + request.raw_path, encoded=True)
    headers = filtered(request.headers)
    if request.headers.get("Origin"):
        headers["Origin"] = origin
    if "Referer" in headers:
        headers["Referer"] = origin + "/"
    # Namespace app cookies on the shared phone hostname, keeping hub credentials private.
    prefix = "app_" + key + "_"
    cookies = {k[len(prefix):]: v for k, v in request.cookies.items() if k.startswith(prefix)}
    try:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            protocols = [p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
            if cookies:
                headers["Cookie"] = "; ".join(k + "=" + v for k, v in cookies.items())
            async with session.ws_connect(target, headers=headers, protocols=protocols,
                                          max_msg_size=64 * 1024**2) as upstream:
                socket = web.WebSocketResponse(protocols=[upstream.protocol] if upstream.protocol else (),
                                               max_msg_size=64 * 1024**2)
                await socket.prepare(request)
                tasks = [asyncio.create_task(relay(a, b)) for a, b in ((socket, upstream), (upstream, socket))]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await socket.close()
                return socket
        if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
            headers["Accept-Encoding"] = "identity"
        body = request.content.iter_any() if request.can_read_body else None
        if request.content_length is not None:
            headers["Content-Length"] = str(request.content_length)
        async with session.request(request.method, target, data=body, headers=headers,
                                   cookies=cookies, allow_redirects=False) as upstream:
            out = filtered(upstream.headers)
            if upstream.content_type in ("text/html", "application/xhtml+xml"):
                # A backend-generated <base href="http://localhost:..."> would send
                # relative links and forms to the phone itself. Preserve existing CSP.
                out.add("Content-Security-Policy", "base-uri 'self'")
            if "Location" in out:
                out["Location"] = _location(out["Location"], config["target"], request.host)
            if "Content-Length" in upstream.headers:
                out["Content-Length"] = upstream.headers["Content-Length"]
            document = await local_document(request, upstream, out, origin)
            response = web.StreamResponse(status=upstream.status, headers=out)
            for name, cookie in upstream.cookies.items():
                response.set_cookie(prefix + name, cookie.value, path=cookie["path"] or "/",
                                    max_age=cookie["max-age"] or None, expires=cookie["expires"] or None,
                                    httponly=bool(cookie["httponly"]), secure=bool(cookie["secure"]),
                                    samesite=cookie["samesite"] or "Lax")
            await response.prepare(request)
            if document is not None:
                await response.write_eof(document)
                return response
            async for part in upstream.content.iter_chunked(65536):
                await response.write(part)
            await response.write_eof()
            return response
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        raise web.HTTPBadGateway(text="本机服务没有响应，请返回栖台重新打开。") from exc
