"""Bounded, revocable file streams and isolated static web origins."""
import asyncio
import os
from pathlib import Path
import re
import secrets
import time
from urllib.parse import quote
import zipfile

from aiohttp import web

from .protocol import (CHUNK, TOKEN, WEB_TYPES, digest, ordinary, preview_type, require,
                       suffix, token, token_hash, valid_path)


async def listen(app, host, port):
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, keepalive_timeout=12,
                           auto_decompress=False)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
        return runner
    except BaseException:
        await runner.cleanup()
        raise


def open_regular(path, expected):
    path = Path(path)
    try:
        info = path.lstat()
        if not ordinary(info) or info.st_size != expected or path.resolve(strict=True) != path:
            raise web.HTTPNotFound()
        stream = path.open("rb")
        try:
            current = os.fstat(stream.fileno())
            if (not ordinary(current) or current.st_size != expected or not os.path.samestat(info, current)
                    or path.resolve(strict=True) != path):
                raise web.HTTPNotFound()
            return stream
        except BaseException:
            stream.close()
            raise
    except (OSError, RuntimeError):
        raise web.HTTPNotFound() from None


def range_of(raw, size):
    if not raw:
        return 0, size, 200
    m = re.fullmatch(r"bytes=([0-9]{0,16})-([0-9]{0,16})", raw)
    if m and (m[1] or m[2]):
        if m[1]:
            lo = int(m[1])
            hi = min(size, int(m[2])+1) if m[2] else size
        else:
            lo, hi = max(0, size-int(m[2])), size
        if lo < hi:
            return lo, hi, 206
    raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{size}"})


def headers():
    return {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "geolocation=(),camera=(),microphone=(),payment=(),usb=()",
            "Cross-Origin-Opener-Policy": "same-origin", "X-Frame-Options": "DENY"}


# No service worker or network access to the station or management origins.
PROJECT_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
               "connect-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
               "media-src 'self' data: blob:; font-src 'self' data:; manifest-src 'self'; "
               "worker-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'none'; object-src 'none'")
PASSIVE_CSP = "default-src 'none'; frame-ancestors 'none'; sandbox; base-uri 'none'; form-action 'none'"


class Sink:
    """Unseekable zip target. Drain after each input block."""
    def __init__(self):
        self.blocks = []

    def write(self, chunk):
        if chunk:
            self.blocks.append(bytes(chunk))
        return len(chunk)

    def flush(self):
        pass

    async def drain(self, response):
        for block in self.blocks:
            await response.write(block)
        self.blocks.clear()


