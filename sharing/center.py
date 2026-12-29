"""Local desktop API. The visitor and Android clients never receive this authority."""
import asyncio
import logging
import secrets
import shutil
import sqlite3
import time

from aiohttp import web

from .protocol import CHUNK, IDENT, MAX_FILE, MAX_FILES, MAX_TOTAL, guard_location, ident, require, valid_path
from .nearby import Nearby
from .publisher import Publisher
from .receiver import Receiver

BACKGROUND = {"review", "publish", "refresh", "receive/diff", "receive/save", "receive/import", "receive/inspect"}


class Job:
    def __init__(self):
        self.status = dict(stage="准备中", done=0, total=0, finished=False)
        self.cancelled = False
        self.at = time.monotonic()
        self.task = None

    def progress(self, label, done, total):
        require(not self.cancelled, "操作已取消，原有内容保留。")
        self.status = dict(stage=label, done=done, total=total, finished=False)

    async def run(self, operation):
        try:
            result = await operation
            self.status = dict(finished=True, result=result)
        except ValueError as exc:
            self.status = dict(finished=True, error=str(exc)[:250])
        except (OSError, KeyError, TypeError, sqlite3.Error, web.HTTPException):
            self.status = dict(finished=True, error="操作未完成，请检查本机文件、连接和磁盘空间。")
        except Exception as exc:
            logging.warning("Share job failed: %s", type(exc).__name__)
            self.status = dict(finished=True, error="分享操作未完成，请稍后重试。")
        finally:
            self.at = time.monotonic()


