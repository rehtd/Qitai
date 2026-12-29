"""Read-only, per-origin static project serving. Never imports project code."""

import asyncio
import os
import re
import stat
from html.parser import HTMLParser
from pathlib import Path

from aiohttp import web


# Windows registry MIME associations vary, especially for JavaScript modules.
_DOCUMENTS = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".pdf": "application/pdf",
    ".txt": "text/plain; charset=utf-8",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp",
    ".avif": "image/avif", ".bmp": "image/bmp", ".ico": "image/x-icon",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4",
    ".ogg": "audio/ogg", ".opus": "audio/ogg", ".aac": "audio/aac",
    ".flac": "audio/flac", ".mp4": "video/mp4", ".m4v": "video/mp4",
    ".webm": "video/webm", ".mov": "video/quicktime", ".ogv": "video/ogg",
}
_TYPES = {
    **_DOCUMENTS,
    ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript",
    ".json": "application/json", ".webmanifest": "application/manifest+json",
    ".wasm": "application/wasm", ".vtt": "text/vtt",
    ".woff": "font/woff", ".woff2": "font/woff2", ".otf": "font/otf",
    ".ttf": "font/ttf", ".eot": "application/vnd.ms-fontobject",
}
# New extensions require explicit, per-project approval. Keep existing grants unchanged.
_OPTIONAL_TYPES = {
    ".csv": "text/csv", ".tsv": "text/tab-separated-values",
    ".geojson": "application/geo+json", ".topojson": "application/json",
    ".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
    ".bin": "application/octet-stream", ".ktx2": "image/ktx2",
    ".data": "application/octet-stream", ".apng": "image/apng",
    ".m3u8": "application/vnd.apple.mpegurl", ".m4s": "video/iso.segment",
}
FOLDER_FIELDS = ("startPage", "assetTypes", "exclude")
_PRIVATE_FOLDERS = {
    "node_modules", "__pycache__", "venv", "src", "source", "server",
    "backend", "tests", "test", "tools", "private", "config", "secrets",
    "logs", "backup", "backups", "vendor-bin",
}
_PRIVATE_FILES = re.compile(
    r"(?:^|[-_.])(?:package(?:-lock)?|npm-shrinkwrap|composer|tsconfig|jsconfig|"
    r"config|settings|env|credentials?|secrets?|passwords?|tokens?|keys?|"
    r"service[-_]?account|firebase[-_]?adminsdk|database|db|users?|"
    r"server|backend|readme|requirements|test|spec)(?:[-_.]|$)", re.I
)


class _Title(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.parts:
            self.active = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def _title(entry: Path, fallback: str) -> str:
    if entry.suffix.lower() in (".html", ".htm"):
        with entry.open("rb") as stream:
            head = stream.read(65536)
        parser = _Title()
        try:
            parser.feed(head.decode("utf-8-sig", errors="replace"))
        except (AssertionError, ValueError):
            pass  # Malformed HTML should not prevent registration.
        title = " ".join("".join(parser.parts).split())
        if title:
            return title[:120]
    return fallback[:120]


def _unsafe(part: str) -> bool:
    if (not part or part.startswith(".") or part.endswith((".", " "))
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in part)
            or any(c in part for c in ("\\", ":", "\0"))):
        return True
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return os.name == "nt" and Path(part).is_reserved()


def _hidden(path: Path) -> bool:
    mask = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    return bool(getattr(path.stat(), "st_file_attributes", 0) & mask)


def _mime(config, suffix):
    return _TYPES.get(suffix) or (_OPTIONAL_TYPES.get(suffix)
                                  if suffix[1:] in config.get("assetTypes", ()) else None)


def _excluded(config, relative):
    key = relative.casefold()
    return any(key == prefix.casefold() or key.startswith(prefix.casefold() + "/")
               for prefix in config.get("exclude", ()))


def _folder_options(start_page, asset_types, exclude):
    result = {}
    if (not isinstance(start_page, str) or len(start_page) > 255 or "/" in start_page
            or (start_page and (_unsafe(start_page) or _PRIVATE_FILES.search(start_page)
                                or Path(start_page).suffix.lower() not in (".html", ".htm")))):
        raise ValueError("首页请填写发布目录中的 HTML 或 HTM 文件名，不能含路径或私有名称。")
    if start_page and start_page != "index.html":
        result["startPage"] = start_page
    if (not isinstance(asset_types, list) or len(asset_types) > len(_OPTIONAL_TYPES)
            or any(not isinstance(t, str) or "." + t not in _OPTIONAL_TYPES for t in asset_types)):
        raise ValueError("请从可选的网页资源类型中选择扩展名。")
    if asset_types:
        result["assetTypes"] = sorted(set(asset_types))
    if not isinstance(exclude, list) or len(exclude) > 64:
        raise ValueError("最多可排除 64 个文件或目录。")
    paths = []
    for path in exclude:
        if (not isinstance(path, str) or len(path) > 512 or path != path.strip()
                or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in path)
                or any(c in path for c in "*?") or any(_unsafe(p) for p in path.split("/"))):
            raise ValueError("排除项请填写相对路径，层级间用 / 分隔，不支持通配符或末尾的 /。")
        if path not in paths:
            paths.append(path)
    if paths:
        if len("".join(paths).encode("utf-8")) > 8192:
            raise ValueError("排除路径合计不能超过 8 KiB。")
        result["exclude"] = paths
        if _excluded(result, start_page or "index.html"):
            raise ValueError("不能排除项目首页。")
    return result


