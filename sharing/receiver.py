"""Saved links, subscriptions and independent copies on the recipient's desktop."""
import asyncio
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time

from aiohttp import web

from .client import Transport, Unauthorized
from .delivery import Content, RuntimePool, open_regular
from .origins import parse_link
from .protocol import (CHUNK, HEX, IDENT, TOKEN, atomic, decode, digest, encoded, guard_location, ident,
                       read_json, require, summary, text, verify)


def _folder_ok(folder):
    return folder.is_dir() and not folder.is_symlink() and folder.resolve(strict=True) == folder


def _same(path, row, destination=None):
    try:
        with open_regular(path, row["size"]) as f:
            sha = hashlib.sha256()
            while True:
                block = f.read(CHUNK)
                if not block:
                    break
                sha.update(block)
                if destination:
                    destination.write(block)
            return sha.hexdigest() == row["sha256"]
    except (OSError, RuntimeError, web.HTTPException):
        return False


def changed(folder, info):
    expected = {r["path"]: r for r in info["files"]}
    dirs = {str(p.as_posix()) for name in expected for p in Path(name).parents}
    pending = [folder]
    try:
        while pending:
            parent = pending.pop()
            if not _folder_ok(parent):
                return True
            for path in parent.iterdir():
                key = path.relative_to(folder).as_posix()
                if key in dirs:
                    pending.append(path)
                    continue
                row = expected.pop(key, None)
                if not row or not _same(path, row):
                    return True
        return bool(expected)
    except (OSError, RuntimeError):
        return True


def _duplicate(source, path, row):
    try:
        with path.open("xb") as f:
            if _same(source, row, f):
                return True
        path.unlink(missing_ok=True)
        return False
    except OSError:
        raise ValueError("本机无法写入副本，请检查磁盘空间。") from None


def changes(before, after):
    prior = {r["path"]: r["sha256"] for r in before["files"]} if before else {}
    current = {r["path"]: r["sha256"] for r in after["files"]}
    known = set(prior.values())
    new = {r["sha256"]: r["size"] for r in after["files"] if r["sha256"] not in known}
    return dict(added=sorted(current.keys()-prior.keys()), removed=sorted(prior.keys()-current.keys()),
                changed=sorted(k for k in current.keys() & prior.keys() if current[k] != prior[k]),
                bytes=sum(new.values()))


