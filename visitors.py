"""Owner-only sharing controls. Each invitation has its own HTTP origin."""
import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import time

from aiohttp import web

import official
from phone_visitors import PhoneVisitors
from releases import _atomic
from share_files import ShareFiles
from tunnels import QuickTunnel, cloudflared_available, quick_origin, validate_origin
from visitor_http import GuestSite
from visitor_probe import probe
from visitor_service import GuestService, entry_path, public_listener, service_preview


LOCAL = "127.0.0.1"
MAX_ACTIVE = 24
MAX_HISTORY = 100
SINGLE_TTL = 15 * 60
MAX_PUBLIC_GUESTS = 20
# Keep the same temporary hostname through negative DNS cache intervals.
READY_TIMEOUT = 15 * 60
RETRY_SECONDS = 10
ISSUES = {
    "dns": "临时域名尚未解析",
    "timeout": "公网检测超时",
    "tls": "公网 HTTPS 证书验证未通过",
    "tunnel": "公网隧道暂时无法连接",
    "gateway": "公网网关暂时无法转发请求",
    "invalid": "公网响应与当前邀请页不符",
    "project": "项目入口不可用或展示服务已停止，请检查电脑上的项目",
    "stopped": "临时隧道已断开，请检查电脑网络和 cloudflared",
    "interrupted": "栖台在验证完成前已退出，本次分享未生效",
    "dns_timeout": "等待域名生效超时，已关闭隧道，请稍后重试",
    "deadline": "公网邀请页验证超时，已关闭隧道，请检查网络后重试",
    "save": "无法保存验证结果，已关闭隧道，请检查磁盘权限",
}


def public_service(row):
    return row.get("kind") == "service" and row["mode"] == "quick"


def check_service_record(row):
    """Validate persisted grants again before any listener or tunnel is opened."""
    if (row["download"] is not False or row["paths"] or entry_path(row["path"]) != row["path"]
            or row["mode"] not in ("direct", "quick")):
        raise ValueError("服务分享配置已变化，请重新创建。")
    if row["mode"] == "direct":
        if row.get("singleUse") or not (row.get("revoked") or row["password"]):
            raise ValueError("私网服务必须设置访问密码。")
        return
    single = row.get("singleUse")
    if (type(single) is not bool or row["managed"] is not False or row["ip"] != LOCAL
            or type(row["created"]) is not int or type(row["limit"]) is not int
            or type(row["expires"]) is not int
            or not 60 <= row["expires"] - row["created"] <= (SINGLE_TTL if single else 86400)
            or not 1 <= row["limit"] <= (1 if single else MAX_PUBLIC_GUESTS)
            or type(row["count"]) is not int or not 0 <= row["count"] <= row["limit"]
            or (not row.get("revoked") and bool(row["password"]) == single)):
        raise ValueError("公网体验授权信息不完整，请重新创建。")


def secret_text(key, message):
    return base64.urlsafe_b64encode(hmac.digest(key, message.encode(), "sha256")).decode().rstrip("=")


def password_hash(value, salt):
    return hashlib.pbkdf2_hmac("sha256", value.encode(), bytes.fromhex(salt), 600_000).hex()


def expiry(data, mode, now=None):
    seconds = data.get("ttl")
    if type(seconds) is not int or (seconds != 0 and not 60 <= seconds <= 365 * 86400):
        raise ValueError("有效期可选 1 分钟至 365 天，或长期有效。")
    if mode == "quick" and not 60 <= seconds <= 86400:
        raise ValueError("临时公网链接最长 24 小时，请选择较短的有效期。")
    return ((int(time.time()) if now is None else now) + seconds) if seconds else 0


def source_id(item):
    config = item["config"]
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