class ShareCenter:
    def __init__(self, hub, addresses):
        self.root = hub.lib.path.parent.resolve()/"sharing"
        self.nearby = Nearby()
        self.author = Publisher(self.root, hub.lib, addresses)
        self.reader = Receiver(self.root, hub.inbox)
        self.jobs, self.uploads = {}, {}
        self.background = None
        self.receiving = asyncio.Lock()
        self.failure = ""

    def _guard(self):
        guard_location(self.root)
        for name in ("publisher.json", "received.json", "publisher.pem", "direct", "manifests",
                     "copies", "resume", "uploads", "selections", "scratch"):
            if (self.root/name).is_symlink():
                raise ValueError("分享数据中有意外链接，请检查备份。")
            if (self.root/name).exists():
                guard_location(self.root/name)

    async def start(self):
        try:
            self._guard()
            async with self.author.lock:
                await self.author.restore()
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
            # A damaged optional station must never prevent access to the existing library.
            self.failure = "无法载入分享站设置，请检查本机分享数据。"
        self.background = asyncio.create_task(self._scheduled(), name="qitai-share-subscriptions")

    async def _scheduled(self):
        await asyncio.sleep(15)
        while True:
            try:
                self._guard()
                self._prune()
                async with self.author.lock:
                    self.author.prune()
                    await self.author.previews.reap()
                    await self.author.restore()
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                logging.warning("Share settings unavailable. Retrying later.")
            try:
                self._guard()
                self.reader.prune()
                await self.reader.pool.reap()
                await self.reader.poll()
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                logging.warning("Share check incomplete. Retrying later.")
            await asyncio.sleep(300)

    async def close(self):
        if self.background:
            self.background.cancel()
            await asyncio.gather(self.background, return_exceptions=True)
            self.background = None
        for job in self.jobs.values():
            job.cancelled = True
        if self.jobs:
            await asyncio.gather(*(j.task for j in self.jobs.values()), return_exceptions=True)
        self.jobs.clear()
        for key in list(self.uploads):
            self._drop(key)
        self.nearby.close()
        await self.reader.pool.close()
        await self.author.close()

    def _drop(self, key):
        value = self.uploads.pop(ident(key, IDENT), None)
        if value:
            shutil.rmtree(value["folder"], ignore_errors=True)

    def _prune(self):
        t = time.monotonic()
        for key, job in list(self.jobs.items()):
            if job.status["finished"] and job.at < t-900:
                self.jobs.pop(key, None)
        # Large directory manifests must not accumulate in memory after repeated reviews.
        completed = sorted((j.at, key) for key, j in self.jobs.items() if j.status["finished"])
        for _, key in completed[:-12]:
            self.jobs.pop(key, None)
        for key, value in list(self.uploads.items()):
            if not value["busy"] and value["at"] < t-3600:
                self._drop(key)
        for token, directory in (("scratch", self.author.drafts), ("uploads", self.uploads)):
            for path in (self.root/token).glob("*"):
                if (IDENT.fullmatch(path.name) and path.name not in directory
                        and path.resolve() == path and path.stat().st_mtime < time.time()-86400):
                    shutil.rmtree(path, ignore_errors=True)

    async def upload(self, request):
        self._guard()
        async with self.receiving:
            key = ident(request.query.get("id"), IDENT)
            batch = self.uploads.get(key)
            require(batch is not None and not batch["busy"], "请重新选取文件。")
            relative = request.query.get("path")
            require(valid_path(relative), "已拒绝敏感文件、路径或不受支持的文件名。")
            size = request.content_length
            require(size is not None and 0 <= size <= MAX_FILE and batch["size"]+size <= MAX_TOTAL
                    and len(batch["files"]) < MAX_FILES, "单个文件最多 1 GiB，整份分享最多 4 GiB 和 6000 个文件。")
            require(shutil.disk_usage(batch["folder"]).free > size+16*1024**2, "本机暂存空间不足。")
            target = batch["folder"]/secrets.token_hex(12)
            count = 0
            batch["busy"] = True
            try:
                with target.open("xb") as stream:
                    async for chunk in request.content.iter_chunked(CHUNK):
                        count += len(chunk)
                        require(count <= size)
                        await asyncio.to_thread(stream.write, chunk)
                require(count == size, "文件传输中断。")
                batch["files"].append(dict(file=target, path=relative, size=size))
                batch["size"] += size
                return {"count": len(batch["files"])}
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            finally:
                batch.update(busy=False, at=time.monotonic())

    async def handle(self, action, data):
        if action == "sharing/job":
            key = ident(data.get("id"), IDENT)
            require(key in self.jobs, "操作记录已过期，请刷新分享中心。")
            job = self.jobs[key]
            if data.get("cancel") is True:
                job.cancelled = True
            return job.status
        self._guard()
        if action == "sharing/status":
            warnings = []
            try:
                publishing = self.author.status()
            except (OSError, ValueError, KeyError, TypeError):
                publishing = dict(sites=[], items=[])
                warnings.append("无法读取发布记录，请检查本机分享数据。")
            try:
                received = self.reader.listing()["items"]
            except (OSError, ValueError, KeyError, TypeError):
                received = []
                warnings.append("无法读取收到的分享，请检查本机分享数据。")
            return {**publishing, "network": await asyncio.to_thread(self.author.available),
                    "received": received, "warning": " ".join(warnings) or self.failure}
        if action == "sharing/scan":
            return await self.nearby.scan(await asyncio.to_thread(self.author.available))
        if action == "sharing/accept":
            return await self.nearby.accept(data.get("id"), data.get("pin"))
        if action == "sharing/hide":
            self.nearby.close()
            return {}
        if action == "sharing/advertise":
            async with self.author.lock:
                work = ident(data.get("work"))
                row = self.author._work(work)

                def lookup():
                    require(self.author._public(row)["state"] == "active", "分享不再有效。")
                    return row["secret"]

                lookup()
                return await self.nearby.advertise(self.author.direct.get(row["site"]), work, lookup)
        if action == "sharing/filter":
            paths = data.get("paths")
            require(isinstance(paths, list) and 0 < len(paths) <= 12000, "请缩小目录范围后再选择。")
            return {"accepted": [i for i, path in enumerate(paths) if valid_path(path)]}
        if action == "sharing/upload-start":
            self._prune()
            require(len(self.uploads) < 4, "暂存批次过多，请先完成其他分享。")
            key = secrets.token_hex(8)
            directory = self.root/"uploads"/key
            directory.mkdir(parents=True)
            self.uploads[key] = dict(folder=directory, files=[], size=0, at=time.monotonic(), busy=False)
            return {"id": key}
        if action == "sharing/upload-clear":
            key = ident(data.get("id"), IDENT)
            require(not self.uploads.get(key, {}).get("busy"))
            self._drop(key)
            return {}
        operation = action.removeprefix("sharing/")
        job = Job()
        if data.get("background") is True and operation in BACKGROUND:
            self._prune()
            require(sum(not j.status["finished"] for j in self.jobs.values()) < 4, "正在处理其他任务，请稍后再试。")
            key = secrets.token_hex(8)
            self.jobs[key] = job
            job.task = asyncio.create_task(job.run(self._run(operation, data, job.progress)))
            return {"job": key}
        return await self._run(operation, data, job.progress)

    async def _run(self, operation, data, progress):
        if operation.startswith("receive/"):
            async with self.reader.lock:
                key = data.get("id")
                if operation == "receive/inspect":
                    return await self.reader.inspect(data)
                if operation == "receive/import":
                    return await self.reader.import_copy(data, progress)
                if operation == "receive/remember":
                    return self.reader.remember(data)
                if operation == "receive/diff":
                    return await self.reader.diff(key)
                if operation == "receive/save":
                    return await self.reader.save(key, data, progress)
                if operation == "receive/check":
                    await self.reader.check(key, notify=True)
                    return self.reader.listing()
                return await self.reader.local(operation[8:], data)
        async with self.author.lock:
            if operation == "bind":
                return await self.author.bind(data)
            if operation == "unbind":
                return await self.author.unbind(data)
            if operation == "refresh":
                return await self.author.refresh()
            if operation == "review":
                if data.get("upload"):
                    key = ident(data.get("upload"), IDENT)
                    batch = self.uploads.get(key)
                    require(batch and batch["files"] and not batch["busy"], "文件还未准备完成。")
                    batch["busy"] = True
                    try:
                        return await self.author.review(data, progress, batch["files"])
                    finally:
                        self._drop(key)
                return await self.author.review(data, progress)
            if operation == "preview":
                return await self.author.preview(data)
            if operation == "discard":
                self.author.discard(data.get("draft"))
                await self.author.previews.reap()
                return {}
            if operation == "publish":
                result = await self.author.publish(data, progress)
                await self.author.previews.reap()
                return result
            if operation == "link":
                return self.author.link(data.get("work"))
            if operation == "manage":
                return await self.author.manage(data)
        raise web.HTTPNotFound()
