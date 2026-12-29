"""Describe and stream the mobile view of an explicitly shared static project."""

from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import threading
import time

from aiohttp import web

from static_apps import _excluded, _locate, _mime, _PRIVATE_FOLDERS, _unsafe


MAX_FILES = 6000
MAX_FILE = 256 * 1024**2
MAX_TOTAL = 4 * 1024**3
MAX_MANIFEST = 2 * 1024**2
_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
_CHANGED = "项目内容已变化，请重新同步。"
_CACHE_SECONDS = 1800


def _safe_path(relative):
    if (not isinstance(relative, str) or not 0 < len(relative) <= 4096
            or any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in relative)):
        return False
    # Android String.length() counts UTF-16 code units.
    return len(relative.encode("utf-16-le")) <= 8192 and not any(
        _unsafe(part) or part.lower() == "qitai.json" for part in relative.split("/")
    )


def _ordinary(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & _HIDDEN)


def _directory(path):
    info = path.lstat()
    return (stat.S_ISDIR(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _paths(config):
    """Prune before descending. Final file permissions still come from _locate."""
    if config["scope"] == "single":
        yield Path(config["path"]).name
        return
    root = Path(config["root"])
    pending = [root]
    visited = 0
    while pending:
        folder = pending.pop()
        if not _directory(folder) or folder.resolve(strict=True) != folder:
            raise ValueError(_CHANGED)
        with os.scandir(folder) as entries:
            for entry in entries:
                visited += 1
                if visited > 50000:
                    raise ValueError("项目目录过大，请选择精简的网页发布目录。")
                if (_unsafe(entry.name) or entry.name.lower() == "qitai.json"
                        or entry.name.lower() in _PRIVATE_FOLDERS):
                    continue
                info = entry.stat(follow_symlinks=False)
                if getattr(info, "st_file_attributes", 0) & _HIDDEN:
                    continue
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                if _excluded(config, relative):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                elif stat.S_ISREG(info.st_mode) and _mime(config, path.suffix.lower()):
                    yield relative


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def _links(site, items):
    targets = {Path(i["config"]["path"]): i["id"] for i in items
               if i["kind"] == "static" and i.get("shared") is True}
    return {alias[1:]: targets[Path(path)] for alias, path in site.get("links", {}).items()
            if alias.startswith("/") and _safe_path(alias[1:]) and Path(path) in targets}


class OfflineSource:
    def __init__(self, profiles):
        self.profiles = profiles
        self._cache = OrderedDict()
        self._lock = threading.Lock()

    def _rules(self, item):
        if item.get("shared") is not True or item.get("kind") != "static":
            raise ValueError("仅支持下载已共享的静态项目。")
        config = item["config"]
        site = self.profiles.site(config)
        root = Path(config["root"])
        if (config["scope"] not in ("folder", "single")
                or not all(_directory(p) for p in reversed((root, *root.parents)))
                or root.resolve(strict=True) != root
                or Path(config["path"]).parent != root or (config.get("restricted") and "allow" not in site)):
            raise ValueError("此项目入口或访问规则不可用。")
        # A URL rewrite is not an additional downloadable file.
        return dict(config, spa=False, allow=site.get("allow")), site

    def _digest(self, path, stream, info):
        """Keep only hash metadata, never retain a project's media in RAM."""
        key = _stamp(info)
        cacheable = info.st_size >= 1024**2
        if cacheable:
            with self._lock:
                record = self._cache.get(path)
                # Some filesystems preserve both timestamps on an in-place copy.
                if record and record[0] == key and time.monotonic() < record[2]:
                    self._cache.move_to_end(path)
                    return record[1]
        digest = hashlib.sha256()
        remaining = info.st_size
        while remaining:
            chunk = stream.read(min(1024**2, remaining))
            if not chunk:
                raise ValueError(_CHANGED)
            remaining -= len(chunk)
            digest.update(chunk)
        value = digest.hexdigest()
        if cacheable:
            with self._lock:
                self._cache[path] = (key, value, time.monotonic() + _CACHE_SECONDS)
                self._cache.move_to_end(path)
                if len(self._cache) > 2 * MAX_FILES:
                    self._cache.popitem(last=False)
        return value

    def _asset(self, config, site, relative):
        if not _safe_path(relative) or "/" + relative in site.get("links", {}):
            raise web.HTTPNotFound()
        parent = Path(config["root"])
        for part in relative.split("/")[:-1]:
            parent = parent / part
            if not _directory(parent):
                raise web.HTTPNotFound()
        resource = _locate("/" + relative, config)
        if resource.resolve(strict=True).relative_to(config["root"]).as_posix() != relative:
            raise web.HTTPNotFound()
        info = resource.lstat()
        if not _ordinary(info):
            raise web.HTTPNotFound()
        if info.st_size > MAX_FILE:
            raise ValueError("离线单个文件不能超过 256 MiB。")
        script = site.get("mobile", {}).get(relative)
        if script:
            # Both the source and the local adapter may change between checks.
            data, mime = self.profiles.adapt(resource, script)
            if len(data) > MAX_FILE:
                raise ValueError("适配后的文件超过 256 MiB。")
            return dict(path=relative, size=len(data), mime=mime,
                        sha256=hashlib.sha256(data).hexdigest()), io.BytesIO(data)

        stream = resource.open("rb")
        try:
            opened = os.fstat(stream.fileno())
            if not _ordinary(opened) or not os.path.samestat(info, opened) or info.st_size != opened.st_size:
                raise ValueError(_CHANGED)
            digest = self._digest(resource, stream, opened)
            if _stamp(os.fstat(stream.fileno())) != _stamp(opened) or _stamp(resource.lstat()) != _stamp(info):
                raise ValueError(_CHANGED)
            stream.seek(0)
            mime = _mime(config, resource.suffix.lower()).split(";")[0]
            return dict(path=relative, size=info.st_size, mime=mime, sha256=digest), stream
        except BaseException:
            stream.close()
            raise

    def manifest(self, item, nonce, items=()):
        """Generate a deterministic file list for signing with the caller's fresh nonce."""
        try:
            config, site = self._rules(item)
            entry = Path(config["path"]).name
            files = []
            total = 0
            for relative in _paths(config):
                try:
                    meta, stream = self._asset(config, site, relative)
                except web.HTTPNotFound:
                    continue
                stream.close()
                total += meta["size"]
                files.append(meta)
                if len(files) > MAX_FILES or total > MAX_TOTAL:
                    raise ValueError("离线项目最多包含 6000 个文件，总计 4 GiB。")
            if not any(row["path"] == entry for row in files):
                raise ValueError("找不到可下载的项目入口。")
            files.sort(key=lambda row: row["path"])
            result = dict(schema=1, id=item["id"], name=item["name"], port=item["port"], nonce=nonce,
                          entry=entry, spa=config["scope"] == "folder" and item["config"].get("spa") is True,
                          files=files, links=_links(site, items))
            if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_MANIFEST:
                raise ValueError("离线项目清单不能超过 2 MiB。")
            return result
        except (OSError, RuntimeError, UnicodeError) as exc:
            raise ValueError("暂时无法生成离线项目清单，请检查文件。") from exc

    def stream(self, item, path, sha256):
        """Recheck current policy and digest. Caller owns the returned binary stream."""
        if not isinstance(sha256, str) or not re.fullmatch("[0-9a-f]{64}", sha256):
            raise ValueError("无效的项目文件校验值。")
        try:
            config, site = self._rules(item)
            meta, stream = self._asset(config, site, path)
        except (OSError, RuntimeError, UnicodeError, web.HTTPNotFound) as exc:
            raise ValueError("项目文件不可用，请重新同步。") from exc
        if meta["sha256"] != sha256:
            stream.close()
            raise ValueError(_CHANGED)
        return meta["size"], stream