def static_config(path: str, **options) -> dict:
    """Register an explicit file or a published folder with an index page."""
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise ValueError("请选择本机文件或包含 index.html 的文件夹。")
    selected = Path(path.strip())
    if not selected.is_absolute() or str(selected).startswith(("\\\\", "//")):
        raise ValueError("请使用本机的绝对路径。")
    try:
        if any(":" in part for part in selected.parts[1:]):
            raise ValueError("文件路径无效。")
        selected = selected.resolve(strict=True)
        folder = selected.is_dir()
        if options.keys() - set(FOLDER_FIELDS):
            raise ValueError("未知的目录选项。")
        extra = _folder_options(options.get("startPage", ""), options.get("assetTypes", []),
                                options.get("exclude", []))
        if not folder and (extra or options.get("startPage")):
            raise ValueError("自定义首页、额外资源和排除路径仅适用于目录，请先选择发布文件夹。")
        entry = selected / extra.get("startPage", "index.html") if folder else selected
        if folder and (not entry.is_file() or entry.resolve() != entry):
            raise ValueError(f"找不到可用的 {entry.name}，请检查发布目录或设置首页文件名。")
        if (not entry.is_file() or entry.stat().st_nlink != 1 or _unsafe(entry.name) or _hidden(entry)
                or entry.suffix.lower() not in _DOCUMENTS):
            raise ValueError("请选择 HTML、PDF、图片、音视频或 TXT 文件。")
        return {
            "path": str(entry), "root": str(entry.parent),
            "scope": "folder" if folder else "single",
            "title": _title(entry, entry.parent.name if folder else entry.stem), **extra,
        }
    except (OSError, RuntimeError) as exc:
        raise ValueError("找不到文件或无法读取，请检查项目路径和权限。") from exc


def _locate(url_path: str, config: dict) -> Path:
    root, entry = Path(config["root"]), Path(config["path"])
    scope = config["scope"]
    relative = entry.name if url_path == "/" else url_path[1:].removesuffix("/")
    parts = relative.split("/")
    if any(_unsafe(part) for part in parts):
        raise web.HTTPNotFound()
    if scope == "single":
        if relative != entry.name or entry.suffix.lower() not in _DOCUMENTS:
            raise web.HTTPNotFound()
    elif scope == "folder":
        if (_excluded(config, relative) or any(p.lower() in _PRIVATE_FOLDERS for p in parts)
                or parts[-1].lower() == "qitai.json" or _PRIVATE_FILES.search(parts[-1])):
            raise web.HTTPNotFound()
    else:
        raise web.HTTPNotFound()

    target = root.joinpath(*parts)
    # Compare against the original registered root, even when a link was
    # substituted after registration. Avoid serving hidden Windows folders.
    if target.resolve() != target:
        raise web.HTTPNotFound()
    for parent in target.parents:
        if parent == root:
            break
        if parent.exists() and _hidden(parent):
            raise web.HTTPNotFound()
    if scope == "folder" and target.is_dir():
        target = target / "index.html"
        if _hidden(target.parent):
            raise web.HTTPNotFound()
    elif (scope == "folder" and config.get("spa") and not target.suffix
          and not target.exists()):
        target = entry
    elif url_path != "/" and url_path.endswith("/"):
        raise web.HTTPNotFound()

    if (not _mime(config, target.suffix.lower()) or root not in target.parents
            or _excluded(config, target.relative_to(root).as_posix())
            or target.resolve(strict=True) != target or not target.is_file() or target.stat().st_nlink != 1 or _hidden(target)):
        raise web.HTTPNotFound()
    rule = config.get("allow")
    if rule is not None and not rule.fullmatch(target.relative_to(root).as_posix()):
        raise web.HTTPNotFound()
    if config.get("restricted") and rule is None:
        raise web.HTTPNotFound()
    return target


class _ExactFileResponse(web.FileResponse):
    async def prepare(self, request):
        # FileResponse can silently substitute adjacent .gz/.br files, which
        # are outside a single-file grant or a site's allowlist.
        if "Accept-Encoding" in request.headers:
            headers = request.headers.copy()
            headers.popall("Accept-Encoding")
            request = request.clone(headers=headers)
        return await super().prepare(request)


async def serve_static(request: web.Request, config: dict) -> web.StreamResponse:
    if request.method not in {"GET", "HEAD"}:
        raise web.HTTPMethodNotAllowed(request.method, ("GET", "HEAD"))
    try:
        path = await asyncio.to_thread(_locate, request.path, config)
    except (OSError, RuntimeError, ValueError):
        raise web.HTTPNotFound() from None
    if (path.name == "index.html" and path.parent != Path(config["root"])
            and not request.path.endswith(("/", "/index.html"))):
        location = request.rel_url.with_path(request.path + "/").with_query(request.query)
        raise web.HTTPFound(location=str(location))
    return _ExactFileResponse(path, headers={
        "Content-Type": _mime(config, path.suffix.lower()),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-cache",
    })
