"""Desktop-selected JSON inputs and independently cached inbox media."""
import asyncio
from datetime import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import tempfile
from urllib.parse import urlsplit

import aiohttp

from manifest import regular
from static_apps import _DOCUMENTS, _PRIVATE_FILES

MAX_BODY = 512 * 1024
MAX_FILE = 64 * 1024 * 1024
MAX_FILES = 128 * 1024 * 1024
MAX_CACHE = 2 * 1024**3
TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
PRIVATE = tuple(ipaddress.ip_network(x) for x in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "::1/128", "fc00::/7"))


def string(value, limit, field, *, empty=False):
    if not isinstance(value, str) or len(value) > limit or (not value.strip() and not empty) or "\0" in value:
        raise ValueError(f"{field}应为最多 {limit} 个字符的文本。")
    try:
        value.encode()
    except UnicodeError:
        raise ValueError(f"{field}包含无效字符。") from None
    return value.strip()


def encoded(value):
    try:
        result = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(result.encode()) > MAX_BODY:
            raise ValueError()
        return result
    except (TypeError, ValueError, RecursionError):
        raise ValueError("内容必须为有效 JSON，单条消息不超过 512 KiB。") from None


def url(value, *, source=False):
    value = string(value, 4096, "网址")
    try:
        parts = urlsplit(value)
        valid = parts.scheme in ("http", "https") and parts.hostname and parts.username is None and parts.port != 0
    except ValueError:
        valid = False
    if not valid or any(c.isspace() or ord(c) < 32 for c in value) or "\\" in value or "%" in parts.hostname:
        raise ValueError("仅支持不含账号密码的完整 HTTP 或 HTTPS 网址。")
    if source:
        try:
            address = ipaddress.ip_address(parts.hostname)
        except ValueError:
            address = None
        if address is None and re.fullmatch(r"[0-9.]+", parts.hostname):
            raise ValueError("请输入完整的 IP 地址。")
        if address and not (address.is_global and not address.is_multicast or any(address in n for n in PRIVATE)):
            raise ValueError("请选择正常的公网、局域网或本机数据源。")
        if parts.scheme != "https" and not (parts.hostname == "localhost" or
                address and any(address in n for n in PRIVATE)):
            raise ValueError("公网数据源需要 HTTPS。局域网 HTTP 请使用明确的私网 IP。")
    return value


def local_input(raw, *, feed=False):
    value = string(raw, 4096, "文件路径")
    path = Path(value)
    if (not path.is_absolute() or value.startswith(("//", "\\\\")) or not path.name
            or any(part.startswith(".") or ":" in part for part in path.parts[1:])
            or any(ord(c) < 32 for c in value) or (feed and _PRIVATE_FILES.search(path.stem))
            or (feed and path.suffix.lower() != ".json")):
        raise ValueError("请选择本机普通文件，不能使用隐藏目录、私有配置或网络共享。")
    for parent in path.parents:
        if parent.anchor != str(parent) and not regular(parent, directory=True):
            raise ValueError("请检查文件目录，不能使用符号链接或隐藏目录。")
    if not regular(path) or path.resolve() != path:
        raise ValueError("源文件不可用，请检查文件及权限。")
    return path


def _copy_media(cache, path, limit):
    size = path.stat().st_size
    if not 0 < size <= min(MAX_FILE, limit):
        raise ValueError("附件不可为空，单文件上限 64 MiB，每条消息总计不超过 128 MiB。")
    cache.mkdir(exist_ok=True, parents=True)
    if cache.resolve() != cache:
        raise ValueError("请检查本地消息缓存目录。")
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        received = 0
        with path.open("rb") as src, tmp.open("wb") as dst:
            for block in iter(lambda: src.read(256 * 1024), b""):
                received += len(block)
                if received > size:
                    raise ValueError("附件在复制期间已改变，请重试。")
                digest.update(block)
                dst.write(block)
        if received != size:
            raise ValueError("附件在复制期间已改变，请重试。")
        ident = digest.hexdigest()
        dest = cache / ident
        if not regular(dest) or dest.stat().st_size != size:
            if size + sum(p.stat().st_size for p in cache.iterdir() if re.fullmatch("[0-9a-f]{64}", p.name)) > MAX_CACHE:
                raise ValueError("私有附件缓存已达到 2 GiB，请清理旧附件后重试。")
            os.replace(tmp, dest)
        return ident, size
    finally:
        tmp.unlink(missing_ok=True)


