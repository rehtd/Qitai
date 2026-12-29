"""Save a single paired-device upload without trusting its filename as a path."""

import secrets
from pathlib import Path

from aiohttp import web

from static_apps import _DOCUMENTS, static_config


_MAX_FILE = 32 * 1024 * 1024
_MAX_TOTAL = 512 * 1024 * 1024
# A request may yield to another phone between chunks. Reserve the declared
# size (or the remaining allowance for a chunked body) before the first await.
_pending: dict[Path, int] = {}


async def import_file(request: web.Request, folder: Path, filename: str) -> tuple[Path, str]:
    if (not isinstance(filename, str) or not filename.strip()
            or any(c in "/\\:" or not c.isprintable() for c in filename)):
        raise ValueError("文件名无效，请重新选择文件。")
    original = Path(filename.strip())
    suffix = original.suffix.lower()
    if suffix not in _DOCUMENTS:
        raise ValueError("请选择独立 HTML、PDF、图片、音视频或 TXT 文件。")
    expected = getattr(request, "content_length", None)
    if expected is not None and expected <= 0:
        raise ValueError("不能导入空文件。")
    if expected is not None and expected > _MAX_FILE:
        raise ValueError("单个文件不能超过 32 MiB。")

    folder = folder.absolute()
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve(strict=True) != folder:
        raise ValueError("导入目录不能使用链接。")
    used = sum(p.lstat().st_size for p in folder.iterdir() if p not in _pending)
    used += sum(size for p, size in _pending.items() if p.parent == folder)
    available = _MAX_TOTAL - used
    if available <= 0 or (expected is not None and expected > available):
        raise ValueError("导入空间上限为 512 MiB，请先移除不需要的文件。")

    path = folder / (secrets.token_hex(16) + suffix)
    stream = path.open("xb")  # A collision must never reach cleanup and delete an older upload.
    _pending[path] = min(available, expected or _MAX_FILE)
    try:
        size = 0
        with stream:
            async for chunk in request.content.iter_chunked(64 * 1024):
                size += len(chunk)
                if size > _MAX_FILE:
                    raise ValueError("单个文件不能超过 32 MiB。")
                if size > available:
                    raise ValueError("导入空间上限为 512 MiB，请先移除不需要的文件。")
                if expected is not None and size > expected:
                    raise ValueError("文件大小与声明不符，请重新上传。")
                stream.write(chunk)
        if not size:
            raise ValueError("不能导入空文件。")
        if expected is not None and size != expected:
            raise ValueError("文件接收不完整，请重新上传。")
        title = static_config(str(path))["title"]
        if title == path.stem:
            title = original.stem
        name = "".join(c for c in title if c.isprintable()).strip()
        return path, (name or original.stem)[:60]
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        _pending.pop(path, None)
