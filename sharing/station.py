"""A stand-alone HTTP service for published copies. It has no launcher or host file API."""
import asyncio
from collections import OrderedDict, deque
import hashlib
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.parse import urlsplit

from aiohttp import web

from .delivery import Content, RuntimePool, headers, listen
from .origins import domain, origin, private
from .protocol import (CHUNK, HEX, MAX_RESPONSE, TOKEN, WORK, ident, preview_type, read_json,
                       require, verify)
from .store import StationStore

ASSETS = Path(__file__).resolve().parent / "assets"
_GATE_CSP = ("default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; "
             "img-src 'self' data:; media-src 'self'; object-src 'none'; frame-ancestors 'none'; "
             "base-uri 'none'; form-action 'none'; worker-src 'none'")


def _bearer(request):
    value = request.headers.get("Authorization", "")
    if value.startswith("Bearer ") and TOKEN.fullmatch(value[7:]):
        return value[7:]
    return ""


def _session(request):
    value = _bearer(request) or request.cookies.get("qitai_share", "")
    return value if TOKEN.fullmatch(value) else ""


async def _body(request):
    if request.content_type != "application/json" or request.headers.get("X-Qitai-Share") != "1":
        raise web.HTTPForbidden()
    return read_json(await request.read())


class Station:
    def __init__(self, folder, *, host="127.0.0.1", port=9686, public_url="", apps_domain="",
                 embedded=False, **quotas):
        require(type(port) is int and (port == 0 or 1024 <= port <= 65535), "请选择 1024 以上的端口。")
        require(private(host) or public_url and host == "0.0.0.0", "请使用本机或可信私网 IP。")
        self.host, self.port, self.embedded = host, port, embedded
        self.public = origin(public_url) if public_url else ""
        if self.public:
            require(self.public.startswith("https://"), "公网入口需要 HTTPS。")
            if apps_domain:
                domain(apps_domain)
                control = urlsplit(self.public).hostname
                require(len(apps_domain) <= 205 and control != apps_domain
                        and not control.endswith("."+apps_domain) and not apps_domain.endswith("."+control),
                        "请将作品域名与分享页分开，例如 share.example.org 和 apps.example.org。")
        else:
            require(not apps_domain, "设置作品域名时还需提供 HTTPS 入口。")
        self.domain = apps_domain
        self.url = self.public or f"http://{host}:{port}"
        self.store = StationStore(folder, **quotas)
        self.pool = RuntimePool(host, host, apps_domain)
        self.nearby = None
        self.runner = self.sweep = None
        self.logins = {}
        self.releases = OrderedDict()
        self.auth_slots = asyncio.Semaphore(4)
        self.uploads = asyncio.Semaphore(4)
        self.readers = asyncio.Semaphore(40)

    @property
    def runnable(self):
        return not self.public or bool(self.domain)

    def _limit(self, request, work):
        # Use only the actual peer, never trust forwarding headers provided by a visitor.
        # On a reverse proxy apply an additional per-IP limit at the trusted ingress.
        t = time.monotonic()
        key = request.remote, work
        if len(self.logins) > 4096:
            self.logins = {k: q for k, q in self.logins.items() if q and q[-1] > t-60}
            if len(self.logins) > 4096:
                raise web.HTTPTooManyRequests()
        q = self.logins.setdefault(key, deque())
        while q and q[0] < t-60:
            q.popleft()
        if len(q) >= 12:
            raise web.HTTPTooManyRequests(text="验证次数过多，请稍后重试。")
        q.append(t)
        return q

    async def start(self):
        app = web.Application(client_max_size=MAX_RESPONSE)
        app.router.add_route("*", "/{path:.*}", self.handle)
        self.runner = await listen(app, self.host, self.port)
        self.port = self.runner.addresses[0][1]
        self.url = self.public or f"http://{self.host}:{self.port}"
        self.sweep = asyncio.create_task(self._sweep(), name="qitai-share-cleanup")
        return self

    async def _sweep(self):
        while True:
            try:
                await asyncio.to_thread(self.store.clean)
                await self.pool.reap()
                for tmp in self.store.root.glob("partial-*.tmp"):
                    if tmp.stat().st_mtime < time.time()-86400:
                        tmp.unlink(missing_ok=True)
            except (OSError, sqlite3.Error):
                pass
            await asyncio.sleep(300)

    async def close(self):
        if self.sweep:
            self.sweep.cancel()
            await asyncio.gather(self.sweep, return_exceptions=True)
            self.sweep = None
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        await self.pool.close()
        self.releases.clear()

    async def handle(self, request):
        try:
            if request.host != self.url.split("://", 1)[1]:
                instance = self.pool.by_host.get(request.host)
                if instance:
                    return await instance.serve(request)
                raise web.HTTPForbidden()
            if (request.headers.get("Origin") not in (None, self.url)
                    or "Content-Encoding" in request.headers or "Service-Worker" in request.headers):
                raise web.HTTPForbidden()
            path = request.path
            if request.method in ("GET", "HEAD"):
                if path == "/v1/status":
                    return self._json({"app": "qitai-station", "protocol": 1, "web": self.runnable})
                if path in ("/", "/gate.js", "/gate.css") or re.fullmatch("/s/[0-9a-f]{24}", path):
                    name = path[1:] if path.startswith("/gate.") else "index.html"
                    return web.FileResponse(ASSETS/name, headers={
                        **headers(), "Content-Security-Policy": _GATE_CSP,
                        "X-Robots-Tag": "noindex, nofollow, noarchive"})
            if path.startswith("/v1/"):
                return self._json(await self._publish(request))
            if path.startswith("/s/"):
                return await self._visit(request)
            raise web.HTTPNotFound()
        except (TypeError, KeyError, ValueError, UnicodeError, OverflowError) as exc:
            message = str(exc) if isinstance(exc, ValueError) and any("\u4e00" <= c <= "\u9fff" for c in str(exc)) else "分享请求无效。"
            return self._json({"error": message[:180]}, status=400)
        except (OSError, sqlite3.Error):
            return self._json({"error": "分享站存储暂时不可用。"}, status=503)

    @staticmethod
    def _json(value, status=200):
        return web.json_response(value, status=status, headers={**headers(), "Content-Security-Policy": _GATE_CSP})

    async def _publish(self, request):
        path = request.path
        if request.method not in ("POST", "PUT"):
            raise web.HTTPNotFound()
        if self.embedded and request.remote not in ("127.0.0.1", self.host):
            raise web.HTTPForbidden()
        if path == "/v1/bind" and not self.embedded:
            q = self._limit(request, "bind")
            data = await _body(request)
            result = await asyncio.to_thread(self.store.bind, data.get("code"), data.get("key"))
            if q:
                q.popleft()
            return result
        credential = _bearer(request)
        owner = credential and await asyncio.to_thread(self.store.owner, credential)
        if not owner:
            raise web.HTTPUnauthorized()
        if request.method == "PUT":
            parts = path.split("/")
            if (len(parts) != 6 or parts[2] != "blob" or request.content_type != "application/octet-stream"
                    or request.headers.get("X-Qitai-Share") != "1"):
                raise web.HTTPForbidden()
            work, version, key = ident(parts[3]), ident(parts[4], HEX), ident(parts[5], HEX)
            async with self.uploads:
                size = await asyncio.to_thread(self.store.expected, owner, work, version, key)
                require(request.content_length == size, "上传体积与清单不匹配。")
                return await self._receive(request, owner, work, version, key, size)
        data = await _body(request)
        if path == "/v1/begin":
            if not self.runnable:
                package = data.get("package")
                info, _ = verify(package, data.get("work"))
                require(info["kind"] != "web", "该站点只支持文件，请先配置独立的作品域名。")
            async with self.auth_slots:
                return await asyncio.to_thread(self.store.begin, owner, data)
        if path == "/v1/list":
            return await asyncio.to_thread(self.store.listing, owner)
        work = ident(data.get("work"))
        if path == "/v1/abort":
            return await asyncio.to_thread(self.store.abort, owner, work, ident(data.get("hash"), HEX))
        if path == "/v1/commit":
            return await asyncio.to_thread(self.store.commit, owner, work, ident(data.get("hash"), HEX))
        if path == "/v1/manage":
            return await asyncio.to_thread(self.store.manage, owner, work, data)
        if path == "/v1/history":
            return await asyncio.to_thread(self.store.history, owner, work)
        raise web.HTTPNotFound()

    async def _receive(self, req, owner, work, version, key, size):
        sha, received = hashlib.sha256(), 0
        stream = tempfile.NamedTemporaryFile(prefix="partial-", suffix=".tmp", dir=self.store.root, delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                while True:
                    data = await asyncio.wait_for(req.content.read(CHUNK), timeout=35)
                    if not data:
                        break
                    received += len(data)
                    require(received <= size)
                    sha.update(data)
                    await asyncio.to_thread(stream.write, data)
                await asyncio.to_thread(stream.flush)
            require(received == size)
            await asyncio.to_thread(self.store.put, owner, work, version, key, tmp, sha.hexdigest())
            return dict(stored=received)
        finally:
            tmp.unlink(missing_ok=True)

    async def _visit(self, request):
        parts = request.path.split("/")
        if len(parts) < 4 or not WORK.fullmatch(parts[2]):
            raise web.HTTPNotFound()
        work, action, args = parts[2], parts[3], parts[4:]
        current = _session(request)
        if action == "nearby" and request.method == "POST" and not args:
            if not self.embedded or "Origin" in request.headers or (request.content_length or 0) > 256:
                raise web.HTTPForbidden()
            code = (await _body(request)).get("pin")
            if not self.nearby:
                raise web.HTTPGone()
            return self._json(self.nearby.exchange(work, code))
        if action == "enter" and request.method == "POST" and not args:
            q = self._limit(request, work)
            data = await _body(request)
            async with self.auth_slots:
                bearer = await asyncio.to_thread(self.store.claim, work, data.get("secret"),
                                                  data.get("password", ""), current)
            if q:
                q.popleft()
            # Browser scripts do not need the credential in the response.
            answer = {} if request.headers.get("Origin") else {"session": bearer}
            response = self._json(answer)
            response.set_cookie("qitai_share", bearer, httponly=True, secure=bool(self.public),
                                samesite="Strict", path=f"/s/{work}/", max_age=365*86400)
            return response
        if not current:
            raise web.HTTPUnauthorized()
        if request.method not in ("GET", "HEAD") and not (action in ("launch", "report") and request.method == "POST"):
            raise web.HTTPMethodNotAllowed(request.method, ("GET", "HEAD"))
        if request.headers.get("Sec-Fetch-Site") == "cross-site":
            raise web.HTTPForbidden()
        known = request.query.get("known") if action == "info" else None
        # Keep an immutable, verified index per release, never cache visitor permissions.
        cached = self.releases.get((work, args[0])) if args else None
        if cached is not None:
            known = args[0]
        access = await asyncio.to_thread(self.store.access, work, current, known)
        if not access:
            raise web.HTTPGone(text="授权已失效。")
        value, owner, generation = access
        if action == "info" and not args:
            return self._json(value)
        if not args or args[0] != value["hash"]:
            raise web.HTTPConflict(text="版本已变化，请刷新分享页。")
        if action == "report" and request.method == "POST" and len(args) == 1:
            await _body(request)
            await asyncio.to_thread(self.store.report, work, args[0], current)
            return self._json({})
        if cached is None:
            info, sha = await asyncio.to_thread(verify, value["package"], work)
            require(sha == args[0])
            index = {row["path"]: row for row in info["files"]}
            self.releases[(work, sha)] = (info, index)
            if len(self.releases) > 8:
                self.releases.popitem(last=False)
        else:
            info, index = cached
        content = Content(info, lambda row: self.store.blob(owner, row["sha256"]),
                          lambda: self.store.valid(work, generation), lambda size: self.store.charge(owner, size),
                          index=index)
        if action == "launch" and request.method == "POST" and len(args) == 1:
            await _body(request)
            require(info["kind"] == "web" and self.runnable, "没有在线体验入口。")
            key = work + "." + str(generation) + "." + args[0]
            return self._json({"url": await self.pool.start(key, content)})
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPForbidden()
        async with self.readers:
            if action == "archive" and len(args) == 1:
                if not value["policy"]["download"]:
                    raise web.HTTPForbidden()
                return await content.archive(request)
            if action in ("file", "preview") and len(args) == 2 and re.fullmatch("[0-9]{1,4}", args[1]):
                index = int(args[1])
                if index >= len(info["files"]):
                    raise web.HTTPNotFound()
                row = info["files"][index]
                if action == "preview":
                    if info["kind"] != "files" or not preview_type(row["path"]):
                        raise web.HTTPForbidden()
                elif not value["policy"]["download"]:
                    raise web.HTTPForbidden()
                return await content.send(request, row, inline=action == "preview")
        raise web.HTTPNotFound()
