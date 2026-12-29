"""Read-only, per-share file grants. Caller owns visitor/session authorization."""

import io
import json
import os
from pathlib import Path
import re
import zipfile

from aiohttp import web

from offline import (MAX_FILE, MAX_FILES, MAX_MANIFEST, MAX_TOTAL, _directory,
                     _ordinary, _paths, _safe_path, _stamp)
from static_apps import _locate, _mime, _PRIVATE_FILES, _PRIVATE_FOLDERS

_NOT_FOUND = "此文件未公开或已不可用。"
_RESERVED = {"_qitai", "api", "android", "__qitai_enter", "__qitai_progress", "__qitai_sync.js", "health"}
_PRIVATE = re.compile(
    r"(?:^|[-_. ])(?:private|admin|passwd|passwords?|credentials?|secrets?|tokens?|"
    r"keys?|keystore|wallet|cookies?|settings|accounts?|env|database)(?:[-_. ]|$)", re.I
)
_CHUNK = 256 * 1024


def _public(relative):
    if not _safe_path(relative):
        return False
    parts = relative.casefold().split("/")
    return (parts[0] not in _RESERVED and parts[-1] not in {"library.json", "profiles.json", "visitors.json"}
            and not any(part in _PRIVATE_FOLDERS or _PRIVATE.search(part) for part in parts))


def _rules(item, profiles):
    """A visitor grant and the paired-device visibility flag are independent."""
    if item.get("kind") != "static":
        raise ValueError("只有静态网页和文件支持文件清单与 ZIP 下载。")
    config = item["config"]
    root, entry = Path(config["root"]), Path(config["path"])
    site = profiles.site(config)
    imported = (item.get("imported") and config["scope"] == "single"
                and root.name == "imports" and root.parent.name == ".state")
    if (config["scope"] not in ("single", "folder") or entry.parent != root
            or (not imported and any(p.casefold() == ".state" for p in root.parts))
            or not all(_directory(p) for p in reversed((root, *root.parents)))
            or root.resolve(strict=True) != root
            or (config.get("restricted") and "allow" not in site)):
        raise ValueError(_NOT_FOUND)
    return dict(config, spa=False, allow=site.get("allow")), site


def _resource(config, site, relative):
    """Check the exact target again for every request, including ZIP members."""
    if not _public(relative) or "/" + relative in site.get("links", {}):
        raise web.HTTPNotFound()
    parent = Path(config["root"])
    for part in relative.split("/")[:-1]:
        parent /= part
        if not _directory(parent):
            raise web.HTTPNotFound()
    target = _locate("/" + relative, config)
    if target.relative_to(config["root"]).as_posix() != relative:
        raise web.HTTPNotFound()
    info = target.lstat()
    if not _ordinary(info):
        raise web.HTTPNotFound()
    mime = _mime(config, target.suffix.lower())
    script = site.get("mobile", {}).get(relative)
    return target, info, mime, script


class _ZipSink:
    """Non-seekable sink for zipfile's streaming format and ZIP64 directory."""

    def __init__(self):
        self.buffer = bytearray()

    def write(self, data):
        self.buffer.extend(data)
        return len(data)

    def flush(self):
        pass

    def drain(self, valid):
        for start in range(0, len(self.buffer), _CHUNK):
            _check(valid)
            yield bytes(self.buffer[start:start + _CHUNK])
        self.buffer.clear()


def _check(valid):
    if not valid():
        raise ValueError("访客链接已失效。")


