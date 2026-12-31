"""Local launcher and optional paired phone access. Run with python server.py."""
import argparse
import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import re
import time

import aiohttp
from aiohttp import web

import desktop
from imports import import_file
from offline import OfflineSource
from network import addresses
from mobile import AndroidUpdates
from library import Library, clean, describe, validated_roots
from manifest import load_manifest
from services import Services, proxy
from static_apps import serve_static, _locate, _OPTIONAL_TYPES
from visitors import Visitors

from maintenance import Maintenance
from operations import Operations
from quality import Quality
from smart import Smart

from discovery import Discovery
from migration import Migration
from progress import Progress
from distribution import Distribution, TailAccess

from inbox import Inbox
from messages import Messages
from sharing.center import ShareCenter
from releases import web_asset
from welcome import add_demo
from feedback import Feedback

VERSION = "2.7.0"
MANAGER_STOPPING = web.AppKey("qitai.manager_stopping", asyncio.Event)
DESKTOP_JS = ("desktop.js", "smart.js", "operations.js", "quality.js", "migration.js", "guide.js", "inbox-admin.js", "exchange.js")
DESKTOP_CSS = ("desktop.css", "exchange.css", "welcome25.css", "diagnostics25.css")
DESKTOP_ASSETS = {*DESKTOP_JS, *DESKTOP_CSS}
ROOT = Path(__file__).resolve().parent
LOOP = "127.0.0.1"
ASSETS = {"index.html", "app.js", "style.css", "icon.svg", "vendor/qr.js",
          "harbor.svg", "music.svg", "manifest.webmanifest", "apple.png"}


def fingerprint(value):
    return hashlib.sha256(value.encode()).hexdigest()


def check_host(request, address, port):
    allowed = {f"{address}:{port}"}
    if address == LOOP:
        allowed.add(f"localhost:{port}")
    if request.host not in allowed or (address == LOOP and request.remote != LOOP):
        raise web.HTTPForbidden()
    origin = request.headers.get("Origin")
    if origin and origin != "http://" + request.host:
        raise web.HTTPForbidden()


async def guard_headers(request, response):
    response.headers["X-Qitai-Manager"] = "1"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'; "
        "img-src 'self' blob: data:; media-src 'self' blob: data:")
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store" if request.path.startswith(("/api/", "/android/")) else "no-cache"


async def bind(app, ip, port, *, ssl_context=None):
    # Give WebView time to consume the entire JSON body on an active connection.
    # Retire idle sockets between sessions instead of forcing a close on every POST.
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1, keepalive_timeout=15, auto_decompress=False)
    await runner.setup()
    try:
        await web.TCPSite(runner, ip, port, ssl_context=ssl_context).start()
    except Exception:
        await runner.cleanup()
        raise
    return runner


