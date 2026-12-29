"""Outgoing requests to user-selected stations. No local device credentials."""
import asyncio
import hashlib
import os
from pathlib import Path

import aiohttp

from .delivery import open_regular
from .origins import PublicResolver, origin
from .protocol import (CHUNK, HEX, MAX_RESPONSE, TOKEN, encoded, ident, number,
                       ordinary, read_json, require, verify)


class Unauthorized(ValueError):
    pass


class TransferInterrupted(ValueError):
    """Network loss during an authenticated file GET; no authorization or integrity failures."""


class Transport:
    def __init__(self, base, credential=""):
        self.base = origin(base)
        self.policy = {}
        self.retry_budget = 12
        self.headers = {"X-Qitai-Share": "1", "Accept-Encoding": "identity"}
        if credential:
            self.headers["Authorization"] = "Bearer " + ident(credential, TOKEN)

    async def __aenter__(self):
        self.session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=PublicResolver(), limit=5),
            trust_env=False, cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
            headers=self.headers, timeout=aiohttp.ClientTimeout(total=90, sock_connect=8, sock_read=45))
        return self

    async def __aexit__(self, *args):
        await self.session.close()

    async def _call(self, path, data=None, *, upload=None, receive=None, offset=0):
        args = {"allow_redirects": False}
        if offset:
            args["headers"] = {"Range": f"bytes={offset}-"}
        if data is not None:
            args.update(data=encoded(data), headers={"Content-Type": "application/json"})
        if upload is not None:
            length, sender = upload
            args.update(data=sender, headers={"Content-Type": "application/octet-stream", "Content-Length": str(length)})
        if upload is not None or receive:
            args["timeout"] = aiohttp.ClientTimeout(total=3600, sock_connect=8, sock_read=75)
        method = "PUT" if upload is not None else "POST" if data is not None else "GET"
        try:
            async with self.session.request(method, self.base+path, **args) as response:
                if response.status in (401, 403, 410):
                    raise Unauthorized("访问凭据无效、链接已过期或已被撤销。")
                if response.status == 429:
                    raise ValueError("分享站访问或流量已达上限，请稍后重试。")
                require(not response.headers.get("Content-Encoding"), "分享站返回了不支持的编码。")
                if receive and (response.status == 200 or response.status == 206 and offset):
                    return await receive(response)
                require(response.status in (200, 400) and response.content_type == "application/json",
                        "分享站无法处理请求，请检查站点地址、网络和版本。")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw.extend(chunk)
                    require(len(raw) <= MAX_RESPONSE, "分享站返回的数据超过限制。")
                result = read_json(raw)
                if response.status != 200:
                    msg = result.get("error", "")
                    raise ValueError(msg[:180] if isinstance(msg, str) and msg else "操作失败，请重试。")
                return result
        except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError) as exc:
            if (receive and not isinstance(exc, (aiohttp.ClientSSLError, aiohttp.ServerFingerprintMismatch))
                    and isinstance(exc, (aiohttp.ClientPayloadError, aiohttp.ClientConnectionError,
                                         asyncio.TimeoutError, ConnectionError))):
                raise TransferInterrupted("网络中断，已保留进度。确认原分享仍在线后可重新保存。") from exc
            raise ValueError("无法连接分享站，请检查网络和站点是否在线。") from exc

    async def publisher(self, action, data):
        require(action in ("begin", "commit", "history", "list", "manage", "bind", "abort"))
        return await self._call("/v1/"+action, data)

    async def put(self, work, version, row, src, on_chunk=None):
        path = f'/v1/blob/{ident(work)}/{ident(version, HEX)}/{ident(row["sha256"], HEX)}'
        async def sender():
            with open_regular(src, row["size"]) as body:
                sent = 0
                while block := await asyncio.to_thread(body.read, CHUNK):
                    sent += len(block)
                    require(sent <= row["size"])
                    if on_chunk:
                        on_chunk(sent)
                    yield block
        res = await self._call(path, upload=(row["size"], sender()))
        require(res.get("stored") == row["size"], "未确认文件上传完成。")

    async def claim(self, work, secret, password):
        result = await self._call(f"/s/{ident(work)}/enter",
                                  dict(secret=ident(secret, TOKEN), password=password))
        return ident(result.get("session"), TOKEN)

    async def check(self, work, *, pin="", known=None, minimum=0):
        path = f"/s/{ident(work)}/info"
        if known:
            path += "?known=" + ident(known, HEX)
        result = await self._call(path)
        policy = result.get("policy")
        require(isinstance(policy, dict) and all(type(policy.get(k)) is bool
                for k in ("download", "follow", "password")))
        number(policy.get("expires"), 0, 4102444800)
        number(policy.get("slots"), 0, 10000)
        self.policy = {k: policy[k] for k in ("download", "follow", "password", "expires", "slots")}
        revision = number(result.get("revision"), 1, 10000000)
        if known and known == result.get("hash") and revision == minimum:
            return None
        package = result.get("package")
        info, sha = await asyncio.to_thread(verify, package, work, pin)
        require(sha == result.get("hash") and info["revision"] == revision
                and revision > minimum, "版本回退或内容冲突，已保留本机副本。")
        return dict(info=info, hash=sha, package=package, policy=self.policy)

    async def fetch(self, work, version, index, row, destination, on_chunk=None, *, partial=None):
        count = 0
        for attempt in range(4):
            start = partial.stat().st_size if partial and partial.is_file() and not partial.is_symlink() else 0
            try:
                received = await self._fetch_once(work, version, index, row, destination, on_chunk, partial=partial)
                return min(row["size"], count + received)
            except TransferInterrupted:
                if partial is None or attempt == 3 or self.retry_budget <= 0 or destination.exists():
                    raise
                if partial.is_file() and not partial.is_symlink():
                    count += max(0, partial.stat().st_size-start)
                self.retry_budget -= 1
                await asyncio.sleep(.5 * 2**attempt)

    async def _fetch_once(self, work, version, index, row, destination, on_chunk=None, *, partial=None):
        path = f"/s/{ident(work)}/file/{ident(version, HEX)}/{number(index,0,5999)}"
        part = Path(partial or destination)
        size = row["size"]
        offset = 0
        h = hashlib.sha256()
        if partial and (part.exists() or part.is_symlink()):
            meta = part.lstat()
            require(ordinary(meta) and meta.st_nlink == 1 and part.resolve() == part)
            if 0 < meta.st_size <= size:
                with open_regular(part, meta.st_size) as src:
                    while block := await asyncio.to_thread(src.read, CHUNK):
                        h.update(block)
                        offset += len(block)
                if offset == size and h.hexdigest() == row["sha256"]:
                    part.rename(destination)
                    return 0
            if not offset or offset >= size:
                part.unlink()
                offset, h = 0, hashlib.sha256()

        async def store(response):
            start = offset if response.status == 206 else 0
            if start:
                require(response.headers.get("Content-Range") == f"bytes {start}-{size-1}/{size}",
                        "断点不匹配，请重新检查版本。")
            require(response.content_length == size-start, "文件长度与签名清单不符。")
            if offset and not start:
                part.unlink()
            total, checksum = start, h if start else hashlib.sha256()
            with part.open("ab" if start else "xb") as f:
                if start:
                    current = os.fstat(f.fileno())
                    require(os.path.samestat(meta, current) and current.st_nlink == 1
                            and current.st_size == start and part.resolve() == part)
                async for data in response.content.iter_chunked(CHUNK):
                    total += len(data)
                    require(total <= size)
                    checksum.update(data)
                    await asyncio.to_thread(f.write, data)
                    if on_chunk:
                        on_chunk(total)
                await asyncio.to_thread(f.flush)
            if total != size or checksum.hexdigest() != row["sha256"]:
                part.unlink(missing_ok=True)
                raise ValueError("文件校验失败，旧副本未改变。请重新尝试。")
            if partial:
                part.rename(destination)
            return total-start

        return await self._call(path, receive=store, offset=offset)
