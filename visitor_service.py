"""Isolated visitor proxy for one locally approved HTTP service.

The backend is trusted by the owner. A landing page is navigation, never a
path ACL. No guest request may select an upstream, launch or restart a process.
"""
import asyncio
from http.cookies import CookieError, SimpleCookie
import os
import time
from urllib.parse import quote, unquote, urljoin, urlsplit

import aiohttp
from aiohttp import web
from multidict import CIMultiDict
from yarl import URL

from services import listener_state, local_document, psutil, relay, service_config


METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
BODY_LIMIT = 8 * 1024 * 1024
REQUEST_FIELDS = {
    "accept", "accept-encoding", "accept-language", "content-type", "content-encoding",
    "if-match", "if-modified-since", "if-none-match", "if-range", "if-unmodified-since",
    "range", "user-agent", "x-csrf-token", "x-csrftoken", "x-xsrf-token", "x-requested-with",
}
RESPONSE_FIELDS = {
    "content-type", "content-encoding", "content-language", "content-disposition",
    "content-length", "content-range", "accept-ranges", "last-modified", "etag", "retry-after",
}


def entry_path(value):
    """Only same-origin paths. Do not store query strings or fragments as credentials."""
    invalid = "请输入以 / 开头的项目路径，例如 /demo/，不能含查询参数、片段或上级目录。"
    if not isinstance(value, str) or not 1 <= len(value) <= 6144:
        raise ValueError(invalid)
    try:
        decoded = unquote(value, errors="strict")
        if (len(decoded) > 512 or not value.startswith("/") or decoded.startswith("//") or not decoded.isprintable()
                or any(c in decoded for c in "\\?#%")
                or decoded.split("/")[1].lower() in {"_qitai", "__qitai_enter", "__qitai_progress", "__qitai_sync.js"}
                or any(p in {".", ".."} for p in decoded.split("/"))):
            raise ValueError(invalid)
        return quote(decoded, safe="/-._~!$&'()*+,;=:@")
    except UnicodeError:
        raise ValueError(invalid) from None


def service_preview(lib, item):
    config = item["config"]
    target = config["target"]
    reserved = {lib.port, *lib.visitor_ports, *(i["port"] for i in lib.state["items"])}
    if (type(target) is not int or target in reserved or service_config(config["url"])["target"] != target):
        raise ValueError("不可分享管理端口、项目端口或其他访客端口。")
    if psutil is None:
        raise ValueError("无法核验服务进程，请先为栖台安装 psutil。")
    return dict(files=[], size=0, managed=bool(config.get("script")), target=target, path="/")


def _listener(host, port, public=False):
    # Pin a process including creation time. Refuse ambiguous or unverifiable
    # ownership, including another listener in this instance of the hub.
    addresses = {host, "0.0.0.0" if host == "127.0.0.1" else "::"}
    try:
        listeners = [c for c in psutil.net_connections(kind="tcp")
                     if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == port]
        if public:
            # Reject ambiguous dual-stack owners and listeners also reachable
            # outside the loopback interface, including wildcard binds.
            if (not any(c.laddr.ip == host for c in listeners)
                    or any(c.laddr.ip not in ("127.0.0.1", "::1") for c in listeners)):
                return None
            pids = {c.pid for c in listeners}
        else:
            pids = {c.pid for c in listeners if c.laddr.ip in addresses}
        if len(pids) == 1 and not pids.intersection({None, 0, os.getpid()}):
            return psutil.Process(pids.pop())
    except (psutil.Error, OSError):
        pass
    return None


def public_listener(item):
    """Resolve only the owner's declared numeric loopback(s), without opening a socket."""
    config = item["config"]
    if config.get("script") or psutil is None:
        return None
    try:
        checked = service_config(config["url"])
        if checked["target"] != config["target"]:
            return None
    except (ValueError, TypeError, KeyError):
        return None
    host = urlsplit(checked["url"]).hostname
    for address in (("127.0.0.1", "::1") if host == "localhost" else (host,)):
        listener = _listener(address, checked["target"], public=True)
        if listener is not None:
            return listener
    return None