class Receiver:
    def __init__(self, folder, inbox):
        self.root = Path(folder)
        self.inbox = inbox
        self.index = self.root/"received.json"
        self._records = None
        self.drafts = {}
        self.pool = RuntimePool("127.0.0.1", "127.0.0.1")
        self.lock = asyncio.Lock()

    @property
    def records(self):
        if self._records is None:
            guard_location(self.index)
            raw = read_json(self.index.read_bytes()) if self.index.exists() else {}
            require(len(raw) <= 400, "分享记录数量异常。")
            try:
                for key, item in raw.items():
                    require(isinstance(item, dict) and ident(key, IDENT) == item["id"]
                            and key == digest((item["base"] + "/s/" + ident(item["work"])).encode())[:16]
                            and isinstance(item["latest"], dict) and isinstance(item["policy"], dict)
                            and type(item["subscribed"]) is bool and type(item["stopped"]) is bool
                            and isinstance(item["copies"], list) and len(item["copies"]) <= 100)
                    ident(item["hash"], HEX)
                    decode(item["key"], 256)
                    for copy in item["copies"]:
                        require(isinstance(copy, dict))
                        ident(copy["id"], IDENT)
                        ident(copy["hash"], HEX)
                    if item.get("link"):
                        base, work, _ = parse_link(item["link"])
                        require((base, work) == (item["base"], item["work"]))
                        ident(item["credential"], TOKEN)
                    else:
                        require(item["stopped"] and not item["subscribed"])
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError("收到的分享索引异常，请核对或恢复备份。") from exc
            self._records = raw
        return self._records

    def _persist(self):
        try:
            atomic(self.index, encoded(self.records))
        except OSError:
            self._records = None
            raise

    def _entry(self, key):
        require(ident(key, IDENT) in self.records, "找不到本机分享记录。")
        return self.records[key]

    def _dir(self, key, copy):
        return self.root/"copies"/ident(key, IDENT)/ident(copy, IDENT)

    def _manifest(self, rec, copy=None):
        current = copy or rec.get("current")
        if not current:
            return None
        file = self.root/"manifests"/(ident(current, IDENT)+".json")
        package = read_json(file.read_bytes())
        info, sha = verify(package, rec["work"], rec["key"])
        require(any(c["id"] == current and c["hash"] == sha for c in rec["copies"]),
                "本地版本索引不一致，请核对副本。")
        return info

    @staticmethod
    def _public(rec):
        result = {k: rec.get(k) for k in ("id", "base", "work", "latest", "copies", "current", "checked",
                                               "policy", "subscribed", "error", "stopped", "remark")}
        result["localOnly"] = not rec.get("link")
        result["fingerprint"] = digest(decode(rec["key"], 256))[:20].upper()
        return result

    def listing(self):
        records = sorted(self.records.values(), key=lambda r: (-r.get("checked", 0), r["id"]))
        return {"items": [self._public(r) for r in records]}

    def library(self):
        """Minimal local home cards, with no credentials, remote URLs or file paths."""
        rows = []
        for rec in self.records.values():
            m = rec["latest"]
            if not rec.get("current") or m.get("kind") != "web":
                continue
            current = next((c for c in rec["copies"] if c["id"] == rec["current"]), None)
            if current:
                rows.append(dict(id=rec["id"], copy=current["id"], title=current.get("title") or m["title"],
                                 author=current.get("author", m["author"]), revision=current["revision"], size=current["size"],
                                 updated=current["created"], newer=m["revision"] > current["revision"]))
        # The on-disk index is canonicalized by ID, so ties must not rely on insertion order.
        return sorted(rows, key=lambda row: (-row["updated"], row["id"]))

    async def inspect(self, data):
        raw = text(data.get("url"), 1024, True)
        base, work, secret = parse_link(raw)
        key = digest((base + "/s/" + work).encode())[:16]
        old = self.records.get(key)
        cached = self.drafts.get(key)
        known = cached["record"] if cached and cached["record"]["link"] == raw else old
        credential = known["credential"] if known and known.get("link") == raw else ""
        async with Transport(base, credential) as client:
            session = await client.claim(work, secret, text(data.get("password", ""), 64))
        async with Transport(base, session) as client:
            version = await client.check(work, pin=old["key"] if old else "")
        if old:
            self._newer(old, version)
        require(old or len(self.records) < 400, "请先整理已收到的分享。")
        rec = dict(old or {"copies": [], "current": "", "subscribed": False})
        rec.update(id=key, work=work, base=base, link=raw, credential=session, stopped=False,
                   key=version["package"]["key"], latest=summary(version["info"]), hash=version["hash"],
                   policy=version["policy"], checked=int(time.time()), error="")
        if not old:
            rec["notified"] = rec["latest"]["revision"]
        self._cache(rec, version)
        # Bind consent to the exact inspection, even with two tabs or a rotated link.
        token = secrets.token_hex(16)
        self.drafts[key].update(review=token, before=self._baseline(old))
        return dict(item=self._public(rec), files=version["info"]["files"], existing=bool(old), review=token)

    @staticmethod
    def _baseline(rec):
        if rec is None:
            return None
        return (rec.get("link"), rec["key"], rec["hash"], rec.get("current"), rec.get("remark"),
                rec.get("subscribed"), rec["stopped"], tuple(c["id"] for c in rec["copies"]))

    def _cache(self, rec, version):
        self.prune()
        if len(self.drafts) >= 8:
            self.drafts.pop(next(iter(self.drafts)))
        self.drafts[rec["id"]] = dict(record=rec, version=version, at=time.monotonic())

    def prune(self):
        self.drafts = {k: v for k, v in self.drafts.items() if v["at"] > time.monotonic()-1800}

    def _reviewed(self, data, *, required=False):
        self.prune()
        key = ident(data.get("id"), IDENT)
        require(key in self.drafts, "确认已过期，请重新检查链接。")
        draft = self.drafts[key]
        if required or "review" in data:
            require(draft.get("review") and draft["review"] == data.get("review")
                    and draft["before"] == self._baseline(self.records.get(key)),
                    "确认信息已变化，请重新验证链接。")
        rec = dict(draft["record"])
        require(key in self.records or len(self.records) < 400, "请先整理已收到的分享。")
        if key in self.records:
            current = self.records[key]
            require(current["key"] == rec["key"] and current["latest"]["revision"] <= rec["latest"]["revision"],
                    "分享已变化，请重新检查。")
            rec.update(copies=current["copies"], current=current["current"])
            if "runtimePort" in current:
                rec["runtimePort"] = current["runtimePort"]
        rec["remark"] = text(data.get("remark", rec.get("remark", "")), 140)
        rec["subscribed"] = bool(data.get("subscribe") is True and rec["policy"]["follow"])
        rec["notified"] = rec["latest"]["revision"]
        return rec

    def remember(self, data):
        rec = self._reviewed(data)
        self.records[rec["id"]] = rec
        self._persist()
        return self._public(rec)

    async def import_copy(self, data, progress):
        """First save, link and optional subscription commit together on success."""
        require(data.get("confirm") is True, "请确认导入并保存。")
        rec = self._reviewed(data, required=True)
        require(not rec["copies"], "已有本机副本，请在分享详情中核对更新。")
        require(rec["policy"]["download"], "作者未允许保存或下载。")
        progress("正在核对导入版本", 0, rec["latest"]["size"])
        async with Transport(rec["base"], rec["credential"]) as client:
            version = await client.check(rec["work"], pin=rec["key"])
        require(version["hash"] == rec["hash"] and version["policy"]["download"]
                and version["policy"]["follow"] == rec["policy"]["follow"],
                "版本或权限已变化，请重新验证链接。")
        rec.update(policy=version["policy"], checked=int(time.time()))
        saved = await self._save(rec, version, dict(hash=rec["hash"], confirm=True), progress)
        self.drafts.pop(rec["id"], None)
        return saved

    @staticmethod
    def _newer(rec, version):
        old, new = rec["latest"], version["info"]
        require(new["kind"] == old["kind"] and (rec["policy"]["follow"] and new["revision"] > old["revision"] or
                new["revision"] == old["revision"] and version["hash"] == rec["hash"]),
                "站点返回的版本比本地记录旧或不一致，已停止同步。")

    async def check(self, key, *, full=False, notify=False):
        rec = self._entry(key)
        require(not rec["stopped"], "链接已失效，请联系分享者并重新接收。")
        try:
            async with Transport(rec["base"], rec["credential"]) as client:
                version = await client.check(rec["work"], pin=rec["key"], known=None if full else rec["hash"],
                                             minimum=0 if full else rec["latest"]["revision"])
            if version:
                self._newer(rec, version)
                rec.update(latest=summary(version["info"]), hash=version["hash"], policy=version["policy"])
                self._cache(rec, version)
            else:
                # A renewal can move the expiry without publishing new content.
                rec["policy"] = client.policy
            rec.update(checked=int(time.time()), error="")
            self._persist()
        except Unauthorized:
            rec.update(stopped=True, subscribed=False, error="链接已失效，已保存的副本可继续使用。")
            self._persist()
            raise
        except (OSError, ValueError, asyncio.TimeoutError):
            rec["error"] = "检查未完成，请确认来源、网络和版本。"
            self._persist()
            raise
        if notify and rec.get("subscribed") and rec["latest"]["revision"] > rec.get("notified", 0):
            latest = rec["latest"]
            rev = latest["revision"]
            title = latest["title"].replace("\n", " ").replace("\r", " ").replace("\t", " ")
            await self.inbox.publish("share-updates", "分享更新", dict(
                externalId=f"{key}-{rev}", title=f"{title} · 有新版本 v{rev}",
                summary="分享中心 → 我收到的 → 查看更新", format="text",
                content=f"{title}\n版本 v{rev}\n\n" + (latest["note"] or "作者发布了新版本。")
                        + "\n\n在电脑的分享中心确认后再更新，原副本会保留。"))
            rec["notified"] = rev
            self._persist()
        return version

    async def poll(self):
        for key in list(self.records):
            if self.lock.locked():
                return
            async with self.lock:
                rec = self.records.get(key)
                if not rec or not rec.get("subscribed") or rec.get("stopped"):
                    continue
                try:
                    await asyncio.wait_for(self.check(key, notify=True), timeout=18)
                except (OSError, KeyError, ValueError, asyncio.TimeoutError):
                    continue

    @staticmethod
    def _modified(folder, info):
        expected = {r["path"]: r for r in info["files"]}
        paths, changes = [folder], []
        count = 0
        while paths and len(changes) < 100:
            parent = paths.pop()
            if not _folder_ok(parent):
                changes.append("目录不可用")
                continue
            for path in parent.iterdir():
                count += 1
                if count > 12000 or len(changes) >= 100:
                    return changes + ["其余差异请在本机文件夹核对"]
                name = path.relative_to(folder).as_posix()
                if path.is_dir() and _folder_ok(path):
                    paths.append(path)
                else:
                    row = expected.pop(name, None)
                    if row is None or not _same(path, row):
                        changes.append(("修改或不可读 · " if row else "新增 · ") + name)
        return changes + ["缺少 · "+k for k in list(expected)[:100-len(changes)]]

    async def diff(self, key):
        rec = self._entry(key)
        v = await self.check(key, full=True, notify=True)
        old = await asyncio.to_thread(self._manifest, rec)
        dirty = bool(old and await asyncio.to_thread(changed, self._dir(key, rec["current"]), old))
        local = []
        if dirty:
            try:
                local = await asyncio.to_thread(self._modified, self._dir(key, rec["current"]), old)
            except (OSError, RuntimeError):
                local = ["部分目录无法读取"]
        return dict(item=self._public(rec), files=v["info"]["files"], hash=v["hash"], dirty=dirty, local=local,
                    **changes(old, v["info"]))

    async def save(self, key, data, progress):
        rec = self._entry(key)
        version = await self.check(key, full=True)
        return await self._save(rec, version, data, progress)

    async def _save(self, rec, version, data, progress):
        key = rec["id"]
        require(version["policy"]["download"], "作者未允许保存或下载。")
        require(data.get("hash") == version["hash"] and data.get("confirm") is True,
                "请核对最新版本和文件范围后再确认。")
        old = await asyncio.to_thread(self._manifest, rec)
        if old:
            old_path = self._dir(key, rec["current"])
            dirty = await asyncio.to_thread(changed, old_path, old)
            require(not dirty or data.get("separate") is True, "发现本地改动，请选择另存副本。")
            if not dirty and old["revision"] == version["info"]["revision"]:
                return {"item": self._public(rec), "downloaded": 0, "bytes": 0}
        manifest = version["info"]
        available = {f["sha256"]: old_path/f["path"] for f in old["files"]} if old else {}
        copy = secrets.token_hex(8)
        target = self._dir(key, copy)
        scratch = target.with_name("incoming-"+copy)
        require(len(rec["copies"]) < 100, "本机已保存 100 份版本，请先整理。")
        scratch.mkdir(parents=True)
        cache = self.root/"resume"
        guard_location(cache)
        cache.mkdir(exist_ok=True)
        guard_location(cache)
        for path in cache.glob("*.part"):
            if HEX.fullmatch(path.stem) and not path.is_symlink() and path.is_file():
                if path.stat().st_mtime < time.time()-86400:
                    path.unlink(missing_ok=True)
        pending = {}
        done = downloaded = received = 0
        total = rec["latest"]["size"]
        try:
            credit = 0
            seen = set(available)
            for row in manifest["files"]:
                sha = row["sha256"]
                if sha not in seen:
                    seen.add(sha)
                    part = cache/(digest((key+version["hash"]+sha).encode())+".part")
                    if not part.is_symlink() and part.is_file() and part.resolve() == part:
                        meta = part.stat()
                        if meta.st_nlink == 1 and meta.st_size <= row["size"]:
                            credit += meta.st_size
            require(_folder_ok(scratch) and shutil.disk_usage(scratch).free > total - credit + 16*1024**2,
                    "本机暂存空间不足或目录无效。")
            async with Transport(rec["base"], rec["credential"]) as client:
                for index, row in enumerate(manifest["files"]):
                    progress("核对与保存副本", done, total)
                    dest = scratch/row["path"]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    sha = row["sha256"]
                    reused = sha in available and await asyncio.to_thread(_duplicate, available[sha], dest, row)
                    if not reused:
                        part = cache/(digest((key+version["hash"]+sha).encode())+".part")
                        amount = await client.fetch(rec["work"], version["hash"], index, row, dest,
                                                    lambda n: progress("下载与校验", done+n, total),
                                                    partial=part)
                        pending[dest] = part
                        received += amount
                        downloaded += int(amount > 0 or not row["size"])
                    available[sha] = dest
                    done += row["size"]
                latest = await client.check(rec["work"], pin=rec["key"], known=version["hash"],
                                            minimum=manifest["revision"])
                require(latest is None and client.policy["download"], "下载期间版本或权限已变化，请重新检查。")
            require(not await asyncio.to_thread(changed, scratch, manifest), "副本校验失败，旧文件已保留。")
            if old and not data.get("separate"):
                require(not await asyncio.to_thread(changed, old_path, old), "原文件发生变化，请重新确认。")
            progress("保存本机版本", total, total)
            atomic(self.root/"manifests"/(copy+".json"), encoded(version["package"]))
            scratch.rename(target)
            item = dict(id=copy, hash=version["hash"], revision=manifest["revision"],
                        title=manifest["title"], author=manifest["author"], size=total, created=int(time.time()))
            self.records[key] = dict(rec, current=copy, copies=[item, *rec["copies"]])
            try:
                self._persist()
            except OSError:
                # Only remove the freshly created, verified version. Preserve concurrent user changes.
                if not await asyncio.to_thread(changed, target, manifest):
                    target.rename(scratch)
                    (self.root/"manifests"/(copy+".json")).unlink(missing_ok=True)
                raise
            return dict(item=self._public(self.records[key]), downloaded=downloaded, bytes=received)
        finally:
            if _folder_ok(scratch):
                # On interruption retain only verified network blobs under opaque names.
                for dest, part in pending.items():
                    try:
                        if dest.is_file() and dest.resolve() == dest and _folder_ok(cache) and not part.exists():
                            dest.rename(part)
                    except OSError:
                        pass
                shutil.rmtree(scratch, ignore_errors=True)

    async def open(self, key, data):
        rec = self._entry(key)
        copy = ident(data.get("copy") or rec["current"], IDENT)
        require(any(c["id"] == copy for c in rec["copies"]))
        path = self._dir(key, copy)
        require(_folder_ok(path), "找不到已保存的副本。")
        if data.get("folder") is True:
            if sys.platform == "win32":
                os.startfile(str(path))
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
            return {"folder": str(path)}
        info = await asyncio.to_thread(self._manifest, rec, copy)
        require(info["kind"] == "web", "请从所在文件夹查看这份文件。")
        require(not await asyncio.to_thread(changed, path, info),
                "这份副本有本地修改，请在文件夹中自行核对后使用。")
        def available():
            return (any(c["id"] == copy for c in self.records.get(key, {}).get("copies", []))
                    and _folder_ok(path))
        content = Content(info, lambda row: path/row["path"], available, imported=True)
        host = "q" + digest((key+"."+rec["key"]).encode())[:32] + ".localhost"
        port = rec.get("runtimePort", 0)
        url, assigned = await self.pool.start_import(key, copy, content, host, port)
        if not port:
            rec["runtimePort"] = assigned
            try:
                self._persist()
            except OSError:
                await self.pool.close()
                raise
        return {"url": url}

    async def local(self, action, data):
        key = data.get("id")
        rec = self._entry(key)
        if action == "open":
            return await self.open(key, data)
        if action == "link":
            require(rec.get("link") and not rec.get("stopped"), "该来源链接已移除或失效。")
            return {"url": rec["link"]}
        if action == "subscribe":
            require(rec["policy"]["follow"] and not rec["stopped"], "此链接不能订阅。")
            rec["subscribed"] = data.get("enabled") is True
            rec["notified"] = rec["latest"]["revision"]
        elif action == "remark":
            rec["remark"] = text(data.get("remark", ""), 140)
        elif action == "restore":
            copy = ident(data.get("copy"), IDENT)
            info = await asyncio.to_thread(self._manifest, rec, copy)
            require(not await asyncio.to_thread(changed, self._dir(key, copy), info),
                    "这份副本存在修改，已保留在本机，未切换。")
            rec["current"] = copy
        elif action == "remove-copy":
            require(data.get("confirm") is True)
            copy = ident(data.get("copy"), IDENT)
            require(any(c["id"] == copy for c in rec["copies"]))
            path = self._dir(key, copy)
            if path.exists():
                info = await asyncio.to_thread(self._manifest, rec, copy)
                require(not await asyncio.to_thread(changed, path, info),
                        "该版本有本机改动，未删除。请先在所在文件夹妥善保存改动。")
                require(_folder_ok(path))
                await asyncio.to_thread(shutil.rmtree, path)
            rec["copies"] = [c for c in rec["copies"] if c["id"] != copy]
            if rec["current"] == copy:
                rec["current"] = ""
            self.drafts.pop(key, None)
            self._persist()
            await self.pool.reap()
            (self.root/"manifests"/(copy+".json")).unlink(missing_ok=True)
            return {}
        elif action == "forget":
            require(data.get("confirm") is True)
            self.drafts.pop(key, None)
            if rec["copies"]:
                rec.pop("link", None)
                rec.pop("credential", None)
                rec.update(subscribed=False, stopped=True, error="已移除在线链接，本机副本仍可使用。")
            else:
                del self.records[key]
        else:
            raise ValueError("未知的接收操作。")
        self._persist()
        if action == "forget":
            await self.pool.reap()
        return {}