class ShareFiles:
    def __init__(self, profiles):
        self.profiles = profiles

    def _stream(self, config, site, relative):
        target, info, mime, script = _resource(config, site, relative)
        if info.st_size > MAX_TOTAL:
            raise ValueError("访客分享的文件总计不能超过 4 GiB。")
        stream = target.open("rb")
        try:
            opened = os.fstat(stream.fileno())
            # On Windows ctime from a file handle can differ from path ctime.
            if (not _ordinary(opened) or not os.path.samestat(opened, info)
                    or opened.st_size != info.st_size):
                raise ValueError(_NOT_FOUND)
            if script:
                # Only small, explicitly configured HTML/JS adapters need buffering.
                if info.st_size > MAX_FILE:
                    raise ValueError("带手机适配的网页文件不能超过 256 MiB。")
                data, content_type = self.profiles.adapt(target, script)
                if len(data) > MAX_FILE:
                    raise ValueError("带手机适配的网页文件不能超过 256 MiB。")
            if (target.resolve(strict=True) != target or _stamp(target.lstat()) != _stamp(info)
                    or _stamp(os.fstat(stream.fileno())) != _stamp(opened)):
                raise ValueError(_NOT_FOUND)
            if script:
                stream.close()
                return len(data), content_type + "; charset=utf-8", io.BytesIO(data)
            return opened.st_size, mime, stream
        except BaseException:
            stream.close()
            raise

    def preview(self, item):
        """No hashing or copying large media. Only reviewed relative names leave here."""
        try:
            config, site = _rules(item, self.profiles)
            files, total = [], 0
            for relative in _paths(config):
                try:
                    size, _, stream = self._stream(config, site, relative)
                except web.HTTPNotFound:
                    continue
                stream.close()
                total += size
                files.append(dict(path=relative, size=size))
                if len(files) > MAX_FILES or total > MAX_TOTAL:
                    raise ValueError("访客分享最多包含 6000 个文件，总计 4 GiB。")
            if not any(row["path"] == Path(config["path"]).name for row in files):
                raise ValueError("找不到可以分享的项目入口，请检查文件名、路径和访问范围。")
            files.sort(key=lambda row: row["path"])
            result = dict(files=files, size=total)
            if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_MANIFEST:
                raise ValueError("访客文件清单不能超过 2 MiB。")
            return result
        except (OSError, RuntimeError, UnicodeError) as exc:
            raise ValueError("无法预览项目，请检查文件和访问权限。") from exc

    @staticmethod
    def _resolve(item, config, site, paths, url_path):
        if not isinstance(url_path, str) or not url_path.startswith("/"):
            raise ValueError(_NOT_FOUND)
        entry = Path(config["path"]).name
        if url_path == "/":
            return entry
        relative = url_path[1:].removesuffix("/")
        if not _public(relative) or "/" + relative in site.get("links", {}):
            raise ValueError(_NOT_FOUND)
        if not url_path.endswith("/") and relative in paths:
            return relative
        if config["scope"] == "folder":
            nested = relative + "/index.html"
            if nested in paths:
                return nested
            # SPA fallback is limited to ordinary, missing route names. New files
            # and disallowed paths can never be smuggled into a live grant.
            if (item["config"].get("spa") and not config.get("restricted")
                    and not Path(relative).suffix and not _PRIVATE_FILES.search(relative.rsplit("/", 1)[-1])
                    and _locate(url_path, dict(config, spa=True)) == Path(config["path"])):
                return entry
        raise ValueError(_NOT_FOUND)

    def open(self, item, paths, url_path):
        """Return length, Content-Type and a seekable stream owned by the caller."""
        try:
            config, site = _rules(item, self.profiles)
            relative = self._resolve(item, config, site, paths, url_path)
            if relative not in paths:
                raise ValueError(_NOT_FOUND)
            return self._stream(config, site, relative)
        except (OSError, RuntimeError, UnicodeError, web.HTTPNotFound) as exc:
            raise ValueError(_NOT_FOUND) from exc

    def archive(self, item, paths, valid):
        """Yield a ZIP without staging a second copy of the project on disk."""
        _check(valid)
        if (not paths or len(paths) > MAX_FILES or any(not _public(path) for path in paths)
                or len({path.casefold() for path in paths}) != len(paths)):
            raise ValueError("文件清单无效或包含同名文件，请重新创建分享。")
        sink = _ZipSink()
        total = 0
        with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for relative in sorted(paths):
                _check(valid)
                length, _, stream = self.open(item, paths, "/" + relative)
                with stream:
                    total += length
                    if total > MAX_TOTAL:
                        raise ValueError("访客分享的文件总计不能超过 4 GiB。")
                    entry = zipfile.ZipInfo(relative)
                    entry.file_size = length
                    with archive.open(entry, "w") as member:
                        yield from sink.drain(valid)
                        remaining = length
                        while remaining:
                            _check(valid)
                            data = stream.read(min(remaining, _CHUNK))
                            if not data:
                                raise ValueError("分享文件已变化，请重新下载。")
                            member.write(data)
                            remaining -= len(data)
                            yield from sink.drain(valid)
                yield from sink.drain(valid)
        yield from sink.drain(valid)
