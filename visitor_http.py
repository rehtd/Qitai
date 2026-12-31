"""Guest HTTP boundary, deliberately separate from pairing, updates and the project manager."""
import asyncio
from collections import deque
import hmac
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import web
from yarl import URL

from official import GuestBudget


GATE = Path(__file__).resolve().parent / "guest"
GATE_FILES = {"": ("index.html", "text/html"), "gate.css": ("gate.css", "text/css"),
              "gate.js": ("gate.js", "text/javascript")}
SESSION_AGE = 12 * 3600


def error(message, status):
    return web.json_response({"error": message}, status=status)


async def headers(request, response):
    response.headers.update({
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "X-Robots-Tag": "noindex, nofollow, noarchive",
        "Cross-Origin-Resource-Policy": "same-origin",
    })
    if request.get("public_service") or request.get("official_guest"):
        response.headers["Strict-Transport-Security"] = "max-age=86400"
        response.headers["CDN-Cache-Control"] = "no-store"
    policy = ("default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
              "form-action 'none'; worker-src 'none'; frame-src 'none'")
    if not request.path.startswith("/_qitai/"):
        policy += ("; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; style-src 'self' 'unsafe-inline';"
                   " img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self' data:")
    if request.get("service_guest"):
        response.headers["Referrer-Policy"] = "same-origin"
        policy = policy.replace("form-action 'none'", "form-action 'self'")
        origin = urlsplit(request["service_guest"])
        scheme = "wss" if origin.scheme == "https" else "ws"
        policy += f"; connect-src 'self' {scheme}://{origin.netloc}"
    response.headers["Content-Security-Policy"] = policy


def byte_range(value, length):
    if value is None:
        return 0, length
    match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", value, re.I)
    if match and length:
        left, right = match.groups()
        if left:
            start = int(left)
            end = min(int(right) + 1, length) if right else length
            if start < end:
                return start, end
        elif right and int(right) > 0:
            return max(0, length - int(right)), length
    raise web.HTTPRequestRangeNotSatisfiable(headers={"Content-Range": f"bytes */{length}"})


def _abort(request, response):
    response.force_close()
    if request.transport:
        request.transport.close()
    return response


