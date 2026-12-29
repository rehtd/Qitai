"""Freeze the exact bytes that the author reviews. No source paths enter a release."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import time
import unicodedata

from aiohttp import web

from offline import _directory, _ordinary, _stamp
from share_files import ShareFiles, _rules
from .delivery import open_regular
from .protocol import (APP, CHUNK, MAX_FILES, MAX_FILE, MAX_TOTAL,
                       require, safe_name, suffix, text, valid_path, validate)

_CREDENTIALS = re.compile(
    rb"-----BEGIN (?:RSA |OPENSSH |EC |ENCRYPTED )?PRIVATE KEY-----|"
    rb"(?:^|[\s{,;])[\x22\x27]?(?:api[-_]?key|access[-_]?token|secret|password|client[-_]?secret)"
    rb"[\x22\x27]?\s*[:=]\s*[\x22\x27][a-z0-9+_./-]{12,}", re.I)
_REMOTE = re.compile(rb"(?:https?://|wss?://|(?:fetch|axios\.\w+)\s*\()", re.I)


def local_path(raw):
    require(isinstance(raw, str) and raw and len(raw) <= 4096 and "\x00" not in raw, "请选择本机文件或文件夹。")
    path = Path(raw.strip().strip('"'))
    require(path.is_absolute() and not str(path).startswith(("//", "\\\\"))
            and path != Path(path.anchor) and path != Path.home()
            and all(part.casefold() not in (".state", ".station", ".universal-signing", ".git", "..")
                    for part in path.parts), "请选择具体的本机目录，不能使用内部数据目录或网络路径。")
    require(path.resolve(strict=True) == path and all(_directory(p) for p in path.parents),
            "目录中含有重定向或链接，请选择真实的本机路径。")
    return path


def _scan(raws, hidden, protected):
    require(isinstance(raws, list) and 1 <= len(raws) <= MAX_FILES, "请至少选择一个文件或文件夹。")
    queue = []
    for raw in raws:
        path = local_path(raw)
        prefix = "" if len(raws) == 1 and path.is_dir() else path.name
        queue.append((path, prefix))
    seen = 0
    while queue:
        path, name = queue.pop()
        seen += 1
        require(seen <= 50000, "目录过大，请先缩小分享范围。")
        if path.is_relative_to(protected) or (path.is_dir() and
                ((path/"station.sqlite3").exists() or (path/"publisher.pem").exists())):
            hidden("栖台私有数据目录")
            continue
        info = path.lstat()
        if (not safe_name(path.name) or name and not valid_path(name) or
                getattr(info, "st_file_attributes", 0) & (
                    stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)):
            hidden("隐藏文件、敏感名称或链接")
            continue
        if _ordinary(info):
            yield name, path, info
        elif stat.S_ISDIR(info.st_mode) and _directory(path) and path.resolve(strict=True) == path:
            with os.scandir(path) as children:
                for child in children:
                    require(len(queue)+seen < 50000, "目录过大，请先缩小分享范围。")
                    queue.append((Path(child.path), (name+"/" if name else "")+child.name))
        else:
            hidden("链接或特殊文件")


class Snapshot:
    def __init__(self, directory, data, work, revision, lib, progress):
        self.dir = directory
        self.dir.mkdir(parents=True)
        self.info = dict(app=APP, work=work, revision=revision, kind="files",
                         title=text(data.get("title"), 80, True), author=text(data.get("author"), 80, True),
                         description=text(data.get("description", ""), 800), license=text(data.get("license", ""), 120),
                         note=text(data.get("note", ""), 600), spa=False, entry="", created=int(time.time()), files=[])
        self.lib, self.progress = lib, progress
        self.total = 0
        self.dropped, self.external = {}, False
        self.seen = set()

    def _skip(self, reason):
        self.dropped[reason] = self.dropped.get(reason, 0)+1

    def _copy(self, name, size, stream):
        if not valid_path(name):
            self._skip("不安全的路径")
            return
        normalized = unicodedata.normalize("NFKC", name).casefold()
        require(normalized not in self.seen, "多个文件重名，请先分开放置或改名。")
        self.seen.add(normalized)
        require(0 <= size <= MAX_FILE, "单个文件最多 1 GiB，请缩小范围。")
        require(len(self.info["files"]) < MAX_FILES and self.total+size <= MAX_TOTAL,
                "分享上限为 6000 个文件、总计 4 GiB。")
        require(shutil.disk_usage(self.dir).free > size + 16 * 1024**2, "本机暂存空间不足。")
        tmp = self.dir / "pending"
        found = False
        sha, count, tail = hashlib.sha256(), 0, b""
        check_net = suffix(name) in ("js", "css", "mjs", "html", "htm")
        with tmp.open("xb") as dst:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                count += len(chunk)
                require(count <= size, "源文件正在变化，请重新预览。")
                block = tail + chunk
                if _CREDENTIALS.search(block):
                    found = True
                    break
                if check_net and _REMOTE.search(block):
                    self.external = True
                tail = block[-200:]
                sha.update(chunk)
                dst.write(chunk)
                self.progress("检查并暂存文件", self.total+count, 0)
        if found:
            tmp.unlink()
            self._skip("检测到疑似凭据")
            return
        require(count == size, "文件不完整，已取消暂存。")
        key = sha.hexdigest()
        if (self.dir/key).exists():
            tmp.unlink()
        else:
            tmp.replace(self.dir/key)
        self.info["files"].append(dict(path=name, size=count, sha256=key))
        self.total += size

    def _project(self, project):
        item = self.lib.find(project)
        require(item["kind"] == "static", "后端服务请使用原来的私网体验入口。")
        shared = ShareFiles(self.lib.profiles)
        rows = shared.preview(item)["files"]
        config, site = _rules(item, self.lib.profiles)
        entry = Path(config["path"]).name
        if suffix(entry) in ("html", "htm"):
            self.info.update(entry=entry, kind="web", spa=bool(item["config"].get("spa")))
        for row in rows:
            name = row["path"]
            size, _, stream = shared._stream(config, site, name)
            with stream:
                original = Path(config["root"])/name
                stamp = _stamp(original.lstat())
                self._copy(name, size, stream)
                require(_stamp(original.lstat()) == stamp and original.resolve(strict=True) == original,
                        "项目文件正在变化，请重新预览。")

    def prepare(self, source, upload=None):
        try:
            if source.get("project"):
                self._project(source["project"])
            elif upload is not None:
                for row in upload:
                    with open_regular(row["file"], row["size"]) as stream:
                        self._copy(row["path"], row["size"], stream)
            else:
                for name, path, info in _scan(source.get("paths"), self._skip, self.lib.path.parent.resolve()):
                    with open_regular(path, info.st_size) as stream:
                        opened = _stamp(os.fstat(stream.fileno()))
                        self._copy(name, info.st_size, stream)
                        require(_stamp(path.lstat()) == _stamp(info)
                                and _stamp(os.fstat(stream.fileno())) == opened, "文件正在变化，请重新预览。")
            rows = self.info["files"]
            require(rows, "没有可分享的文件。请检查隐藏文件、凭据、链接和文件范围。")
            rows.sort(key=lambda r: r["path"])
            validate(self.info)
            return dict(manifest=self.info, excluded=self.dropped, external=self.external, size=self.total)
        except (web.HTTPException, OSError, RuntimeError) as exc:
            raise ValueError("不能读取全部文件，请确认路径、链接、文件权限及剩余空间。") from exc

    def selected(self, indices):
        rows = self.info["files"]
        require(isinstance(indices, list) and 0 < len(indices) <= len(rows)
                and all(type(i) is int and 0 <= i < len(rows) for i in indices)
                and len(set(indices)) == len(indices), "请重新选择需要分享的文件。")
        return validate(dict(self.info, files=[rows[i] for i in sorted(indices)]))
