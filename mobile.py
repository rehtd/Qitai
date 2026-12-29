"""Android installation and authenticated long-poll update delivery."""
import asyncio
import html
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

from aiohttp import web
from manifest import regular
from releases import Releases
from static_apps import _ExactFileResponse

ROOT = Path(__file__).resolve().parent
APK = ROOT / "dist" / "Qitai.apk"


class AndroidUpdates:
    def __init__(self, folder, web_dir, apk=APK):
        self.releases = Releases(folder, web_dir)
        self.apk = apk
        self.universal = ROOT / "dist" / "Qitai-Universal.apk"
        self.published = asyncio.Event()
        self.writer = asyncio.Lock()
        self.versions = {}
        self.clients = {}
        self._personal_downloads = {}

    async def admin(self, action, data):
        async with self.writer:
            if action == "mobile/status":
                status = await asyncio.to_thread(self.releases.status)
            elif action == "mobile/publish":
                notes = data.get("notes", "")
                if not isinstance(notes, str) or len(notes) > 500:
                    raise ValueError("更新说明最多 500 字。")
                status = await asyncio.to_thread(self.releases.publish, notes.strip())
            elif action == "mobile/rollback":
                status = await asyncio.to_thread(self.releases.rollback)
            else:
                raise web.HTTPNotFound()
            if action != "mobile/status":
                self.published.set()
                self.published = asyncio.Event()
            personal, universal = self.apk.is_file(), self.universal.is_file()
            fingerprint = await asyncio.to_thread(self.releases.identity_fingerprint)
            return dict(status, apk=personal or universal, personal=personal, universal=universal,
                        fingerprint=fingerprint)

    async def identity(self, data, invite):
        # Pre-pair endpoint is available only while the owner has an open invitation.
        async with self.writer:
            if not invite or invite["expires"] <= time.time() or invite["attempts"] <= 0:
                raise web.HTTPGone(text="配对已过期，请在电脑端重新生成配对码。")
            return await asyncio.to_thread(self.releases.prove_identity, data.get("nonce"))

    async def receive(self, action, data, valid, *, stopping=None):
        if not valid():
            raise web.HTTPUnauthorized()
        if action == "mobile/package":
            version = data.get("version")
            if type(version) is not int or version < 1:
                raise ValueError("版本号无效。")
            async with self.writer:
                body = await asyncio.to_thread(self.releases.bundle, version)
            if not valid():
                raise web.HTTPUnauthorized()
            return web.Response(body=body, content_type="application/zip")
        if action != "mobile/watch":
            raise web.HTTPNotFound()
        current = data.get("version")
        active = data.get("active")
        if type(current) is not int or current < 0 or type(active) is not int or not 0 <= active <= current:
            raise ValueError("请检查 App 的版本号。")
        device = valid()
        if data.get("universal") is not True:
            self.versions[device["id"]] = (active, int(time.time()))
            app_version = data.get("appVersion", "")
            if (data.get("client") in ("unified", "legacy") and isinstance(app_version, str)
                    and re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", app_version)):
                self.clients[device["id"]] = (data["client"], app_version)
            else:
                self.clients.pop(device["id"], None)
        async with self.writer:
            event = self.published
            latest = await asyncio.to_thread(self.releases.latest_version)
        if current >= latest:
            if data.get("wait") is not True:
                return web.Response(status=204)
            waits = [asyncio.create_task(event.wait())]
            if stopping is not None:
                waits.append(asyncio.create_task(stopping.wait()))
            try:
                await asyncio.wait(waits, timeout=24, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in waits:
                    task.cancel()
                await asyncio.gather(*waits, return_exceptions=True)
            if stopping is not None and stopping.is_set():
                # A network change is not a revocation. Deliver no payload.
                return web.Response(status=204)
            if not valid():
                raise web.HTTPUnauthorized()
            if not event.is_set():
                return web.Response(status=204)
        if not valid():
            raise web.HTTPUnauthorized()
        async with self.writer:
            return await asyncio.to_thread(self.releases.envelope)

    def _personal_build(self):
        """Bind a resumable download to one on-disk APK, including across rebuilds."""
        try:
            if not regular(self.apk) or self.apk.resolve(strict=True) != self.apk.absolute():
                return None
            info = self.apk.stat()
            if info.st_size:
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
        except (OSError, RuntimeError):
            pass
        return None

    def personal_ticket(self, ip, digest):
        """Issue an independent, short-lived browser link after device authorization."""
        build = self._personal_build()
        if build is None:
            raise ValueError("原电脑暂未提供升级助手。请保留旧应用，核对原签名和安装包。")
        now = int(time.time())
        tickets = self._personal_downloads
        for code, row in list(tickets.items()):
            if row[0] <= now:
                del tickets[code]
        if len(tickets) >= 64:
            del tickets[next(iter(tickets))]
        code = secrets.token_urlsafe(32)
        expires = now + 300
        tickets[code] = (expires, ip, digest, build)
        return {"path": f"/android/update/{code}/Qitai.apk", "expires": expires}

    def personal_download(self, request, ip, device):
        """Browsers retry with HEAD and Range. Recheck the paired device on every request."""
        match = re.fullmatch(r"/android/update/([A-Za-z0-9_-]{43})/Qitai\.apk", request.path)
        if request.method not in ("GET", "HEAD") or not match:
            raise web.HTTPNotFound()
        row = self._personal_downloads.get(match[1])
        if (not row or row[0] <= time.time() or row[1] != ip or not device(row[2])
                or row[3] != self._personal_build()):
            raise web.HTTPGone(text="下载链接已失效，请在原专属版 App 中重新获取。")
        return _ExactFileResponse(self.apk, headers={
            "Content-Type": "application/vnd.android.package-archive",
            "Content-Disposition": 'attachment; filename="Qitai.apk"',
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer"})

    def install(self, request, invite):
        """A short-lived link in the desktop's QR. Never expose the signing keys."""
        if request.path == "/android/Qitai-Universal.apk":
            if request.method not in ("GET", "HEAD") or not self.universal.is_file():
                raise web.HTTPNotFound()
            return web.FileResponse(self.universal, headers={
                "Content-Type": "application/vnd.android.package-archive",
                "Content-Disposition": 'attachment; filename="Qitai-Universal.apk"'})
        parts = request.path.split("/")
        if (not invite or len(parts) not in (3, 4) or not parts[2].isascii()
                or not secrets.compare_digest(parts[2], invite["token"])
                or invite["expires"] <= time.time() or invite["attempts"] <= 0):
            if len(parts) == 4 and parts[3] == "universal" and self.universal.is_file():
                raise web.HTTPGone(content_type="text/html", text=(
                    '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>栖台 · 配对已过期</title><link rel="stylesheet" href="/style.css">'
                    '<div class="gate install"><div><h1>配对已过期</h1>'
                    '<p>仍可下载栖台。需要配对时，请在电脑「连接手机」中重新生成配对码。原专属版请先从旧应用迁移。</p>'
                    '<a class="primary" href="/android/Qitai-Universal.apk">下载栖台安卓版</a></div></div></html>'))
            raise web.HTTPGone(text="安装链接已过期，请在电脑的「连接手机」中重新生成二维码。")
        if request.method not in ("GET", "HEAD"):
            raise web.HTTPNotFound()
        part = parts[3] if len(parts) == 4 else ""
        if part in ("Qitai.apk", "Qitai-Universal.apk"):
            apk = self.apk if part == "Qitai.apk" else self.universal
            if not apk.is_file():
                raise web.HTTPNotFound()
            return web.FileResponse(apk, headers={
                "Content-Type": "application/vnd.android.package-archive",
                "Content-Disposition": f'attachment; filename="{part}"'})
        if part not in ("", "universal") or (not part and not self.apk.is_file()):
            raise web.HTTPNotFound()
        universal = part == "universal"
        scheme = "qitai-universal" if universal else "qitai"
        name = "Qitai-Universal.apk" if universal else "Qitai.apk"
        title = "安卓版" if universal else "旧版升级"
        ip, port = request.host.split(":")
        url = f"{scheme}://pair?" + urlencode(dict(host=ip, port=port, code=invite["token"]))
        path = f"/android/{name}" if universal else f'/android/{invite["token"]}/{name}'
        download = (f'<a class="soft" href="{path}" '
                    f'download="{name}">下载安卓安装包</a>')
        tip = "第一次使用请下载安装包。安装后回到本页，点「打开并配对」。"
        if not universal:
            tip = "仅供原专属版用户覆盖升级。请保留旧应用和数据，先升级助手，再从新栖台迁移。"
            download = download.replace("下载安卓安装包", "下载升级助手")
        if universal and not self.universal.is_file():
            download = ""
            tip = "这台电脑未提供安装包。请从可信的发布渠道安装栖台安卓版，再回到本页配对。"
        note = ("请核对电脑指纹。原专属版用户请先迁移，再打开项目库。" if universal
                else "迁移前无需重新配对。请只使用原电脑的升级助手。")
        return web.Response(content_type="text/html", text=f"""<!doctype html>
<html lang="zh-CN"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>栖台 · 安装安卓 App</title><link rel="stylesheet" href="/style.css">
<div class="gate install"><div><img src="/icon.svg" width="60" alt="">
<h1>栖台 · {title}</h1>
<p>{tip}</p>
{download}
<a class="primary" href="{html.escape(url, quote=True)}">打开并配对</a>
<p>无法自动跳转时，在 App 中输入电脑地址 <b>{html.escape(request.host)}</b> 和一次性配对码。</p>
<strong>{invite['code'][:4]} {invite['code'][4:]}</strong>
<p>{note}配对码有效期 5 分钟，配对后失效。</p></div></div></html>""")