class GuestSite:
    def __init__(self, owner, row):
        self.owner = owner
        self.row = row
        self.paths = frozenset(row["paths"])
        self.app = web.Application(client_max_size=2048)
        self.app.on_response_prepare.append(headers)
        self.budget = GuestBudget() if row.get("provider") == "official" else None
        self.app.router.add_route("*", "/{path:.*}", self._limited if self.budget else self.serve)
        self.runner = self.tunnel = self.service = None
        self.attempts = deque()
        self.logins = asyncio.Lock()
        self.closed = False
        self.verifier = None
        self.challenge = None
        self.phase = self.diagnostic = ""
        self.started = 0.0
        self.cookie = ("__Host-" if row["mode"] != "direct" else "") + "qtvisit_" + row["id"]

    def running(self):
        return (not self.closed and (self.service is None or self.service.alive)
                and (self.row["mode"] != "quick" or self.tunnel and self.tunnel.running))

    async def close(self):
        self.closed = True
        try:
            try:
                if self.service:
                    await self.service.close()
            finally:
                if self.tunnel:
                    await self.tunnel.close()
        finally:
            if self.runner:
                await self.runner.cleanup()

    def active(self):
        return (not self.owner.stopping and self.owner.live.get(self.row["id"]) is self
                and self.owner.status(self.row) == "active")

    def _signature(self, value):
        return hmac.digest(self.owner.cookie_key(self.row), value.encode("ascii"), "sha256").hex()

    def identity(self, request, fresh=True):
        raw = request.cookies.get(self.cookie, "")
        parts = re.fullmatch(r"([0-9a-f]{32})\.(\d{1,12})\.([0-9a-f]{64})", raw, re.ASCII)
        if not parts or not hmac.compare_digest(self._signature(raw.rsplit(".", 1)[0]), parts[3]):
            return None
        if fresh and int(parts[2]) <= time.time():
            return None
        return parts[1]

    def _valid_token(self, token):
        return (isinstance(token, str) and token.isascii()
                and hmac.compare_digest(token, self.owner.token(self.row)))

    async def gate(self, request, action):
        if action in GATE_FILES and request.method in ("GET", "HEAD"):
            filename, mime = GATE_FILES[action]
            return web.Response(body=(GATE / filename).read_bytes(), content_type=mime, charset="utf-8")
        if action not in ("info", "enter") or request.method != "POST":
            raise web.HTTPNotFound()
        if (request.headers.get("Origin") != self.row["origin"]
                or request.headers.getall("X-Qitai-Guest", []) != ["1"]
                or request.content_type != "application/json" or "Content-Encoding" in request.headers):
            raise web.HTTPForbidden()
        try:
            data = await request.json()
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest() from None
        if not isinstance(data, dict) or not self._valid_token(data.get("token")):
            return error("链接无效，请向分享者索取新链接。", 403)
        row = self.row
        if action == "info":
            return web.json_response(dict(name=row["name"], kind=row.get("kind", "static"),
                                          protected=bool(row["password"]), singleUse=row.get("singleUse", False),
                                          download=row["download"], expires=row["expires"]))
        if self.logins.locked():
            return error("有人正在进入，请稍后再试。", 429)
        async with self.logins:
            now = time.monotonic()
            while self.attempts and now - self.attempts[0] >= 60:
                self.attempts.popleft()
            if row["password"]:
                if len(self.attempts) >= 6:
                    return error("尝试次数较多，请稍后再试。", 429)
                password = data.get("password", "")
                correct = False
                if isinstance(password, str) and 4 <= len(password) <= 64 and password.isprintable():
                    async with self.owner.pw_slots:
                        actual = await asyncio.to_thread(self.owner.password_hash, password, row["salt"])
                        correct = hmac.compare_digest(actual, row["password"])
                if not correct:
                    self.attempts.append(now)
                    return error("访问密码不正确。", 403)
            if not self.active() or not self._valid_token(data["token"]):
                return error("此链接已失效。", 410)
            identity = self.identity(request, fresh=False)
            if not identity and row["limit"] and row["count"] >= row["limit"]:
                return error("访客名额已满，请联系分享者。", 403)
            self.owner.entered(row, bool(identity))
            now = int(time.time())
            age = SESSION_AGE
            lifetime = 365 * 86400
            if request.get("public_service") or self.budget is not None:
                age = lifetime = max(1, row["expires"] - now)
            value = (identity or secrets.token_hex(16)) + "." + str(now + age)
            response = web.json_response({"ok": True, "path": row.get("path", "/")})
            response.set_cookie(self.cookie, value + "." + self._signature(value), path="/",
                                secure=row["mode"] != "direct", httponly=True,
                                samesite="Strict" if self.service else "Lax",
                                max_age=lifetime)
            return response

    async def _limited(self, request):
        request["official_guest"] = True
        if not self.budget.allow(request.path):
            raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
        self.budget.inflight += 1
        try:
            return await self.serve(request)
        finally:
            self.budget.inflight -= 1

    async def serve(self, request):
        row = self.row
        # During verification only this site's synthetic, anonymous GET can pass.
        # Never forward a probe to a project or let it claim a visitor seat.
        proof = request.headers.getall("X-Qitai-Probe", [])
        checking = (self.challenge and request.method == "GET" and request.raw_path == "/_qitai/"
                    and proof == [self.challenge] and self.owner.live.get(row["id"]) is self
                    and self.owner.status(row) == "pending")
        if not checking and (proof or not self.active()):
            raise web.HTTPGone()
        allowed = {urlsplit(row["origin"]).netloc}
        if row["mode"] == "quick" and not self.budget:
            allowed.add(f'127.0.0.1:{row["port"]}')
        public = self.service is not None and row["mode"] == "quick"
        hosts = request.headers.getall("Host", [])
        origins = request.headers.getall("Origin", [])
        # cloudflared rewrites Host to the dedicated listener. Trust only
        # the recorded HTTPS origin, never the viewer's forwarded host/IP.
        if (len(hosts) != 1 or hosts[0].lower() not in allowed or request.host.lower() != hosts[0].lower()
                or (row["ip"] == "127.0.0.1" and request.remote != "127.0.0.1")
                or (origins and origins != [row["origin"]])
                or (self.budget and not request.secure)
                or ((public or self.budget) and request.headers.getall("X-Forwarded-Proto", []) != ["https"])
                or "Service-Worker" in request.headers or len(request.headers.getall("Upgrade", [])) > 1):
            raise web.HTTPForbidden()
        request["public_service"] = public
        path = request.path
        if not path.startswith("/") or path.startswith("//") or "\\" in path or "\x00" in path:
            raise web.HTTPNotFound()
        if request.headers.get("Upgrade") and (not self.service or path.startswith("/_qitai/")
                                              or request.headers["Upgrade"].lower() != "websocket"):
            raise web.HTTPForbidden()
        if checking:
            response = await self.gate(request, "")
            response.headers["X-Qitai-Probe"] = self.challenge
            return response
        archive = path == "/_qitai/download"
        if path.startswith("/_qitai/") and not archive:
            return await self.gate(request, path[len("/_qitai/"):])
        first = path[1:].split("/")[0].lower()
        if first in ("__qitai_enter", "__qitai_progress", "__qitai_sync.js"):
            raise web.HTTPNotFound()
        if not self.service:
            if first in ("api", "android", "health"):
                raise web.HTTPNotFound()
            if request.method not in ("GET", "HEAD"):
                raise web.HTTPMethodNotAllowed(request.method, ("GET", "HEAD"))
        if not self.identity(request):
            return web.Response(text="请使用分享者提供的完整链接重新进入。", status=401)
        generation = row["generation"]
        cutoff = int(request.cookies[self.cookie].split(".")[1])

        def valid():
            return self.active() and generation == row["generation"] and time.time() < cutoff

        try:
            item = self.owner.project(row)
        except ValueError:
            raise web.HTTPGone() from None
        if archive:
            if not row["download"] or request.method != "GET":
                raise web.HTTPForbidden()
            return await self.download(request, item, valid)
        if self.service:
            request["service_guest"] = row["origin"]
            return await self.service.forward(request, row, valid)
        if not path.endswith("/") and path[1:] + "/index.html" in self.paths:
            location = URL.build(path=path + "/").with_query(request.query)
            raise web.HTTPFound(location=str(location))
        try:
            length, mime, handle = await asyncio.to_thread(self.owner.files.open, item, self.paths, path)
        except (ValueError, OSError):
            raise web.HTTPNotFound() from None
        with handle:
            if not valid():
                raise web.HTTPGone()
            partial = request.headers.get("Range")
            start, end = byte_range(partial, length)
            response = web.StreamResponse(status=206 if partial else 200,
                                          headers={"Content-Type": mime, "Accept-Ranges": "bytes"})
            if partial:
                response.headers["Content-Range"] = f"bytes {start}-{end-1}/{length}"
            response.content_length = end - start
            if request.method == "HEAD":
                return response
            if start:
                handle.seek(start)
            try:
                await response.prepare(request)
                remaining = end - start
                while remaining:
                    chunk = await asyncio.to_thread(handle.read, min(remaining, 256 * 1024))
                    if not chunk or not valid():
                        return _abort(request, response)
                    await response.write(chunk)
                    remaining -= len(chunk)
                await response.write_eof()
                return response
            except OSError:
                # Seeking or closing a media tab cancels the previous range stream.
                return _abort(request, response)

    async def download(self, request, item, valid):
        if self.owner.pack_slots.locked():
            raise web.HTTPTooManyRequests()
        async with self.owner.pack_slots:
            chunks = self.owner.files.archive(item, self.paths, valid)
            response = web.StreamResponse(headers={
                "Content-Type": "application/zip",
                "Content-Disposition": 'attachment; filename="Qitai-project.zip"',
            })
            try:
                while True:
                    block = asyncio.create_task(asyncio.to_thread(next, chunks, None))
                    try:
                        chunk = await asyncio.shield(block)
                    except asyncio.CancelledError:
                        # Never close a generator concurrently with its file read.
                        await asyncio.gather(block, return_exceptions=True)
                        raise
                    if not valid():
                        raise ValueError
                    if chunk is None:
                        break
                    if not response.prepared:
                        await response.prepare(request)
                    await response.write(chunk)
                await response.write_eof()
                return response
            except (OSError, ValueError):
                if response.prepared:
                    return _abort(request, response)
                raise web.HTTPGone() from None
            finally:
                chunks.close()