class Content:
    def __init__(self, manifest, path, valid=lambda: True, charge=lambda amount: True, *, index=None, imported=False):
        self.info, self.path = manifest, path
        self.imported = imported
        self.valid, self.charge = valid, charge
        self.index = index if index is not None else {entry["path"]: entry for entry in manifest["files"]}

    async def authorize(self, amount=0):
        if not await asyncio.to_thread(self.valid):
            raise web.HTTPGone(text="分享已停止。")
        if amount and not await asyncio.to_thread(self.charge, amount):
            raise web.HTTPTooManyRequests(text="今日流量已用完。")

    async def send(self, req, row, *, project=False, inline=True):
        if req.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(req.method, ("GET", "HEAD"))
        size, name = row["size"], row["path"]
        lo, hi, status = range_of(req.headers.get("Range"), size)
        head = headers()
        if self.imported and project:
            # Only an explicitly imported project has a stable, loopback-only origin.
            # The browser still asks per-origin. Station and public previews stay blocked.
            head["Permissions-Policy"] = head["Permissions-Policy"].replace("microphone=()", "microphone=(self)")
        mime = WEB_TYPES.get(suffix(name)) if project else preview_type(name)
        if not inline or not mime:
            head["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name.split("/")[-1], safe="")
            mime = "application/octet-stream"
        head.update({"Content-Length": str(hi-lo), "Content-Type": mime, "Accept-Ranges": "bytes",
                     "Content-Security-Policy": PROJECT_CSP if project else PASSIVE_CSP})
        if status == 206:
            head["Content-Range"] = f"bytes {lo}-{hi-1}/{size}"
        response = web.StreamResponse(status=status, headers=head)
        with await asyncio.to_thread(open_regular, self.path(row), size) as src:
            await self.authorize(hi-lo if req.method == "GET" else 0)
            try:
                await response.prepare(req)
                if req.method == "GET":
                    src.seek(lo)
                    left = hi-lo
                    while left:
                        data = await asyncio.to_thread(src.read, min(left, CHUNK))
                        if not data or not await asyncio.to_thread(self.valid):
                            if req.transport:
                                req.transport.close()
                            return response
                        left -= len(data)
                        await response.write(data)
                await response.write_eof()
            except ConnectionError:
                # Browser media probes routinely cancel a 206 when they already have enough data.
                # Never issue a second response or log an error on an abandoned connection.
                response.force_close()
        return response

    async def archive(self, req):
        size = sum(r["size"] for r in self.info["files"])
        await self.authorize(size if req.method == "GET" else 0)
        out = web.StreamResponse(headers={**headers(), "Content-Type": "application/zip",
            "Content-Disposition": "attachment; filename*=UTF-8''" +
                 quote(self.info["title"][:60].replace("/", "-").replace("\\", "-")+".zip", safe="")})
        await out.prepare(req)
        if req.method == "HEAD":
            await out.write_eof()
            return out
        sink = Sink()
        try:
            with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for row in self.info["files"]:
                    with await asyncio.to_thread(open_regular, self.path(row), row["size"]) as f:
                        left = row["size"]
                        with archive.open(row["path"], mode="w") as entry:
                            while left:
                                await self.authorize()
                                data = await asyncio.to_thread(f.read, min(CHUNK, left))
                                if not data:
                                    raise OSError()
                                left -= len(data)
                                entry.write(data)
                                await sink.drain(out)
                        await sink.drain(out)
            await self.authorize()
            await sink.drain(out)
            await out.write_eof()
        except (OSError, web.HTTPException):
            if req.transport:
                req.transport.close()
        return out


_BOOT = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>打开项目</title><body>正在验证访客权限…
<script>
const ticket=location.hash.slice(1);
history.replaceState(null,'',location.pathname);
fetch('/__grant',{method:'POST',headers:{'Content-Type':'text/plain'},
 body:ticket,redirect:'error'}).then(r=>{
 if(!r.ok)throw new Error();
 location.replace('/');
}).catch(()=>document.body.textContent='体验入口已失效，请从分享页重新打开。');
</script></body></html>"""


class Runtime:
    """One static version on its own origin. No station or manager scripts here."""
    def __init__(self, origin, content):
        self.origin, self.content = origin, content
        self.visits, self.tickets = {}, {}
        self.runner = None
        self.last = time.monotonic()
        self.secure = origin.startswith("https://")
        self.cookie = ("__Host-" if self.secure else "") + "qtapp" + secrets.token_hex(6)

    def issue(self):
        self.last = t = time.monotonic()
        self.tickets = {k: v for k, v in self.tickets.items() if v > t}
        self.visits = {k: v for k, v in self.visits.items() if v > t}
        require(len(self.tickets) < 256 and len(self.visits) < 10000, "正在访问的人数较多，请稍后再试。")
        ticket = token()
        self.tickets[token_hash(ticket)] = t+60
        return self.origin+"/__launch#"+ticket

    async def serve(self, req):
        if req.host != self.origin.split("://", 1)[1] or "Service-Worker" in req.headers:
            raise web.HTTPForbidden()
        if req.headers.get("Origin") not in (None, self.origin):
            raise web.HTTPForbidden()
        if req.method == "POST" and req.path == "/__grant":
            if req.content_type != "text/plain" or req.content_length not in (43, None):
                raise web.HTTPForbidden()
            raw = await req.text()
            if not TOKEN.fullmatch(raw) or self.tickets.pop(token_hash(raw), 0) < time.monotonic():
                raise web.HTTPForbidden()
            await self.content.authorize()
            key = token()
            self.visits[token_hash(key)] = time.monotonic()+21600
            reply = web.Response(status=204, headers=headers())
            reply.set_cookie(self.cookie, key, httponly=True, secure=self.secure, samesite="Strict", path="/")
            return reply
        if req.method == "GET" and req.path == "/__launch":
            return web.Response(text=_BOOT, content_type="text/html",
                                headers={**headers(), "Content-Security-Policy": PROJECT_CSP})
        raw = req.cookies.get(self.cookie, "")
        if not TOKEN.fullmatch(raw) or self.visits.get(token_hash(raw), 0) < time.monotonic():
            raise web.HTTPUnauthorized(text="请从分享页重新进入。")
        self.last = time.monotonic()
        path = req.path[1:] or self.content.info["entry"]
        if not path or not valid_path(path):
            raise web.HTTPNotFound()
        row = self.content.index.get(path)
        if not row and self.content.info["spa"] and not Path(path).suffix and "text/html" in req.headers.get("Accept", ""):
            row = self.content.index.get(self.content.info["entry"])
        if not row:
            raise web.HTTPNotFound()
        return await self.content.send(req, row, project=True)


class RuntimePool:
    """Private deployments use a dedicated port. Public deployments require wildcard HTTPS."""
    def __init__(self, listen_ip, public_host, domain=""):
        self.ip, self.host, self.domain = listen_ip, public_host, domain
        self.by_key, self.by_host = {}, {}
        self.lock = asyncio.Lock()

    async def start_import(self, key, copy, content, host, port):
        """Keep one local origin per trusted record across upgrades and restarts."""
        require(self.ip == "127.0.0.1" and not self.domain and content.imported)
        require(re.fullmatch(r"q[0-9a-f]{32}\.localhost", host))
        require(type(port) is int and (port == 0 or 1024 <= port <= 65535))
        async with self.lock:
            current = self.by_key.get(key)
            if current:
                require(current.origin == f"http://{host}:{port}", "本机项目身份不一致，请重启栖台。")
                if current.copy != copy:
                    current.tickets.clear()
                    current.visits.clear()
                    current.content = content
                    current.copy = copy
                return current.issue(), port
            require(len(self.by_key) < 64, "当前打开的项目过多，请稍后再试。")
            runtime = Runtime("", content)
            runtime.copy = copy
            app = web.Application(client_max_size=4096)
            app.router.add_route("*", "/{path:.*}", runtime.serve)
            try:
                runtime.runner = await listen(app, self.ip, port)
            except OSError as error:
                raise ValueError("此项目上次使用的本机端口暂时不可用。请关闭冲突程序后重试，原进度仍保留。") from error
            assigned = runtime.runner.addresses[0][1]
            runtime.origin = f"http://{host}:{assigned}"
            self.by_key[key] = runtime
            return runtime.issue(), assigned

    async def start(self, key, content):
        async with self.lock:
            current = self.by_key.get(key)
            if current:
                return current.issue()
            require(len(self.by_key) < 64, "当前在线的项目版本过多，请稍后再试。")
            if self.domain:
                site = "q" + digest(key.encode())[:32] + "." + self.domain
                runtime = Runtime("https://" + site, content)
                self.by_host[site] = runtime
            else:
                runtime = Runtime("", content)
                app = web.Application(client_max_size=4096)
                app.router.add_route("*", "/{path:.*}", runtime.serve)
                runtime.runner = await listen(app, self.ip, 0)
                port = runtime.runner.addresses[0][1]
                runtime.origin = f"http://{self.host}:{port}"
            self.by_key[key] = runtime
            return runtime.issue()

    async def reap(self, all_items=False):
        async with self.lock:
            for key, runtime in list(self.by_key.items()):
                if all_items or runtime.last < time.monotonic()-21600 or not await asyncio.to_thread(runtime.content.valid):
                    self.by_key.pop(key, None)
                    self.by_host.pop(runtime.origin.split("://", 1)[1], None)
                    if runtime.runner:
                        await runtime.runner.cleanup()

    async def close(self):
        await self.reap(True)