class Hub:
    def __init__(self, data=desktop.DATA, base=None, port=8787):
        self.lib = Library(data, base, port)
        self.state = self.lib.state
        self.port = port
        self.processes = Services(data)
        self.mobile = AndroidUpdates(data, ROOT / "web")
        self.offline = OfflineSource(self.lib.profiles)
        self.visitors = Visitors(self.lib, addresses, bind, services=self.processes)
        self.discovery = Discovery()
        self.snapshot_lock = asyncio.Lock()
        self.transfers = asyncio.Semaphore(3)
        self.stop = asyncio.Event()
        self.sites = {}
        self.managers = {}
        self.invite = None
        self.grants = {}
        self.tickets = {}
        self.lock = asyncio.Lock()
        self.client = None
        self.failure = ""
        self.smart = Smart(self)
        self.ops = Operations(self)
        self.quality = Quality(self)
        self.maintenance = Maintenance(self)
        self.progress = Progress(self)
        self.migration = Migration(self)
        self.distribution = Distribution(self, VERSION, addresses)
        self.tail = TailAccess(self, addresses)
        self.inbox = Inbox(self)
        self.feedback = Feedback(self)
        self.messages = Messages(self)
        self.sharing = ShareCenter(self, addresses)

    async def start(self):
        self.managers[LOOP] = await self.manager(LOOP)
        self.client = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                                            timeout=aiohttp.ClientTimeout(total=None, sock_connect=5))
        await self.visitors.start()
        await self.ops.start()
        if not desktop.BUNDLED:
            await self.quality.start()
        else:
            # The installed Windows snapshot is the only publishable UI in packaged mode.
            # Refresh on desktop upgrade, never open developer endpoints or overwrite source builds.
            try:
                await asyncio.to_thread(self.mobile.releases.refresh_installed, VERSION)
            except (OSError, ValueError):
                self.failure = "手机界面签名或存储异常，请检查升级备份。"

        if self.state["address"]:
            try:
                await self.share(self.state["address"])
            except (OSError, ValueError):
                self.failure = "之前的网络不可用，请重新选择手机连接地址。"

        await self.tail.start()
        await self.inbox.start()
        await self.messages.start()
        await self.sharing.start()
        self.feedback.start()

    async def close(self):
        await self.feedback.close()
        await self.sharing.close()
        await self.messages.close()
        await self.inbox.close()
        await self.tail.close()
        self.discovery.close()
        await self.quality.close()
        await self.ops.close()
        await self.visitors.close()
        for runner in list(self.managers.values()) + list(self.sites.values()):
            await runner.cleanup()
        for key in list(self.processes.children):
            await self.processes.stop(key)
        if self.client:
            await self.client.close()

    async def manager(self, ip):
        async def handle(request):
            check_host(request, ip, self.port)
            if request.path == "/health":
                return web.json_response({"app": "qitai"})
            if ip != LOOP and request.path.startswith("/android/"):
                if request.path.startswith("/android/update/"):
                    return self.mobile.personal_download(request, ip, self.device)
                if ip != self.state["address"] and request.path != "/android/Qitai-Universal.apk":
                    raise web.HTTPForbidden()
                return self.mobile.install(request, self.invite)
            if request.path.startswith("/feedback-admin/"):
                if ip != LOOP or not self.feedback.enabled or request.method not in ("GET", "HEAD"):
                    raise web.HTTPNotFound()
                name = request.path[len("/feedback-admin/"):] or "index.html"
                if name not in ("index.html", "dashboard.css", "dashboard.js"):
                    raise web.HTTPNotFound()
                return web.FileResponse(ROOT / "web" / "feedback-admin" / name)
            if not request.path.startswith("/api/"):
                name = request.path[1:] or "index.html"
                if ip == LOOP and name == "index.html":
                    page = (ROOT / "web/index.html").read_text("utf-8")
                    extra = "".join(f'<link rel="stylesheet" href="/{css}">' for css in DESKTOP_CSS) + "".join(
                        f'<script src="/{file}" defer></script>' for file in DESKTOP_JS if file != "quality.js" or not desktop.BUNDLED)
                    return web.Response(text=page.replace("</head>", extra + "</head>"), content_type="text/html")
                if not (name in ASSETS or ip == LOOP and name in DESKTOP_ASSETS) or not (ROOT / "web" / name).is_file():
                    raise web.HTTPNotFound()
                if name in ("app.js", "style.css"):
                    asset = await asyncio.to_thread(web_asset, ROOT / "web", name)
                    return web.Response(body=asset, content_type="application/javascript" if name == "app.js" else "text/css")
                return web.FileResponse(ROOT / "web" / name)
            upload = request.path in ("/api/import", "/api/sharing/upload")
            mime = "application/octet-stream" if upload else "application/json"
            if request.method != "POST" or request.headers.get("X-Qitai") != "1" or request.content_type != mime:
                raise web.HTTPForbidden()
            try:
                if request.path in ("/api/inbox/push", "/api/inbox/send", "/api/inbox/schedule"):
                    request = request.clone(client_max_size=524288)
                if request.path.startswith("/api/sharing/"):
                    if ip != LOOP:
                        raise web.HTTPForbidden()
                    if request.path == "/api/sharing/upload":
                        return web.json_response(await self.sharing.upload(request))
                    request = request.clone(client_max_size=4*1024*1024)
                data = {} if upload else await request.json()
                if not isinstance(data, dict):
                    raise ValueError("请求格式无效。")
                result = await self.api(request, ip, request.path[5:], data)
                if isinstance(result, web.StreamResponse):
                    return result
                return web.json_response(result or {})
            except (ValueError, TypeError, KeyError, OSError) as exc:
                if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError):
                    message = str(exc)
                elif isinstance(exc, OSError):
                    message = "操作失败，请检查地址、端口和文件访问权限。"
                    logging.exception("OS error")
                else:
                    message = "请求格式无效。"
                return web.json_response({"error": message}, status=400)

        async def stop_watches(application):
            # Release only this listener's long polls before the short HTTP
            # shutdown timeout. The same device may be using another route.
            application[MANAGER_STOPPING].set()

        app = web.Application(client_max_size=32768)
        app[MANAGER_STOPPING] = asyncio.Event()
        app.on_shutdown.append(stop_watches)
        app.on_response_prepare.append(guard_headers)
        app.router.add_route("*", "/{path:.*}", handle)
        return await bind(app, ip, self.port)

    def device(self, digest):
        return next((d for d in self.state["devices"] if d["digest"] == digest and d["expires"] > time.time()), None)

    def pair(self, data, request):
        invite = self.invite
        if not invite or invite["expires"] <= time.time() or invite["attempts"] <= 0:
            raise ValueError("配对码已失效，请在电脑上重新生成。")
        code = data.get("code", "")
        invite["attempts"] -= 1
        if not isinstance(code, str) or not code.isascii() or not any(
                secrets.compare_digest(code, invite[k]) for k in ("token", "code")):
            raise ValueError("配对码不正确。")
        self.invite = None
        agent = request.headers.get("User-Agent", "")
        name = next((s for s in ("iPhone", "iPad", "Android", "Windows", "Macintosh") if s in agent), "移动设备")
        secret = secrets.token_urlsafe(32)
        self.state["devices"] = [d for d in self.state["devices"] if self.device(d["digest"])]
        self.state["devices"].append(dict(id=secrets.token_hex(8), name=name, since=int(time.time()),
                                          digest=fingerprint(secret), expires=int(time.time()) + 180 * 86400))
        self.lib.save()
        return {"token": secret}

    async def unmount(self, key=None, ip=None):
        for addr, item_id in list(self.sites):
            if (key is None or key == item_id) and (not ip or ip == addr):
                await self.sites.pop((addr, item_id)).cleanup()
        for table in (self.grants, self.tickets):
            for grant, row in list(table.items()):
                if (not key or row[0] == key) and (not ip or row[1] == ip):
                    del table[grant]

    async def share(self, ip):
        if ip:
            if ip not in {a["ip"] for a in await asyncio.to_thread(addresses)}:
                raise ValueError("请选择当前电脑可用的局域网或组网地址。")
            if ip not in self.managers:
                self.managers[ip] = await self.manager(ip)
        if not ip or ip != self.state["address"]:
            await self.tail.reset(keep=ip)
        for addr in list(self.managers):
            if addr not in (ip, LOOP, self.tail.active):
                await self.managers.pop(addr).cleanup()
                await self.unmount(ip=addr)
        await self.discovery.bind(ip, self.port)
        self.state["address"] = ip
        self.failure = ""
        self.invite = None
        self.lib.save()

    async def mount(self, ip, item):
        key, port = item["id"], item["port"]

        async def deliver(request):
            check_host(request, ip, port)
            try:
                current = self.lib.find(key, ip == LOOP)
            except ValueError:
                raise web.HTTPNotFound() from None
            if ip != LOOP:
                name = "qitai_" + key
                if request.path == "/__qitai_enter":
                    grant = self.tickets.pop(request.query.get("ticket", ""), None)
                    if grant and grant[:2] == (key, ip) and grant[3] > time.time() and self.device(grant[2]):
                        token = secrets.token_urlsafe(24)
                        self.grants[token] = (key, ip, grant[2], time.time() + 12 * 3600)
                        redirect = web.HTTPFound("/", headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
                        redirect.set_cookie(name, token, httponly=True, samesite="Lax", max_age=43200)
                        raise redirect
                grant = self.grants.get(request.cookies.get(name))
                if not grant or grant[:2] != (key, ip) or grant[3] < time.time() or not self.device(grant[2]):
                    return web.Response(status=401, content_type="text/html", headers={"Cache-Control": "no-store"},
                                        text=f'<meta charset=utf-8><meta name=viewport content="width=device-width">'
                                             f'<p>请从 <a href="http://{ip}:{self.port}/">栖台</a> 重新打开此项目。</p>')
            if current["kind"] == "static":
                if request.path == "/__qitai_progress":
                    return await self.progress.serve(request, current, ip, "" if ip == LOOP else grant[2])
                if request.path == "/__qitai_sync.js" and request.method in ("GET", "HEAD"):
                    return web.FileResponse(ROOT / "web/qitai-sync.js", headers={
                        "Content-Type": "application/javascript", "Cache-Control": "no-cache"})
                return await self.static(request, ip, current["config"], "" if ip == LOOP else grant[2])
            return await proxy(request, self.processes.upstream(current), self.client, key)

        if (ip, key) not in self.sites:
            app = web.Application()
            app.router.add_route("*", "/{path:.*}", deliver)
            self.sites[ip, key] = await bind(app, ip, port)

    async def static(self, request, ip, config, digest):
        """Apply optional local rules without changing the project on disk."""
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPMethodNotAllowed(request.method, ("GET", "HEAD"))
        site = self.lib.profiles.site(config)
        if config.get("restricted") and "allow" not in site:
            raise web.HTTPNotFound()
        target = site.get("links", {}).get(request.path)
        if target:
            for item in self.state["items"]:
                if (item["kind"] == "static" and Path(item["config"]["path"]) == Path(target)
                        and (ip == LOOP or item["shared"])):
                    dest = await self.open(ip, item, digest)
                    raise web.HTTPFound(dest["url"], headers={"Cache-Control": "no-store"})
            raise web.HTTPNotFound(text="相关项目未添加或未共享，请返回栖台。")
        if "allow" in site:
            config = dict(config, allow=site["allow"])
        mobile = site.get("mobile", {})
        if ip != LOOP and mobile:
            try:
                resource = await asyncio.to_thread(_locate, request.path, config)
                script = mobile.get(resource.relative_to(config["root"]).as_posix())
                if script:
                    content, mime = await asyncio.to_thread(self.lib.profiles.adapt, resource, script)
                    return web.Response(body=content, content_type=mime, charset="utf-8",
                                        headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})
            except (OSError, ValueError, RuntimeError):
                raise web.HTTPNotFound() from None
        return await serve_static(request, config)

    async def open(self, ip, item, digest):
        config, key = item["config"], item["id"]
        local = ip == LOOP
        direct = item["kind"] == "link" or (local and item["kind"] == "service")
        if item["kind"] == "service":
            await self.processes.start(item)
        if item["kind"] == "static" and not Path(config["path"]).is_file():
            raise ValueError("找不到项目入口，请在电脑上编辑路径。")
        if direct:
            url = config["url"]
            if item["kind"] == "service" and config.get("script") and url.startswith("http://localhost:"):
                # Preserve the user's localhost origin, even for an existing web storage
                # database. Don't allow a browser's other loopback family to open a stranger.
                from services import listening, listener_state
                route = self.processes.upstream(item)["url"]
                other = "::1" if "127.0.0.1" in route else "127.0.0.1"
                if await listening(config["target"], other):
                    ours, _ = await asyncio.to_thread(listener_state, self.processes.children.get(key),
                                                      other, config["target"])
                    if not ours:
                        raise ValueError("此端口的 IPv4 和 IPv6 指向不同进程，请核对原地址。")
        else:
            url = f'http://{"localhost" if local else ip}:{item["port"]}/'
            try:
                await self.mount(ip, item)
            except OSError as exc:
                if (not local or not self.lib.profiles.site(config).get("reuseIfIdentical")
                        or not await self.same_entry(config, item["port"])):
                    raise ValueError(f'端口 {item["port"]} 被占用。请编辑项目更换项目端口，或先关闭占用它的服务。') from exc
            if not local:
                for cache in (self.tickets, self.grants):
                    for token, row in list(cache.items()):
                        if row[3] < time.time():
                            del cache[token]
                ticket = secrets.token_urlsafe(24)
                self.tickets[ticket] = (key, ip, digest, time.time() + 45)
                url += f'__qitai_enter?ticket={ticket}&project={key}&kind={item["kind"]}'
        self.lib.opened(item)
        return {"url": url}

    async def same_entry(self, config, port):
        try:
            async with self.client.get(f"http://127.0.0.1:{port}/", allow_redirects=False,
                                       timeout=aiohttp.ClientTimeout(total=2), headers={"Accept-Encoding": "identity"}) as res:
                page = Path(config["path"]).read_bytes()
                return (res.status == 200 and res.content_length == len(page)
                        and await res.content.readexactly(len(page)) == page)
        except (OSError, aiohttp.ClientError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            return False

    def routes(self, ip):
        """Only describe this paired manager's configured listeners, never the host NIC inventory."""
        if ip == LOOP or ip not in self.managers:
            return []
        import ipaddress
        result = []
        for addr in dict.fromkeys((self.state["address"], self.tail.active)):
            if not addr or addr == LOOP or addr not in self.managers:
                continue
            remote = addr == self.tail.active or ipaddress.ip_address(addr) in ipaddress.ip_network("100.64.0.0/10")
            result.append(dict(address=f"{addr}:{self.port}", tail=remote))
        return result

    def overview(self, local):
        result = dict(local=local, inbox=True, version=VERSION, items=[describe(it, local, self.processes.owned(it["id"]))
                          for it in self.state["items"] if local or it["shared"]])
        if local:
            address = self.state["address"]
            result.update(feedbackAdmin=self.feedback.enabled, sharing=True, extraAddress=self.tail.active, bundled=desktop.BUNDLED, universalApk=self.mobile.universal.is_file(), address=address if address in self.managers else "", port=self.port,
                          devices=[{k: d[k] for k in ("name", "id", "since")} for d in self.state["devices"]
                                   if d["expires"] > time.time()], failure=self.failure,
                          startup=desktop.autostart_enabled(), canAutostart=os.name == "nt", roots=self.state["roots"],
                          assetTypes=[ext[1:] for ext in _OPTIONAL_TYPES],
                          base=next(iter(self.state["roots"]), ""))
            # A downloaded project stays in this recipient's sandbox. Never make it
            # a shared service, a paired device project or a new filesystem root.
            try:
                result["imports"] = self.sharing.reader.library()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
                result["imports"] = []
            for device in result["devices"]:
                if device["id"] in self.mobile.versions:
                    device["version"], device["seen"] = self.mobile.versions[device["id"]]
                    if device["id"] in self.mobile.clients:
                        device["client"], device["clientVersion"] = self.mobile.clients[device["id"]]
        return result

    async def download(self, request, ip, digest, action, data):
        """Serve one approved project to a paired device. No local file paths on the wire."""
        key = data.get("id")
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{16}", key):
            raise ValueError("项目编号无效。")
        item = self.lib.find(key, False)
        if item["kind"] != "static" or Path(item["config"]["path"]).suffix.lower() == ".pdf":
            raise ValueError("此项目暂不支持离线下载。")

        def authorized():
            if ip not in self.managers or not self.device(digest):
                return False
            try:
                return self.lib.find(key, False) is item
            except ValueError:
                return False

        if action == "offline/manifest":
            nonce = data.get("nonce")
            if not isinstance(nonce, str) or not re.fullmatch("[a-f0-9]{32}", nonce):
                raise ValueError("离线请求已失效。")
            async with self.snapshot_lock:
                if not authorized():
                    raise web.HTTPForbidden()
                shared = [it for it in self.state["items"] if it["shared"]]
                manifest = await asyncio.to_thread(self.offline.manifest, item, nonce, shared)
                if not authorized():
                    raise web.HTTPForbidden()
                async with self.mobile.writer:
                    envelope = await asyncio.to_thread(self.mobile.releases.sign_offline, manifest)
                if not authorized():
                    raise web.HTTPForbidden()
                self.maintenance.seen(self.device(digest), "manifest-served", data)
                return envelope
        if action != "offline/file":
            raise web.HTTPNotFound()
        path = data.get("path")
        sha = data.get("sha256")
        if not isinstance(path, str) or not path or not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
            raise ValueError("离线文件信息无效。")
        async with self.transfers:
            if not authorized():
                raise web.HTTPForbidden()
            length, stream = await asyncio.to_thread(self.offline.stream, item, path, sha)
            with stream:
                if not authorized():
                    raise web.HTTPForbidden()
                response = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
                response.content_length = length
                await response.prepare(request)
                remaining = length
                while remaining:
                    chunk = await asyncio.to_thread(stream.read, min(remaining, 256 * 1024))
                    if not chunk or not authorized():
                        response.force_close()
                        if request.transport:
                            request.transport.close()
                        return response
                    await response.write(chunk)
                    remaining -= len(chunk)
                await response.write_eof()
                return response

    async def api(self, request, ip, action, data):
        local = ip == LOOP
        digest = fingerprint(request.headers.get("X-Device", ""))
        if action.startswith(("experience/", "feedback/")):
            if not local:
                raise web.HTTPForbidden()
            return await self.feedback.handle(action, data)
        if action == "inbox/push":
            return await self.inbox.push(request, data, local)
        if not local and action == "mobile/probe":
            async with self.mobile.writer:
                return await asyncio.to_thread(self.mobile.releases.prove_identity, data.get("nonce"),
                                               f"http://{ip}:{self.port}")
        if not local and action in ("pair", "mobile/identity") and ip != self.state["address"]:
            raise web.HTTPForbidden()
        if not local and action == "mobile/identity":
            return await self.mobile.identity(data, self.invite)
        if not local and action == "pair":
            return self.pair(data, request)
        if not local and not self.device(digest):
            raise web.HTTPUnauthorized()
        if not local:
            self.maintenance.seen(self.device(digest), "activity", {})
            if action == "mobile/routes":
                return {"routes": self.routes(ip)}
            if action == "mobile/check-update":
                return await self.distribution.phone(ip)
        if action.startswith("sharing/"):
            if not local:
                raise web.HTTPForbidden()
            return await self.sharing.handle(action, data)
        if action.startswith("inbox/"):
            return await self.inbox.handle(action, data, local)
        if action.startswith(("brief/", "center/")):
            if not local and action != "brief/mark":
                raise web.HTTPForbidden()
            return await self.messages.handle(action, data, local)
        if action == "mobile/personal-update":
            if local or ip not in self.managers:
                raise web.HTTPForbidden()
            return self.mobile.personal_ticket(ip, digest)
        if action == "state":
            result = self.overview(local)
            if not local:
                result["routes"] = self.routes(ip)
                result["phoneVisitors"] = True
                if self.tail.active:
                    other = self.state["address"] if ip == self.tail.active else self.tail.active
                    if other and other in self.managers:
                        result["alternate"] = {"address": f"{other}:{self.port}", "tail": other == self.tail.active}
                if self.mobile.apk.is_file():
                    result["personalApk"] = True
            return result
        if desktop.BUNDLED and (action.startswith("quality/") or action in ("mobile/publish", "mobile/rollback")):
            raise web.HTTPForbidden()
        extension = {"smart": self.smart, "ops": self.ops, "quality": self.quality, "health": self.maintenance,
                     "migration": self.migration, "progress": self.progress, "distribution": self.distribution}
        module, _, command = action.partition("/")
        if module in extension:
            if not local:
                raise web.HTTPForbidden()
            if not command:
                raise web.HTTPNotFound()
            return await extension[module].handle(action, data)
        if action.startswith("visitor/phone-"):
            if local or ip not in self.managers:
                raise web.HTTPForbidden()
            if self.visitors.problem:
                raise ValueError(self.visitors.problem)
            return await self.visitors.phones.handle(action[14:], data, self.device(digest), ip)
        if action.startswith("visitor/"):
            if not local:
                raise web.HTTPForbidden()
            return await self.visitors.api(action[8:], data)
        if action.startswith("offline/"):
            if local:
                raise web.HTTPForbidden()
            return await self.download(request, ip, digest, action, data)
        if action.startswith("mobile/"):
            if local:
                if action == "mobile/publish":
                    await self.quality.check_release(data)
                return await self.mobile.admin(action, data)
            if action not in ("mobile/watch", "mobile/package"):
                raise web.HTTPForbidden()
            return await self.mobile.receive(
                action, data, lambda: self.device(digest) if ip in self.managers else None,
                stopping=request.app[MANAGER_STOPPING])
        if action == "import":
            path, name = await import_file(request, self.lib.path.parent / "imports", request.query.get("name", ""))
            try:
                async with self.lock:
                    if not local and (not self.device(digest) or ip not in self.managers):
                        raise web.HTTPUnauthorized()
                    item = self.lib.build(dict(kind="static", path=str(path), name=name,
                                               group="导入", icon="book", color="blue"), True)
                    item["imported"] = True
                    self.lib.replace(item)
                    return {"item": describe(item, local)}
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        if local and action == "network":
            return {"addresses": await asyncio.to_thread(addresses)}
        if local and action == "pick":
            if data.get("kind") not in ("folder", "file", "script", "root", "manifest", "drop", "backup"):
                raise ValueError("请选择文件类型。")
            return {"path": await asyncio.to_thread(desktop.pick_path, data["kind"])}
        if local and action == "discover":
            return {"items": await asyncio.to_thread(self.lib.suggestions)}
        if local and action == "manifest":
            raw = clean(data, "path", 4096).strip('"')
            path = Path(raw)
            if (not path.is_absolute() or raw.startswith(("//", "\\\\"))
                    or any(p.lower() == ".state" for p in path.parts)):
                raise ValueError("请选择本机项目中的 qitai.json。")
            return {"item": await asyncio.to_thread(load_manifest, path)}
        async with self.lock:
            if not local and (not self.device(digest) or ip not in self.managers):
                raise web.HTTPUnauthorized()
            if local and action == "roots":
                roots = await asyncio.to_thread(validated_roots, data.get("roots"), self.state["roots"])
                self.state["roots"] = roots
                self.lib.save()
                return {"roots": roots}
            if action == "welcome/demo":
                if not local:
                    raise web.HTTPForbidden()
                return add_demo(self.lib)
            if action == "save":
                old = self.lib.find(data["id"], local) if data.get("id") else None
                if old and old["id"] in self.processes.installing:
                    raise ValueError("正在安装依赖，请等待完成后再修改此项目。")
                item = self.lib.build(data, local, old)
                if old and any(item[k] != old[k] for k in ("config", "shared", "port")):
                    await self.visitors.phones.forget(project=old["id"])
                    await self.unmount(old["id"])
                    if item["config"] != old["config"]:
                        self.progress.disable(old["id"])
                        await self.visitors.invalidate(old["id"])
                        await self.processes.stop(old["id"])
                        self.state.get('servicePolicies', {}).pop(old['id'], None)
                self.lib.replace(item)
                return {"item": describe(item, local)}
            if action in ("open", "pin", "remove", "stop"):
                item = self.lib.find(data["id"], local)
                if action == "open":
                    return await self.open(ip, item, digest)
                if action == "pin":
                    item["pin"] = data.get("pin") is True
                    item["priority"] = int(time.time() * 1000) if item["pin"] else 0
                elif action == "remove":
                    if item["id"] in self.processes.installing:
                        raise ValueError("正在安装依赖，请等待完成后再移除项目。")
                    self.state.get("servicePolicies", {}).pop(item["id"], None)
                    await self.visitors.phones.forget(project=item["id"])
                    await self.visitors.invalidate(item["id"])
                    await self.unmount(item["id"])
                    await self.processes.stop(item["id"])
                    if item.get("imported"):
                        stored = Path(item["config"]["path"])
                        if stored.parent == self.lib.path.parent / "imports":
                            stored.unlink(missing_ok=True)
                    self.progress.disable(item["id"])
                    self.state["items"].remove(item)
                elif action == "stop":
                    await self.visitors.pause(item["id"])
                    await self.processes.stop(item["id"])
                self.lib.save()
                return {}
            if action == "forget" and not local:
                data = self.device(digest)
                action = "revoke"
            elif not local:
                raise web.HTTPForbidden()
            if action == "share":
                await self.share(data["ip"])
            elif action == "invite" and self.state["address"] in self.managers:
                if (data.get("reuse") is True and self.invite and self.invite["expires"] > time.time()
                        and self.invite["attempts"] > 0):
                    return self.invite
                self.invite = dict(code=f"{secrets.randbelow(10**8):08}", token=secrets.token_urlsafe(20),
                                   attempts=8, expires=int(time.time()) + 300)
                return self.invite
            elif action == "revoke":
                await self.visitors.phones.forget(device=data["id"])
                self.state["devices"] = [d for d in self.state["devices"] if d["id"] != data["id"]]
                self.lib.save()
                # Close existing streams and WebSockets as well as rejecting future requests.
                for bound in list(self.managers):
                    if bound != LOOP:
                        await self.unmount(ip=bound)
            elif action == "startup":
                desktop.set_autostart(data.get("enabled") is True)
            elif action == "quit":
                asyncio.get_running_loop().call_later(.35, self.stop.set)
            else:
                raise web.HTTPNotFound()


async def run(port):
    hub = Hub(port=port)
    try:
        await hub.start()
        print(f"Qitai   http://localhost:{port}/", flush=True)
        await hub.stop.wait()
    finally:
        await hub.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8787)
    try:
        asyncio.run(run(parser.parse_args().port))
    except KeyboardInterrupt:
        pass