class Visitors:
    password_hash = staticmethod(password_hash)

    def __init__(self, library, addresses, bind, services=None):
        self.services = services
        self.lib = library
        self.addresses = addresses
        self.bind = bind
        self.files = ShareFiles(library.profiles)
        self.path = library.path.with_name("visitors.json")
        self.official_dir = library.path.with_name("official").absolute()
        self.keyfile = library.path.with_name("visitor.key")
        self.key = None
        self.shares = {}
        self.live = {}
        self.previews = {}
        self.admin = asyncio.Lock()
        self.pw_slots = asyncio.Semaphore(3)
        self.pack_slots = asyncio.Semaphore(2)
        self.monitor = None
        self.closing = set()
        self.stopping = False
        self.problem = ""
        self.phones = PhoneVisitors(self, source_id)

    def status(self, row):
        if row.get("revoked") or not self.phones.valid(row):
            return "revoked"
        if not row.get("unpublished") and row["expires"] and row["expires"] <= time.time():
            return "expired"
        site = self.live.get(row["id"])
        if not site or not site.running():
            return "offline"
        if site.challenge:
            return "pending"
        return "offline" if row.get("unpublished") else "active"

    def _occupies(self, row):
        status = self.status(row)
        return status in ("active", "pending") or (status == "offline" and not row.get("unpublished")
                                                   and not row.get("provider"))

    def _begin_check(self, row):
        if row["mode"] != "quick":
            return
        site = self.live[row["id"]]
        site.verifier = asyncio.create_task(self._verify(site))

    @staticmethod
    def _progress(site, phase, message):
        site.phase, site.diagnostic = phase, message

    def _entry_available(self, item, paths):
        # Check the same entry and allowlist a guest would use, without reading the project.
        _, _, stream = self.files.open(item, paths, "/")
        stream.close()

    async def _wait_for_public(self, site):
        row = site.row

        def verifying():
            self._progress(site, "verify", "域名已解析，正在通过公网验证邀请页。")

        while self.status(row) == "pending" and self.live.get(row["id"]) is site:
            if row.get("provider") == "official":
                result = await probe(row["origin"], site.challenge, verifying,
                                     official_domain=site.tunnel.cfg["domain"])
            else:
                result = await probe(row["origin"], site.challenge, verifying)
            if result == "ready":
                # Permissions, files and listener ownership can change while DNS propagates.
                try:
                    item = self.project(row)
                    if site.service:
                        if not await site.service.check():
                            return "project"
                    else:
                        await asyncio.to_thread(self._entry_available, item, site.paths)
                except (ValueError, OSError):
                    return "project"
                return "ready"
            phase = "dns" if result == "dns" else "retry"
            self._progress(site, phase, ISSUES.get(result, ISSUES["invalid"]) + "，正在自动重试。")
            await asyncio.sleep(RETRY_SECONDS)
        return "stopped"

    def _fail(self, row, reason):
        row["failure"] = reason
        self.record(row, ISSUES[reason])
        try:
            self.persist()
        except OSError:
            # A failed write must never keep an unverified listener accessible.
            pass

    async def _verify(self, site):
        row = site.row
        key = row["id"]
        try:
            result = await asyncio.wait_for(self._wait_for_public(site), timeout=READY_TIMEOUT)
        except asyncio.TimeoutError:
            result = "dns_timeout" if site.phase == "dns" else "deadline"
        except Exception:
            result = "invalid"
        if (self.stopping or self.live.get(key) is not site or self.status(row) != "pending"):
            return
        if result == "ready":
            before = dict(row, events=list(row["events"]))
            if row.pop("unpublished", False):
                # Keep the stored duration compatible with the original service grant validator.
                # A resume of an already published link must never extend its deadline.
                now = int(time.time())
                row.update(created=now, expires=now + row["expires"] - row["created"])
            self.record(row, "公网邀请页验证通过")
            try:
                self.persist()
            except OSError:
                row.clear()
                row.update(before)
                result = "save"
            else:
                site.challenge = None
                self._progress(site, "", "")
                return
        self._fail(row, result)
        await self._stop(key)
        self._reserve()


    def project(self, row):
        if not self.phones.valid(row):
            raise ValueError("手机授权已失效。")
        item = self.lib.find(row["project"])
        if item["kind"] != row.get("kind", "static") or source_id(item) != row["source"]:
            raise ValueError("项目入口已变更，请重新预览。")
        return item

    def _ensure_key(self):
        if self.key is None:
            if not self.keyfile.exists():
                if self.path.exists():
                    raise ValueError("分享密钥丢失，请恢复备份。")
                _atomic(self.keyfile, secrets.token_bytes(32))
            self.key = self.keyfile.read_bytes()
            if len(self.key) != 32:
                self.key = None
                raise ValueError("分享密钥无效，请恢复备份。")

    def token(self, row):
        # Raw links are reproducible for the owner, never written into the index.
        return secret_text(self.key, "invite:" + row["id"] + ":" + row["generation"])

    def cookie_key(self, row):
        return hmac.digest(self.key, ("session:" + row["id"] + ":" + row["generation"]).encode(), "sha256")

    def public(self, row):
        state = self.status(row)
        url = row["origin"] + "/_qitai/#" + self.token(row) if state == "active" else ""
        out = {k: row[k] for k in ("id", "project", "name", "mode", "ip", "port", "origin", "created",
                                  "expires", "last", "count", "visits", "limit", "download", "size", "events")}
        if row.get("kind") == "service":
            out.update(target=row["target"], path=row["path"], managed=row["managed"],
                       singleUse=row.get("singleUse", False))
        if row["mode"] == "quick":
            site = self.live.get(row["id"])
            unpublished = bool(row.get("unpublished"))
            if row.get("provider") == "official":
                out["provider"] = "official"
            out["unpublished"] = unpublished
            out["verified"] = state == "active"
            if unpublished:
                out.update(expires=0, duration=row["expires"] - row["created"])
            if state == "pending":
                out.update(origin="", phase=site.phase, diagnostic=site.diagnostic,
                           waited=max(0, int(time.monotonic() - site.started)))
            elif state == "offline":
                fallback = "interrupted" if unpublished else "stopped"
                reason = row.get("failure", fallback)
                if site and site.service and not site.service.alive:
                    reason = "project"
                if unpublished:
                    out["origin"] = ""
                out.update(phase="failed" if unpublished else "disconnected",
                           diagnostic=ISSUES.get(reason, ISSUES[fallback]))
        return dict(out, kind=row.get("kind", "static"), url=url, protected=bool(row["password"]),
                    fromPhone="issuer" in row,
                    status=state, files=row["fileCount"])

    def persist(self):
        payload = {"version": 1, "links": list(self.shares.values())}
        _atomic(self.path, json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())

    def record(self, row, action):
        row["events"].insert(0, {"at": int(time.time()), "action": action})
        del row["events"][20:]

    def entered(self, row, returning):
        before = (row["count"], row["visits"], row["last"], list(row["events"]))
        row["count"] += int(not returning)
        row["visits"] += 1
        row["last"] = int(time.time())
        self.record(row, "再次访问" if returning else "新访客进入")
        try:
            self.persist()
        except OSError:
            row["count"], row["visits"], row["last"], row["events"] = before
            raise

    def _network(self):
        return [{"ip": LOCAL, "label": "仅此电脑 · 本机测试"}, *self.addresses()]

    def _allowed(self, address):
        return address in {a["ip"] for a in self._network()}

    def _reserve(self):
        self.lib.visitor_ports = {r["port"] for r in self.shares.values()
                                  if self._occupies(r)}

    async def start(self):
        if self.path.exists():
            try:
                self._ensure_key()
                state = json.loads(self.path.read_text("utf-8"))
                if state["version"] != 1:
                    raise ValueError
                self.shares = {r["id"]: r for r in state["links"]}
                if len(self.shares) != len(state["links"]) or len(self.shares) > MAX_HISTORY:
                    raise ValueError
                for row in self.shares.values():
                    if (type(row["port"]) is not int or not 21000 <= row["port"] <= 31999
                            or row["mode"] not in ("direct", "quick", "fixed")
                            or not isinstance(row["ip"], str) or not isinstance(row["paths"], list)
                            or not all(isinstance(p, str) for p in row["paths"])
                            or not isinstance(row["generation"], str) or not isinstance(row["salt"], str)
                            or not isinstance(row["events"], list) or not isinstance(row["source"], str)
                            or type(row["expires"]) is not int):
                        raise ValueError
                    if row.get("kind", "static") not in ("static", "service"):
                        raise ValueError
                    if "provider" in row:
                        if (row["provider"] != "official" or row["mode"] != "quick" or row["ip"] != LOCAL
                                or not official.valid_origin(row["origin"]) or row["download"] is not False
                                or not 1 <= row["limit"] <= 10 or not 60 <= row["expires"] - row["created"] <= 7200):
                            raise ValueError("官方分享配置已损坏。")
                    if row.get("kind") == "service":
                        check_service_record(row)
                        if public_service(row) and "provider" not in row and not quick_origin(row["origin"]):
                            raise ValueError
                    self.public(row)
                self._reserve()
            except (KeyError, ValueError, TypeError, OSError):
                self.shares.clear()
                self.problem = "分享记录或密钥不可用，请从备份恢复。原项目仍可使用。"
                return
            for row in self.shares.values():
                # Never automatically open backend services or temporary public tunnels.
                if (self.status(row) == "offline" and row["mode"] != "quick"
                        and row.get("kind", "static") == "static"):
                    try:
                        self.project(row)
                        await self._launch(row, new=False)
                    except (OSError, ValueError):
                        continue
        self.monitor = asyncio.create_task(self._monitor())

    async def _monitor(self):
        while True:
            await asyncio.sleep(1)
            for key, site in list(self.live.items()):
                row = self.shares.get(key)
                if site.service and site.service.alive:
                    await site.service.check()
                if self.live.get(key) is not site:
                    continue
                state = self.status(row) if row else None
                if state not in ("active", "pending"):
                    if row and state == "offline" and row["mode"] == "quick":
                        self._fail(row, "project" if site.service and not site.service.alive else "stopped")
                    await self._stop(key)
            # A disconnected link may have reached its expiry off the live list.
            self._reserve()

    async def close(self):
        self.stopping = True
        if self.monitor:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)
        async with self.admin:
            await asyncio.gather(*(self._stop(key) for key in list(self.live)))
            await asyncio.gather(*list(self.closing))

    async def _stop(self, key):
        site = self.live.pop(key, None)
        if site:
            verifier = site.verifier
            if verifier is asyncio.current_task():
                verifier = None

            async def cleanup():
                if verifier:
                    verifier.cancel()
                    await asyncio.gather(verifier, return_exceptions=True)
                await site.close()

            # Cleanup outlives a cancelled revoke request or a stopping monitor.
            task = asyncio.create_task(cleanup())
            self.closing.add(task)
            task.add_done_callback(self.closing.discard)
            await asyncio.shield(task)

    async def pause(self, project):
        """Stop guest routes without stopping an owner process or reopening on restart."""
        async with self.admin:
            keys = [key for key, site in self.live.items() if site.service and site.row["project"] == project]
            await asyncio.gather(*(self._stop(key) for key in keys))

    async def invalidate(self, project):
        targets = [r for r in self.shares.values() if r["project"] == project and
                   self.status(r) in ("active", "offline", "pending")]
        if targets:
            for row in targets:
                self._retire(row, "项目已移除或入口已变更")
            try:
                self.persist()
            finally:
                await asyncio.gather(*(self._stop(row["id"]) for row in targets))
                self._reserve()

    def _retire(self, row, reason):
        row["revoked"] = True
        row["paths"] = []
        row["password"] = ""
        row["generation"] = secrets.token_hex(16)
        self.record(row, reason)

    async def _launch(self, row, new, approved_listener=None):
        if self.stopping:
            raise ValueError("栖台正在退出。")
        if row["mode"] == "direct":
            if not self._allowed(row["ip"]):
                raise ValueError("当前网卡地址不可用。")
        elif row["ip"] != LOCAL:
            raise ValueError("公网分享仅允许独立的回环监听端口。")
        if row["mode"] == "fixed":
            row["origin"] = validate_origin(row["origin"])
        service = row.get("kind") == "service"
        if service:
            item = self.project(row)
            check_service_record(row)
            if (row["target"] != item["config"]["target"]
                    or row["managed"] != bool(item["config"].get("script"))):
                raise ValueError("服务分享配置已变化，请重新创建。")
        forbidden = {self.lib.port}
        for item in self.lib.state["items"]:
            forbidden.update((item["port"], item["config"].get("target")))
        if new:
            forbidden.update(r["port"] for r in self.shares.values())
        for _ in range(48 if new else 1):
            port = 21000 + secrets.randbelow(11000) if new else row["port"]
            if port in forbidden:
                continue
            row["port"] = port
            if row["mode"] == "direct":
                row["origin"] = f'http://{row["ip"]}:{port}'
            site = GuestSite(self, row)
            pilot = row.get("provider") == "official"
            if pilot:
                binding = official.binding(row["project"], row["source"])
                site.tunnel = official.OfficialTunnel(port, self.official_dir, binding,
                                                      row["expires"] - row["created"], row["limit"])
            try:
                site.runner = await self.bind(site.app, row["ip"], port,
                                              **({"ssl_context": site.tunnel.tls} if pilot else {}))
            except BaseException as exc:
                await site.close()
                if isinstance(exc, OSError):
                    continue
                raise
            try:
                if service:
                    site.service = await GuestService.start(
                        self, self.project(row), public=public_service(row), expected_listener=approved_listener)
                if row["mode"] == "quick":
                    self.project(row)
                    if not pilot:
                        site.tunnel = QuickTunnel(port)
                    row["origin"] = await site.tunnel.start()
                    allowed = (official.valid_origin(row["origin"], site.tunnel.cfg["domain"]) if pilot
                               else quick_origin(row["origin"]))
                    if not allowed or (service and not await site.service.check()):
                        raise ValueError("隧道或展示服务已变化，请重新核对后创建。")
                    site.challenge = secrets.token_urlsafe(24)
                    site.started = time.monotonic()
                    self._progress(site, "dns", "隧道已连接，正在等待临时域名生效。")
                    row.pop("failure", None)
                    if new:
                        row["unpublished"] = True
                self.project(row)
                if self.stopping or row.get("revoked") or (row["expires"] and row["expires"] <= time.time()):
                    raise ValueError("链接已失效或栖台正在退出。")
                self.live[row["id"]] = site
                return
            except BaseException:
                await site.close()
                raise
        raise ValueError("访客端口暂时不可用，请确认端口未被占用。")

    async def preview(self, data, actor=None):
        item = self.lib.find(data.get("id"))
        if item["kind"] == "service":
            meta = service_preview(self.lib, item)
        elif item["kind"] == "static":
            meta = await asyncio.to_thread(self.files.preview, item)
        else:
            raise ValueError("只支持分享静态项目和本机 HTTP 服务。")
        available = cloudflared_available()
        listener = None
        if item["kind"] == "service":
            if meta["managed"]:
                meta["quickReason"] = "脚本托管项目仅支持私网。请单独运行演示服务并添加其端口。"
            elif not available:
                meta["quickReason"] = "未检测到 cloudflared，请安装并加入 PATH 后重启栖台。"
            else:
                # Never expose PIDs or program paths in the preview.
                listener = await asyncio.to_thread(public_listener, item)
                meta["quickReason"] = "" if listener else (
                    "请先启动独立展示服务，仅监听 127.0.0.1 或 ::1，并确认端口只属于一个进程。")
        self.previews = {k: v for k, v in self.previews.items() if v[0] > time.monotonic()}
        while len(self.previews) >= 12:
            del self.previews[next(iter(self.previews))]
        token = secrets.token_urlsafe(24)
        self.previews[token] = (time.monotonic() + 600, item["id"], source_id(item),
                                [f["path"] for f in meta["files"]], meta["size"], listener, actor)
        quick = available and not meta.get("managed", False)
        binding = official.binding(item["id"], source_id(item))
        pilot = bool(quick and not meta.get("quickReason") and official.supports(self.official_dir, binding))
        return dict(meta, kind=item["kind"], preview=token, addresses=self._network(),
                    quick=quick, official=pilot)

    async def create(self, data, actor=None):
        first = self.previews.get(data.get("preview"))
        item = self.lib.find(data.get("id"))
        if not first or first[6] != actor or first[0] < time.monotonic() or first[1:3] != (item["id"], source_id(item)):
            raise ValueError("请重新预览要分享的项目。")
        if sum(self._occupies(r) for r in self.shares.values()) >= MAX_ACTIVE:
            raise ValueError("最多同时保留 24 条有效链接，请先撤销不再使用的链接。")
        mode = data.get("mode")
        if mode not in ("direct", "fixed", "quick"):
            raise ValueError("请选择分享方式。")
        if "provider" in data:
            if (data.get("provider") != "official" or mode != "quick" or data.get("origin")
                    or data.get("ip", LOCAL) != LOCAL or data.get("download", False) is not False):
                raise ValueError("请在官方服务中使用专属公网入口。")
            if (type(data.get("ttl")) is not int or not 60 <= data["ttl"] <= 7200
                    or type(data.get("limit")) is not int or not 1 <= data["limit"] <= 10):
                raise ValueError("内测分享限 1 至 10 人，有效期为 1 分钟至 2 小时。")
            if not official.supports(self.official_dir, official.binding(item["id"], first[2])) or not cloudflared_available():
                raise ValueError("未设置官方公网分享，请联系电脑端管理员。")
            if any(r.get("provider") == "official" and r["project"] == item["id"] and r["source"] == first[2]
                   and self._occupies(r) for r in self.shares.values()):
                raise ValueError("此项目已有官方分享，请先撤销再重新创建。")
        if mode != "direct" and data.get("publicConfirmed") is not True:
            raise ValueError("请确认允许通过公网访问此项目。")
        origin = validate_origin(data.get("origin")) if mode == "fixed" else ""
        if origin and any(r["origin"] == origin and self.status(r) in ("active", "offline")
                          for r in self.shares.values()):
            raise ValueError("请为每个有效链接使用单独的域名。")
        limit, password = data.get("limit", 0), data.get("password", "")
        if type(limit) is not int or not 0 <= limit <= 1000:
            raise ValueError("访客上限可设为 1 至 1000，或填 0 不限制。")
        if not isinstance(password, str) or (password and (not 4 <= len(password) <= 64 or not password.isprintable())):
            raise ValueError("请使用 4 至 64 个字符的访问密码。")
        created = int(time.time())
        end = expiry(data, mode, created)
        single = data.get("singleUse", False)
        if type(single) is not bool or (single and (item["kind"] != "service" or mode != "quick")):
            raise ValueError("单人链接仅适用于临时公网服务。")
        if item["kind"] == "service":
            if data.get("serviceConfirmed") is not True:
                raise ValueError("请确认允许访客访问这个服务端口的全部接口。")
            if mode == "fixed" or data.get("download", False) is not False:
                raise ValueError("服务体验不支持固定公网域名或打包下载。")
            if mode == "quick":
                if item["config"].get("script") or data.get("ip", LOCAL) != LOCAL or data.get("origin"):
                    raise ValueError("公网体验仅允许已运行的独立展示端口，不能指定公网地址。")
                if not cloudflared_available():
                    raise ValueError("未找到 cloudflared，请先安装并加入 PATH 后重启栖台。")
                if first[5] is None:
                    raise ValueError("请启动仅监听本机回环地址的独立服务并重新预览。")
                if single:
                    if password or limit != 1 or data["ttl"] > SINGLE_TTL:
                        raise ValueError("单人链接仅允许 1 位访客，最长 15 分钟，不额外设置密码。")
                elif not 1 <= limit <= MAX_PUBLIC_GUESTS:
                    raise ValueError("请将公网体验名额设为 1 至 20 人。")
            if not single and len(password.strip()) < 8:
                raise ValueError("后端项目需要设置 8 至 64 个字符的访问密码。")
            path = entry_path(data.get("path", "/"))
        # Only an explicit visitor entry can consume a seat.
        self._ensure_key()
        salt = secrets.token_hex(16)
        hashed = await asyncio.to_thread(password_hash, password, salt) if password else ""
        row = dict(id=secrets.token_hex(12), generation=secrets.token_hex(16), project=item["id"],
                   name=item["name"], mode=mode, ip=data.get("ip") if mode == "direct" else LOCAL,
                   origin=origin, paths=first[3], size=first[4], fileCount=len(first[3]), source=first[2],
                   download=data.get("download") is True, limit=limit, password=hashed, salt=salt,
                   count=0, visits=0, last=0, events=[], created=created, expires=end)
        if item["kind"] == "service":
            row.update(kind="service", path=path, target=item["config"]["target"],
                       managed=bool(item["config"].get("script")), singleUse=single)
        if "provider" in data:
            row["provider"] = "official"
        if actor:
            row["issuer"], row["permission"] = actor
            self.project(row)
        await self._launch(row, new=True, approved_listener=first[5])
        self.shares[row["id"]] = row
        self._reserve()
        self.record(row, "手机创建分享" if actor else "创建分享")
        while len(self.shares) > MAX_HISTORY:
            oldest = next(k for k, r in self.shares.items() if not self._occupies(r))
            del self.shares[oldest]
        try:
            self.persist()
        except OSError:
            del self.shares[row["id"]]
            await self._stop(row["id"])
            self._reserve()
            raise
        self._begin_check(row)
        self.previews.pop(data.get("preview"), None)
        return row

    async def api(self, action, data):
        if self.problem:
            raise ValueError(self.problem)
        if action == "permissions":
            return self.phones.options(self.lib.find(data.get("id")))
        if action == "authorize":
            return await self.phones.configure(data)
        if action == "preview":
            return await self.preview(data)
        if action == "list":
            return {"items": [self.public(row) for row in reversed(list(self.shares.values()))]}
        if action == "create":
            async with self.admin:
                return {"item": self.public(await self.create(data))}
        row = self.shares.get(data.get("id"))
        if not row:
            raise ValueError("找不到该分享链接。")
        if self.status(row) in ("expired", "revoked"):
            raise ValueError("分享已失效，请重新创建。")
        key = row["id"]
        if action != "revoke" and (row.get("unpublished") or self.status(row) == "pending"):
            raise ValueError("尚未通过公网验证。等待期间可撤销，验证失败后请重新创建。")
        if row.get("provider") == "official" and action != "revoke":
            raise ValueError("官方分享不可续期、重置或恢复，请重新创建。")
        if "issuer" in row and action != "revoke":
            raise ValueError("手机体验链接不支持续期或恢复，请重新创建。")
        if action == "resume":
            async with self.admin:
                if self.status(row) != "offline":
                    raise ValueError("只可恢复离线的分享。")
                if row["mode"] == "quick" and data.get("publicConfirmed") is not True:
                    raise ValueError("请确认重新建立临时公网链接。")
                service = row.get("kind") == "service"
                if service and data.get("serviceConfirmed") is not True:
                    raise ValueError("请重新确认本机服务及端口归属。")
                await self._stop(key)
                await self._launch(row, new=False)
                if row["mode"] == "quick" or service:
                    row["generation"] = secrets.token_hex(16)
                    row.update(count=0, visits=0, last=0)
                self.record(row, "重新启动分享")
                try:
                    self.persist()
                except OSError:
                    await self._stop(key)
                    raise
                self._begin_check(row)
        elif action == "revoke":
            self._retire(row, "撤销分享")
            try:
                self.persist()
            finally:
                await self._stop(key)
                self._reserve()
        elif action == "update":
            if public_service(row):
                raise ValueError("公网服务体验不能延期，请核对端口并重新创建。")
            row["expires"] = expiry(data, row["mode"])
            self.record(row, "更新有效期")
            self.persist()
        elif action == "rotate":
            if row["mode"] == "quick" and data.get("publicConfirmed") is not True:
                raise ValueError("请确认替换此公网邀请链接。")
            if public_service(row) and data.get("serviceConfirmed") is not True:
                raise ValueError("请重新核对并授权展示端口。")
            if self.status(row) != "active":
                raise ValueError("请先恢复离线的分享。")
            row.update(generation=secrets.token_hex(16), count=0, visits=0, last=0)
            self.record(row, "重新生成链接，旧链接和会话已失效")
            site = self.live[key]
            try:
                self.persist()
            finally:
                if site.service:
                    await site.service.disconnect()
        else:
            raise web.HTTPNotFound()
        return {"item": self.public(row)}