def attachments(cache, values, allow_local):
    if not isinstance(values, list) or len(values) > 20:
        raise ValueError("请提供最多 20 个附件。")
    result, budget = [], MAX_FILES
    for obj in values:
        if not isinstance(obj, dict):
            raise ValueError("请检查附件信息。")
        if "path" in obj:
            if not allow_local or "url" in obj:
                raise ValueError("只有电脑主人可直接选择本机附件。")
            path = local_input(obj["path"])
            mime = _DOCUMENTS.get(path.suffix.lower(), "").split(";")[0]
            if not mime or mime.startswith("text") or mime == "image/svg+xml":
                raise ValueError("附件只接受常见图片、音视频和 PDF 文件。")
            kind = "pdf" if mime == "application/pdf" else mime.split("/")[0]
            sha, size = _copy_media(cache, path, budget)
            budget -= size
            row = dict(type=kind, mime=mime, size=size, sha256=sha)
            default = path.name
        else:
            if obj.get("type") not in ("image", "video", "audio", "pdf"):
                raise ValueError("附件类型必须是图片、视频、音频或 PDF。")
            row = dict(type=obj["type"], url=url(obj.get("url")))
            default = obj["type"]
        name = string(obj.get("name") or default, 255, "附件名")
        if any(c in name for c in "/\\:\r\n"):
            raise ValueError("附件名不能包含路径。")
        result.append(dict(row, name=name))
    return result


class Resolver(aiohttp.abc.AbstractResolver):
    """Inspect the addresses passed to the actual connector. Do not follow redirects."""
    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        records = await asyncio.get_running_loop().getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
        answers = []
        for af, _, proto, _, sock in records:
            addr = ipaddress.ip_address(sock[0])
            if (host == "localhost" and addr.is_loopback or
                    host != "localhost" and addr.is_global and not addr.is_multicast):
                answers.append(dict(hostname=host, host=sock[0], port=port, family=af, proto=proto,
                                    flags=socket.AI_NUMERICHOST))
        if not answers:
            raise OSError("当前数据源地址无效。")
        return answers

    async def close(self):
        pass


def _read_file(raw):
    with local_input(raw, feed=True).open("rb") as stream:
        return stream.read(MAX_BODY + 1)


async def read_source(job):
    if job["kind"] == "message":
        return job["message"]
    if job["kind"] == "file":
        content = await asyncio.to_thread(_read_file, job["target"])
    else:
        target = url(job["target"], source=True)
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=Resolver()),
                timeout=aiohttp.ClientTimeout(total=15), cookie_jar=aiohttp.DummyCookieJar(),
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                trust_env=False, auto_decompress=False) as client:
            async with client.get(target, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError("数据源未返回正常响应。")
                content = bytearray()
                async for block in response.content.iter_chunked(32768):
                    content.extend(block)
                    if len(content) > MAX_BODY:
                        break
    if len(content) > MAX_BODY:
        raise ValueError("单次数据源内容请控制在 512 KiB 以内。")
    try:
        value = json.loads(content.decode("utf-8-sig"))
    except (UnicodeError, RecursionError, ValueError):
        raise ValueError("数据源应提供 UTF-8 JSON。") from None
    if isinstance(value, dict) and "title" in value and "content" in value:
        return value
    return {"title": job["name"], "format": "json", "content": value}


def schedule(data, ident, project):
    if data.get("kind") not in ("message", "file", "http"):
        raise ValueError("请选择定时消息或数据源类型。")
    times, days = data.get("times"), data.get("days")
    if not isinstance(times, list) or not 1 <= len(times) <= 48 or any(
            not isinstance(t, str) or not TIME.fullmatch(t) for t in times):
        raise ValueError("请设置每天的发送时间，最多 48 个，格式为 08:30。")
    if not isinstance(days, list) or not 1 <= len(days) <= 7 or any(
            type(d) is not int or not 1 <= d <= 7 for d in days):
        raise ValueError("请勾选每周执行的日期。")
    if type(data.get("enabled", True)) is not bool:
        raise ValueError("请检查自动发送开关。")
    job = dict(id=ident, project=project, name=string(data.get("name"), 100, "计划名称"),
               kind=data["kind"], target="", message={}, times=sorted(set(times)), days=sorted(set(days)),
               enabled=data.get("enabled", True), lastRun=0, lastStatus="idle", lastError="", attempts=0, nextRetry=0)
    if job["kind"] == "message":
        if not isinstance(data.get("message"), dict):
            raise ValueError("请填写消息内容。")
        job["message"] = data["message"]
    elif job["kind"] == "file":
        job["target"] = str(local_input(data.get("target"), feed=True))
    else:
        job["target"] = url(data.get("target"), source=True)
    return job


def due_slot(job, now):
    """Local wall-clock recurrence. Catch up only the latest missed slot for today."""
    dt = datetime.fromtimestamp(now)
    if not job["enabled"] or dt.isoweekday() not in job["days"]:
        return ""
    times = [t for t in job["times"] if t <= dt.strftime("%H:%M")]
    if not times:
        return ""
    return f"{dt:%Y-%m-%d}T{max(times)}"
