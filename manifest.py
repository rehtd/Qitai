"""Read a local qitai.json into an editor suggestion, without running the project."""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

from services import service_config
from static_apps import FOLDER_FIELDS, static_config

ICONS = "sound music book person globe code chart photo box play pen heart clock spark wallet fitness leaf coffee".split()
COLORS = "teal blue orange rose violet green".split()
_MAX_BYTES = 64 * 1024
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM


def website(url: str) -> dict:
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or "\\" in url
            or any(c.isspace() for c in url) or parts.username is not None or parts.port == 0):
        raise ValueError("请填写完整的 http:// 或 https:// 网址。")
    if parts.hostname in ("localhost", "0.0.0.0", "127.0.0.1", "::1"):
        raise ValueError("手机上的 localhost 指向手机自己。请在电脑上选择「本地服务」。")
    return {"url": url}


def regular(path: Path, directory: bool = False) -> bool:
    """Check one component without following symlinks or Windows junctions."""
    if path.name.startswith("."):
        return False
    try:
        info = path.lstat()
    except (OSError, ValueError):
        return False
    if getattr(info, "st_file_attributes", 0) & (_REPARSE | _HIDDEN):
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def local_directory(path: Path) -> Path:
    """Validate user-selected roots before inspecting their children."""
    path = path.absolute()
    if (str(path).startswith(("//", "\\\\"))
            or any(part.startswith(".") or ":" in part for part in path.parts[1:])):
        raise ValueError("请选择本机目录，路径不能含上级目录或隐藏目录。")
    try:
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
                raise ValueError("项目路径不能经过链接。")
    except OSError as exc:
        raise ValueError("无法读取上级目录，请检查项目路径和权限。") from exc
    if not regular(path, directory=True):
        raise ValueError("请选择可读取的本机项目目录。")
    return path


def _text(obj: dict, key: str, limit: int, default: str = "") -> str:
    value = obj.get(key, default)
    if (not isinstance(value, str) or len(value) > limit
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError(f"请检查清单的 {key} 字段，需填写不超过 {limit} 个字符的单行文本。")
    return value.strip()


def _entry(root: Path, value: str) -> Path:
    relative = PureWindowsPath(value)
    if not value or relative.anchor or ":" in value:
        raise ValueError("runtime.entry 必须是项目内的相对路径。")
    current = root
    for part in relative.parts:
        if (part.startswith(".") or part.endswith((".", " "))
                or (os.path.isreserved(part) if hasattr(os.path, "isreserved")
                    else PureWindowsPath(part).is_reserved())):
            raise ValueError("入口不能使用上级目录、隐藏文件或保留名称。")
        current = current / part
        if not regular(current, directory=True) and not regular(current):
            raise ValueError("入口不存在、已隐藏或包含链接。")
    return current


def _runtime(root: Path, runtime: dict) -> dict:
    kind = _text(runtime, "type", 20)
    if kind == "link":
        if "entry" in runtime:
            raise ValueError("网站链接请使用 runtime.url。")
        return dict(kind="link", **website(_text(runtime, "url", 4096)))
    if kind not in ("static", "service", "python", "node", "streamlit", "flask", "fastapi", "vite"):
        raise ValueError("runtime.type 需为 static、service、python、node、streamlit、flask、fastapi、vite 或 link。")
    if kind == "static":
        target = _entry(root, _text(runtime, "entry", 4096, "."))
        if "url" in runtime:
            raise ValueError("静态项目请使用 runtime.entry 指定本地入口。")
        if target.name == "index.html" and regular(target):
            target = target.parent
        folder = regular(target, directory=True)
        options = {key: runtime[key] for key in FOLDER_FIELDS if key in runtime}
        if "startPage" in options:
            options["startPage"] = _text(runtime, "startPage", 255)
        spa = runtime.get("spa", False)
        if not isinstance(spa, bool) or (spa and not folder):
            raise ValueError("runtime.spa 必须是布尔值，只有网页目录可启用。")
        config = static_config(str(target), **options)
        if folder and not regular(Path(config["path"])):
            raise ValueError("静态网页目录需要可读取的首页。")
        return dict(kind="static", path=str(target), spa=spa,
                    **{key: config[key] for key in FOLDER_FIELDS if key in config})

    port = runtime.get("port")
    if "port" in runtime and (type(port) is not int or not 1024 <= port <= 65535):
        raise ValueError("runtime.port 必须是 1024 至 65535 之间的整数。")
    url = _text(runtime, "url", 4096, f"http://127.0.0.1:{port}" if port else "")
    if kind == "service":
        if "entry" in runtime or "script" in runtime:
            raise ValueError("已运行的本机服务只需指定端口或地址，请移除脚本入口。")
        config = service_config(url)
    else:
        target = _entry(root, _text(runtime, "entry", 4096))
        config = service_config(url, str(target), kind)
    if port and port != config["target"]:
        raise ValueError("runtime.url 和 runtime.port 的端口不一致。")
    if kind == "service":
        return dict(kind="service", url=config["url"])
    return dict(kind="service", runtime=kind, script=config["script"], url=config["url"])


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("清单中存在重复的字段。")
    return obj


def node_start(root: Path) -> Path | None:
    """Extract a plain Node entry, never execute package scripts or shell syntax."""
    if not root.is_absolute() or root.parent == root:
        return None
    try:
        root = local_directory(root)
        package = root / "package.json"
        if not regular(package):
            return None
        with package.open("rb") as handle:
            content = handle.read(262145)
        if len(content) > 262144:
            return None
        data = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
        scripts = data.get("scripts") if isinstance(data, dict) else None
        start = scripts.get("start") if isinstance(scripts, dict) else None
        if not isinstance(start, str):
            return None
        match = re.fullmatch(r"node[ \t]+(?:\./)?((?:\w[\w.-]*/){0,12}\w[\w.-]*\.[mc]?js)", start.strip())
        if not match or "node_modules" in match[1].lower().split("/"):
            return None
        script = _entry(root, match[1])
        return script if regular(script) else None
    except (OSError, ValueError, RecursionError):
        return None


def load_manifest(path: Path) -> dict:
    """Parse a project manifest. Invalid or unreadable manifests raise ValueError."""
    path = Path(path)
    try:
        if path.name != "qitai.json":
            raise ValueError("请选择项目的 qitai.json 文件。")
        root = local_directory(path.parent)
        path = root / path.name
        if not regular(path):
            raise ValueError("找不到可读取的 qitai.json，不能使用链接或隐藏文件。")
        with path.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError("qitai.json 不能大于 64 KiB。")
        obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
        if not isinstance(obj, dict) or not isinstance(obj.get("runtime"), dict):
            raise ValueError("清单需要包含 runtime 配置对象。")
        item = _runtime(root, obj["runtime"])
        icon = _text(obj, "icon", 12, "globe" if item["kind"] == "link" else "box")
        color = _text(obj, "color", 12, "teal")
        if icon not in ICONS or color not in COLORS:
            raise ValueError("请使用栖台内置的图标和颜色。")
        # Copy only editor fields. A project cannot grant itself any permissions.
        return dict(item, name=_text(obj, "name", 60) or root.name[:60],
                    desc=_text(obj, "description", 150), group=_text(obj, "category", 20) or "未分类",
                    icon=icon, color=color, shared=False, manifest=str(path), version=_text(obj, "version", 64))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("请检查 qitai.json 的 UTF-8 编码与 JSON 格式。") from exc
    except OSError as exc:
        raise ValueError("无法读取项目清单或入口，请检查路径和权限。") from exc