def _manager_response(headers):
    # New instances explicitly identify their control plane. Also recognize
    # the full header combination used by earlier source and desktop builds.
    return headers.get("X-Qitai-Manager") == "1" or (
        headers.get("Content-Security-Policy") == (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'; "
            "img-src 'self' blob: data:; media-src 'self' blob: data:")
        and headers.get("Referrer-Policy") == "no-referrer"
        and headers.get("X-Content-Type-Options") == "nosniff"
        and headers.get("Cache-Control") == "no-cache")


def _redirect(target, location):
    # Return a path on the guest origin, never forward an upstream
    # redirect to localhost, a different port, or an external destination.
    try:
        if not location.isprintable() or "\\" in location or location.startswith("//"):
            raise ValueError
        dest = URL(urljoin(str(target), location), encoded=True)
        if (dest.scheme == "http" and dest.host in {target.host, "localhost"}
                and dest.port == target.port and dest.user is None
                and not dest.path.startswith("//") and "\\" not in dest.path):
            return dest.raw_path_qs + ("#" + dest.raw_fragment if dest.raw_fragment else "")
    except (ValueError, UnicodeError):
        pass
    raise web.HTTPBadGateway(text="此分享不允许跳转到其他服务。")


class GuestService:
    @classmethod
    async def start(cls, owner, item, *, public=False, expected_listener=None):
        # This is called only on explicit creation/resumption by the local owner.
        meta = service_preview(owner.lib, item)
        if public and meta["managed"]:
            raise ValueError("公网体验只允许已运行的独立展示服务，请直接添加其本机端口。")
        services = owner.services
        if services is None:
            raise ValueError("未启用后端分享。")
        await services.start(item)
        try:
            config = services.upstream(item)
        except web.HTTPBadGateway:
            raise ValueError("本机服务未就绪，请检查后重新尝试。") from None
        host, port = urlsplit(config["url"]).hostname, config["target"]
        if host not in ("127.0.0.1", "::1"):
            raise ValueError("只允许本机回环地址。")
        listener = await asyncio.to_thread(_listener, host, port, public)
        if public and listener is None:
            raise ValueError("公网体验请使用仅监听 127.0.0.1 或 ::1 的独立服务，并确认端口只属于一个进程。")
        if expected_listener is not None and listener != expected_listener:
            raise ValueError("服务进程已变更，请重新预览并核对展示端口。")
        if config.get("script"):
            process = services.children.get(item["id"])
            ours, _ = await asyncio.to_thread(listener_state, process, host, port)
            if not ours or process is not services.children.get(item["id"]):
                raise ValueError("服务归属已变化，请核对后重新尝试。")
        if listener is None:
            raise ValueError("无法核验端口归属，请选择由单一项目监听的本机服务。")
        proxy = cls(services, item, config, listener, public)
        if public:
            try:
                await proxy._probe_http()
            except BaseException:
                await proxy.close()
                raise
        return proxy

    def __init__(self, services, item, config, listener, public=False):
        self.public = public
        self.services = services
        self.item = item
        self.origin = config["url"]
        self.listener = listener
        self.alive = True
        self.tasks = {}
        trace = aiohttp.TraceConfig()
        trace.on_connection_create_end.append(self._check_connection)
        trace.on_request_headers_sent.append(self._check_grant)
        trace.on_request_redirect.append(self._deny_redirect)
        self.client = aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False, trace_configs=[trace],
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=120),
        )

    async def _probe_http(self):
        # One request to the exact service approved by the owner, before
        # opening a tunnel. HTTP 405 is valid for apps without a HEAD route.
        try:
            async with self.client.head(self.origin + "/", allow_redirects=False,
                                        timeout=aiohttp.ClientTimeout(total=4)) as response:
                if _manager_response(response.headers):
                    raise ValueError("不能将栖台管理服务作为公网展示端口。")
                if not 200 <= response.status < 600:
                    raise ValueError("请提供可正常响应的本机 HTTP 网页服务。")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, web.HTTPBadGateway) as exc:
            raise ValueError("无法确认本机 HTTP 服务，请检查端口和启动状态。") from exc

    async def _deny_redirect(self, session, context, params):
        # ws_connect follows redirects by default, unlike our HTTP requests.
        raise web.HTTPBadGateway(text="访客 WebSocket 不允许重定向。")

    async def check(self):
        if not self.alive:
            return False
        try:
            config = self.services.upstream(self.item)
            listener = await asyncio.to_thread(_listener, urlsplit(self.origin).hostname,
                                               config["target"], self.public)
            if config["url"] != self.origin or listener != self.listener:
                self.alive = False
        except web.HTTPBadGateway:
            self.alive = False
        return self.alive

    async def _check_connection(self, session, context, params):
        # Before sending any HTTP bytes to a new socket, check that an unrelated
        # process hasn't taken over the port since the original user consent.
        if not await self.check():
            raise web.HTTPBadGateway(text="服务已停止或端口归属改变，请联系分享者。")

    async def _check_grant(self, session, context, params):
        # aiohttp calls this immediately before serializing HTTP/WS headers,
        # after any asynchronous connection checks, also on reused sockets.
        # The initial HEAD probe runs before any visitor task is registered.
        task = self.tasks.get(asyncio.current_task())
        if task is not None and not task[1]():
            raise web.HTTPGone()

    async def disconnect(self):
        tasks = list(self.tasks)
        for task in tasks:
            request, _ = self.tasks[task]
            if request.transport:
                request.transport.close()
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self):
        self.alive = False
        await self.disconnect()
        await self.client.close()

    async def forward(self, request, row, valid):
        if request.method not in METHODS:
            raise web.HTTPMethodNotAllowed(request.method, METHODS)
        websocket = bool(request.headers.get("Upgrade"))
        origins = request.headers.getall("Origin", [])
        require_origin = websocket or request.method not in ("GET", "HEAD")
        if (row["mode"] != ("quick" if self.public else "direct")
                or (self.public and not row["origin"].startswith("https://"))
                or ((origins or require_origin) and origins != [row["origin"]])
                or request.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin")):
            raise web.HTTPForbidden()
        if not valid():
            raise web.HTTPGone()
        if not request.raw_path.startswith("/") or request.raw_path.startswith("//"):
            raise web.HTTPBadRequest()
        if self.public:
            # The listener preserves compressed bytes. Keep the public body
            # budget meaningful even if the application decompresses requests.
            if any(value.strip().lower() != "identity"
                   for value in request.headers.getall("Content-Encoding", [])):
                raise web.HTTPUnsupportedMediaType(text="公网体验不支持压缩请求体。")
        if request.content_length and request.content_length > BODY_LIMIT:
            raise web.HTTPRequestEntityTooLarge(max_size=BODY_LIMIT, actual_size=request.content_length)
        if len(self.tasks) >= 24:
            raise web.HTTPTooManyRequests()
        current = asyncio.current_task()
        self.tasks[current] = (request, valid)
        try:
            target = URL(self.origin + request.raw_path, encoded=True)
            headers = CIMultiDict((k, v) for k, v in request.headers.items() if k.lower() in REQUEST_FIELDS)
            if "Origin" in request.headers:
                headers["Origin"] = self.origin
            # Cookies are scoped to a hostname, not a port. Isolate guest apps
            # from pairing, other invitations and earlier generations.
            prefix = ("__Host-qtapp_" if self.public else "qtapp_") + row["generation"] + "_"
            cookies = {k[len(prefix):]: v for k, v in request.cookies.items()
                       if k.startswith(prefix) and len(k) > len(prefix)}
            if cookies:
                # Re-encode values so a quoted delimiter cannot introduce
                # another cookie in an HTTP request or a WS handshake.
                try:
                    headers["Cookie"] = SimpleCookie(cookies).output(header="", sep=";").strip()
                except CookieError:
                    raise web.HTTPBadRequest() from None
            self.services.access[self.item["id"]] = time.monotonic()
            if websocket:
                return await self._websocket(request, target, headers, valid)
            if request.method == "GET" and "text/html" in request.headers.get("Accept", ""):
                headers["Accept-Encoding"] = "identity"
            body = None
            if request.can_read_body:
                read = request.clone(client_max_size=BODY_LIMIT + 1).read()
                try:
                    body = await asyncio.wait_for(read, 30) if self.public else await read
                except asyncio.TimeoutError:
                    raise web.HTTPRequestTimeout() from None
                if len(body) > BODY_LIMIT:
                    raise web.HTTPRequestEntityTooLarge(max_size=BODY_LIMIT, actual_size=len(body))
            if not valid():
                raise web.HTTPGone()
            async with self.client.request(request.method, target, data=body, headers=headers,
                                           allow_redirects=False) as upstream:
                if not valid():
                    raise web.HTTPGone()
                if self.public and _manager_response(upstream.headers):
                    raise web.HTTPBadGateway(text="不能通过访客链接访问管理服务。")
                out = CIMultiDict((k, v) for k, v in upstream.headers.items() if k.lower() in RESPONSE_FIELDS)
                if "Location" in upstream.headers:
                    out["Location"] = row["origin"] + _redirect(target, upstream.headers["Location"])
                document = await local_document(request, upstream, out, self.origin)
                if not valid():
                    raise web.HTTPGone()
                response = web.StreamResponse(status=upstream.status, headers=out)
                for name, cookie in upstream.cookies.items():
                    path = "/" if self.public else cookie["path"] or "/"
                    response.set_cookie(prefix + name, cookie.value, path=path,
                                        max_age=cookie["max-age"] or None, expires=cookie["expires"] or None,
                                        httponly=True, secure=self.public or bool(cookie["secure"]),
                                        samesite="Strict")
                await response.prepare(request)
                if document is not None:
                    if not valid():
                        raise asyncio.CancelledError()
                    await response.write_eof(document)
                    return response
                async for chunk in upstream.content.iter_chunked(65536):
                    if not valid():
                        raise asyncio.CancelledError()
                    await response.write(chunk)
                await response.write_eof()
                return response
        except asyncio.CancelledError:
            if request.transport:
                request.transport.close()
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            raise web.HTTPBadGateway(text="项目服务未响应，请联系分享者。") from exc
        finally:
            self.tasks.pop(current, None)

    async def _websocket(self, request, target, headers, valid):
        if request.method != "GET":
            raise web.HTTPBadRequest()
        protocols = [p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip()]
        if self.public and (request.can_read_body
                            or not web.WebSocketResponse(protocols=protocols).can_prepare(request).ok):
            raise web.HTTPBadRequest()
        async with self.client.ws_connect(target, headers=headers, protocols=protocols, max_msg_size=BODY_LIMIT) as peer:
            if not valid():
                raise web.HTTPGone()
            socket = web.WebSocketResponse(protocols=[peer.protocol] if peer.protocol else (), max_msg_size=BODY_LIMIT)
            await socket.prepare(request)

            async def authorized(source):
                async for message in source:
                    if not valid():
                        return
                    yield message

            tasks = [asyncio.create_task(relay(authorized(a), b)) for a, b in ((socket, peer), (peer, socket))]
            try:
                while valid():
                    done, _ = await asyncio.wait(tasks, timeout=.5, return_when=asyncio.FIRST_COMPLETED)
                    if done:
                        break
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await socket.close(code=1001, drain=False)
            return socket
