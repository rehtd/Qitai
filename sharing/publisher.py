"""Author-side control plane, available only from the local desktop API."""
import asyncio
from pathlib import Path
import secrets
import shutil
import time

from .client import Transport
from .delivery import Content, RuntimePool
from .origins import origin, private
from .protocol import (HEX, IDENT, atomic, digest, encoded, guard_location, ident, number, public_key,
                       publisher_key, read_json, require, seal, summary, text, token, token_hash)
from .source import Snapshot
from .station import Station
from .store import StationStore


class Publisher:
    def __init__(self, folder, library, addresses):
        self.root, self.lib, self.addresses = Path(folder), library, addresses
        self.path = self.root/"publisher.json"
        self.config = None
        self.direct = {}
        self.problems = {}
        self.drafts = {}
        self.previews = RuntimePool("127.0.0.1", "127.0.0.1")
        self.lock = asyncio.Lock()

    def _load(self):
        if self.config is None:
            guard_location(self.path)
            raw = read_json(self.path.read_bytes()) if self.path.is_file() else {"targets": {}, "works": {}}
            require(isinstance(raw.get("targets"), dict) and isinstance(raw.get("works"), dict),
                    "分享配置不完整，请先恢复备份。")
            try:
                for sid, site in raw["targets"].items():
                    ident(sid, IDENT)
                    require(isinstance(site, dict) and type(site["local"]) is bool)
                    require(origin(site["base"]) == site["base"])
                    if site["local"]:
                        number(site["port"], 1024, 65535)
                        require(private(site["ip"]) and site["base"] == f'http://{site["ip"]}:{site["port"]}')
                    text(site["label"], 80, True)
                    ident(site["owner"])
                    token_hash(site["token"])
                for key, work in raw["works"].items():
                    require(isinstance(work, dict) and ident(key) == work["work"]
                            and work["site"] in raw["targets"]
                            and work["state"] in ("active", "expired", "pending", "revoked", "missing"))
                    if work["state"] == "pending":
                        ident(work["staging"]["hash"], HEX)
                    else:
                        ident(work["hash"], HEX)
                        number(work["changed"], 0, 1 << 34)
                        number(work["revision"], 1, 10000000)
                    if work["state"] not in ("revoked", "missing"):
                        token_hash(work["secret"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("发布记录异常，请核对或恢复备份。") from exc
            self.config = raw
        return self.config

    @property
    def targets(self):
        return self._load()["targets"]

    @property
    def works(self):
        return self._load()["works"]

    def _persist(self):
        try:
            atomic(self.path, encoded(self._load()))
        except OSError:
            self.config = None
            raise

    def _identity(self):
        return publisher_key(self.root)

    def available(self):
        return [{"ip": "127.0.0.1", "label": "仅本机预览"}, *self.addresses()]

    async def _run_site(self, sid, ip, port=0):
        require(private(ip) and ip in {r["ip"] for r in self.available()}, "所选的私网地址已不可用。")
        if sid in self.direct:
            return self.direct[sid]
        folder = self.root/"direct"/ident(sid, IDENT)
        guard_location(folder)
        station = await asyncio.to_thread(Station, folder,
                                          host=ip, port=port, embedded=True)
        try:
            await station.start()
        except OSError as exc:
            raise ValueError("直连地址暂时不可用，请确认网络与端口。") from exc
        self.direct[sid] = station
        self.problems.pop(sid, None)
        return station

    async def restore(self):
        for sid, site in self.targets.items():
            if not site.get("local") or sid in self.direct:
                continue
            if not any(w.get("site") == sid and w.get("state") not in ("revoked", "missing")
                       for w in self.works.values()):
                # Finish deferred deletion on a subsequent boot without reopening network access.
                folder = self.root/"direct"/sid
                guard_location(folder)
                if (folder/"station.sqlite3").is_file():
                    store = await asyncio.to_thread(StationStore, folder)
                    await asyncio.to_thread(store.clean)
                continue
            try:
                await self._run_site(sid, site["ip"], site["port"])
            except (OSError, ValueError, KeyError):
                self.problems[sid] = "直连地址未就绪，恢复网络后会重试。"

    async def close(self):
        await self.previews.close()
        for station in list(self.direct.values()):
            await station.close()
        self.direct.clear()
        for draft in list(self.drafts):
            self.discard(draft)

    async def _local(self, ip):
        for sid, site in self.targets.items():
            if site.get("local") and site.get("ip") == ip:
                await self._run_site(sid, ip, site["port"])
                return sid
        sid = secrets.token_hex(8)
        station = await self._run_site(sid, ip)
        code = station.store.invite("电脑直连")
        binding = station.store.bind(code, public_key(self._identity()))
        self.targets[sid] = dict(**binding, base=station.url, local=True, ip=ip, port=station.port, web=True)
        self._persist()
        return sid

    async def bind(self, data):
        require(len(self.targets) < 24, "请先断开不再使用的分享站。")
        target = origin(data.get("url"))
        require(not any(t["base"] == target for t in self.targets.values()), "已绑定该地址。")
        require(data.get("confirm") is True, "请核对并确认信任此分享站。")
        key = public_key(self._identity())
        async with Transport(target) as station:
            status = await station._call("/v1/status")
            require(status.get("app") == "qitai-station" and status.get("protocol") == 1, "站点版本不兼容。")
            creds = await station.publisher("bind", dict(code=text(data.get("code"), 100, True), key=key))
        sid = secrets.token_hex(8)
        token_hash(creds.get("token"))
        self.targets[sid] = dict(owner=ident(creds.get("owner")), token=creds["token"],
                                 label=text(creds.get("label"), 80, True), base=target, local=False,
                                 web=status.get("web") is True)
        self._persist()
        return {"id": sid}

    async def unbind(self, data):
        sid = ident(data.get("site"), IDENT)
        require(sid in self.targets and not self.targets[sid]["local"] and data.get("confirm") is True)
        if any(w.get("state") == "pending" and w.get("site") == sid for w in self.works.values()):
            await self.sync_one(sid)
        require(not any(w.get("site") == sid for w in self.works.values()),
                "请先撤销并删除本站的托管副本，再解除绑定。")
        self.targets.pop(sid)
        self.problems.pop(sid, None)
        self._persist()
        return {}

    def _target(self, site):
        sid = ident(site, IDENT)
        require(sid in self.targets, "请先绑定分享站。")
        return self.targets[sid]

    def _work(self, key):
        require(ident(key) in self.works, "找不到这条分享。")
        return self.works[key]

    def _draft(self, key):
        require(ident(key, IDENT) in self.drafts, "暂存版本已清理，请重新预览。")
        return self.drafts[key]

    def discard(self, key):
        entry = self.drafts.pop(ident(key, IDENT), None)
        if entry:
            shutil.rmtree(entry["snapshot"].dir, ignore_errors=True)
        return {}

    def prune(self):
        for key, draft in list(self.drafts.items()):
            if draft["ts"] < time.monotonic()-3600:
                self.discard(key)

    async def review(self, data, progress, upload=None):
        self.prune()
        require(len(self.drafts) < 5, "请完成已有发布，或清理待发布草稿。")
        original = data.get("work")
        work, revision, sid = secrets.token_hex(12), 1, ""
        if original:
            row = self._work(original)
            require(row.get("follow") and row.get("state") == "active", "只可为有效的跟随链接发布新版。")
            work, revision, sid = original, row["revision"]+1, row["site"]
        source = {"project": data["project"]} if data.get("project") else {"paths": data.get("paths")}
        if upload is not None:
            source = {"upload": True}
        key = secrets.token_hex(8)
        folder = self.root / "scratch" / key
        try:
            snap = Snapshot(folder, data, work, revision, self.lib, progress)
            result = await asyncio.to_thread(snap.prepare, source, upload)
            if original:
                require(row["kind"] == result["manifest"]["kind"], "不能更改原链接的类型。")
                previous = self.root/"selections"/(ident(row["hash"], HEX)+".json")
                names = set(read_json(previous.read_bytes()).get("names", [])) if previous.exists() else set()
                rows = result["manifest"]["files"]
                result["selected"] = [i for i, item in enumerate(rows) if item["path"] in names]
                result["removed"] = sorted(names-{item["path"] for item in rows})
            self.drafts[key] = dict(snapshot=snap, source=source, site=sid, ts=time.monotonic())
            result.update(draft=key, site=sid)
            return result
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    async def preview(self, data):
        # The exact reviewed bytes, only on loopback, with the same restrictions as a visitor.
        key = data.get("draft")
        draft = self._draft(key)
        snap = draft["snapshot"]
        info = snap.selected(data.get("indices"))
        require(info["kind"] == "web", "只有静态项目可以在隔离页面中运行。")
        version = digest(encoded(info))
        draft.update(preview=version, ts=time.monotonic())
        await self.previews.reap()
        def active():
            return (key in self.drafts and draft.get("preview") == version
                    and time.monotonic() < draft["ts"] + 3600)
        content = Content(info, lambda row: snap.dir/row["sha256"], active)
        return {"url": await self.previews.start(key+version, content)}

    def _public(self, row):
        result = {k: row[k] for k in ("work", "title", "author", "description", "note", "license", "revision",
                  "kind", "count", "size", "site", "state", "follow", "download", "expires", "slots",
                  "password", "visitors", "changed", "source") if k in row}
        if result.get("state") == "active" and result.get("expires") and result["expires"] <= time.time():
            result["state"] = "expired"
        return result

    def status(self):
        sites = []
        for sid, item in self.targets.items():
            sites.append(dict(id=sid, base=item["base"], label=item["label"], local=item["local"],
                              web=item.get("web", True), usage=item.get("usage"), error=self.problems.get(sid, "")))
        result = [self._public(w) for w in self.works.values() if w.get("state") != "pending"]
        return dict(sites=sites, items=sorted(result, key=lambda w: -w["changed"]))

    async def sync_one(self, sid):
        target = self._target(sid)
        if target.get("local") and sid not in self.direct:
            await self._run_site(sid, target["ip"], target["port"])
        async with Transport(target["base"], target["token"]) as station:
            capabilities = await station._call("/v1/status")
            require(capabilities.get("app") == "qitai-station" and capabilities.get("protocol") == 1)
            listing = await station.publisher("list", {})
            target["web"] = capabilities.get("web") is True
        require(isinstance(listing.get("items"), list) and len(listing["items"]) <= 200)
        actual = set()
        for remote in listing["items"]:
            require(isinstance(remote, dict))
            key = ident(remote.get("work"))
            row = self.works.get(key)
            if not row or row["site"] != sid:
                continue
            actual.add(key)
            for field in ("visitors", "slots", "revision", "expires", "changed"):
                number(remote.get(field), 0, 1 << 34)
            require(remote["state"] in ("active", "expired", "revoked"))
            if row.get("staging") and remote.get("hash") == row["staging"]["hash"]:
                row.update(row.pop("staging")["draft"])
            require(remote.get("hash") == row.get("hash") and remote["revision"] == row.get("revision"),
                    "站点返回的作品版本与发布记录不符。")
            for flag in ("follow", "download", "password"):
                require(type(remote.get(flag)) is bool)
            for field in ("visitors", "expires", "state", "changed", "slots", "follow", "download", "password"):
                row[field] = remote[field]
            if row.get("pendingSecret") and remote.get("secretHash") == token_hash(row["pendingSecret"]):
                row["secret"] = row.pop("pendingSecret")
            if row["state"] == "revoked":
                row["secret"] = ""
                row.pop("pendingSecret", None)
        live_drafts = {d["snapshot"].info["work"] for d in self.drafts.values()}
        for key, row in list(self.works.items()):
            if row["site"] == sid and row["state"] == "pending" and key not in actual and key not in live_drafts:
                async with Transport(target["base"], target["token"]) as station:
                    reply = await station.publisher("abort", dict(work=key, hash=row["staging"]["hash"]))
                if reply.get("published") is False:
                    self.works.pop(key)
                continue
            if row["site"] == sid and key not in actual and row["state"] != "pending":
                row["state"] = "missing"
        usage = listing.get("usage")
        if isinstance(usage, dict):
            target["usage"] = {k: number(usage.get(k), 0, 1 << 49)
                               for k in ("storage", "quota", "outbound", "dailyLimit")}
        self.problems.pop(sid, None)
        self._persist()

    async def refresh(self):
        async def refresh_one(sid):
            try:
                await asyncio.wait_for(self.sync_one(sid), 15)
            except (ValueError, OSError, KeyError, TypeError, asyncio.TimeoutError):
                self.problems[sid] = "站点暂时不可用，下方显示最后一次记录。"
        await asyncio.gather(*(refresh_one(sid) for sid in self.targets))
        return self.status()

    def link(self, work):
        row = self._work(work)
        require(row["state"] not in ("revoked", "pending", "missing"), "此链接暂不可用。")
        base = self._target(row["site"])["base"]
        return {"url": f'{base}/s/{work}#{row["secret"]}'}

    async def publish(self, data, progress):
        require(data.get("confirm") is True, "请核对公开范围后再发布。")
        draft = self._draft(data.get("draft"))
        draft["ts"] = time.monotonic()
        snap = draft["snapshot"]
        info = snap.selected(data.get("indices"))
        work = info["work"]
        sid = draft["site"]
        if not sid:
            sid = await self._local(data["ip"]) if data.get("ip") else ident(data.get("site"), IDENT)
        target = self._target(sid)
        if target["local"]:
            await self._run_site(sid, target["ip"], target["port"])
        require(info["kind"] != "web" or target.get("web"), "该站点尚未提供独立的网页运行域名。")
        previous = self.works.get(work)
        require(not previous or previous["site"] == sid, "更换发布位置前请重新预览。")
        record = previous or dict(work=work, revision=0, secret=token(), site=sid, state="pending")
        require(record["state"] != "revoked")
        opt = data.get("policy", {}) if info["revision"] == 1 else {}
        require(isinstance(opt, dict))
        password = text(opt.get("password", ""), 64)
        require(not password or len(password) >= 8, "密码至少 8 个字符。")
        policy = dict(password=password, secret=token_hash(record["secret"]),
                      ttl=number(opt.get("ttl", 604800), 0, 31536000),
                      slots=number(opt.get("slots", 0), 0, 10000), download=opt.get("download") is True,
                      follow=opt.get("follow") is True)
        pkg = seal(info, self._identity())
        sha = digest(encoded(info))
        display = {**summary(info), "source": draft["source"], "hash": sha}
        if info["revision"] == 1:
            display.update(password=bool(password), follow=policy["follow"], download=policy["download"],
                           slots=policy["slots"], visitors=0)
        atomic(self.root/"selections"/(sha+".json"), encoded({"names": [item["path"] for item in info["files"]]}))
        record["staging"] = {"draft": display, "hash": sha}
        self.works[work] = record
        self._persist()
        progress("核对已有文件", 0, 0)
        async with Transport(target["base"], target["token"]) as station:
            reply = await station.publisher("begin", dict(work=work, package=pkg, policy=policy))
            files = {r["sha256"]: r for r in info["files"]}
            needed = reply.get("missing")
            require(reply.get("hash") == sha and isinstance(needed, list) and len(needed) <= len(files)
                    and all(isinstance(k, str) and k in files for k in needed)
                    and len(set(needed)) == len(needed), "站点返回了无效的文件清单。")
            total = sum(files[k]["size"] for k in needed)
            done = 0
            for k in needed:
                progress("上传变化的文件", done, total)
                await station.put(work, sha, files[k], snap.dir/k,
                                  lambda count: progress("上传变化的文件", done+count, total))
                done += files[k]["size"]
            progress("核验并发布", done, total)
            committed = await station.publisher("commit", dict(work=work, hash=sha))
            require(committed.get("hash") == sha and committed.get("revision") == info["revision"])
        record.update(display, state="active", changed=int(time.time()))
        if info["revision"] == 1:
            record["expires"] = record["changed"] + policy["ttl"] if policy["ttl"] else 0
        record.pop("staging", None)
        self._persist()
        self.discard(data["draft"])
        try:
            await asyncio.wait_for(self.sync_one(sid), 6)
        except (OSError, ValueError, KeyError, asyncio.TimeoutError):
            self.problems[sid] = "已提交，请稍后刷新站点状态。"
        return dict(**self.link(work), work=work, revision=info["revision"], uploaded=len(needed), bytes=total)

    async def manage(self, data):
        work = ident(data.get("work"))
        record = self._work(work)
        sid = record["site"]
        target = self._target(sid)
        action = data.get("action")
        require(action in ("renew", "rotate", "revoke", "delete", "history"))
        if action == "delete" and record["state"] == "missing" and data.get("confirm") is True:
            del self.works[work]
            self._persist()
            return {}
        if target["local"]:
            await self._run_site(sid, target["ip"], target["port"])
        options = dict(work=work, action=action)
        if action == "renew":
            options["ttl"] = data.get("ttl")
        if action in ("rotate", "revoke", "delete"):
            require(data.get("confirm") is True, "请确认管理操作。")
            options["confirm"] = True
        if action == "rotate":
            record["pendingSecret"] = token()
            self._persist()
            options["secret"] = token_hash(record["pendingSecret"])
        async with Transport(target["base"], target["token"]) as station:
            if action == "history":
                return await station.publisher("history", options)
            await station.publisher("manage", options)
        if action == "delete":
            del self.works[work]
        if action == "revoke":
            record.update(state="revoked", secret="")
        if action == "rotate":
            record["secret"] = record.pop("pendingSecret")
        self._persist()
        try:
            await self.sync_one(sid)
        except (OSError, ValueError, TypeError, KeyError, asyncio.TimeoutError):
            self.problems[sid] = "管理操作已提交，请刷新站点状态。"
        return self.link(work) if action == "rotate" else {}
