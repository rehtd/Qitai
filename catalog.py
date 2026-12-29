"""Suggest local web projects without publishing files or launching services."""

from __future__ import annotations

import os
import re
from collections import deque
from html import unescape
from itertools import chain, islice
from pathlib import Path

from manifest import load_manifest, local_directory, regular


_OUTPUTS = ("dist", "build", "output", "public", "docs", "out", "www", "wwwroot", "site")
_WORKSPACES = {"apps", "packages", "sites", "projects"}
_MAX_PROJECTS = 120
_SKIP = re.compile(
    r"^[._~$]"
    r"|(?:^|[-_. ])(?:bak|backups?\d*|old|copy|archive|private|secrets?|credentials?|tokens?|"
    r"passwords?|wallet|personal|admin|auth|login|data|temp|tmp|logs?|"
    r"tests?|vendor|third.party|node.modules|venv|cache|keys?|env|config|"
    r"src|source|backend|server|spec|users?|readme|db|database|dependencies)(?:[-_. ]|$)"
    r"|备份|副本|私密|敏感|密码|密钥|登录|旧版", re.I
)
_DEV = (
    "package.json", "vite.config.js", "vite.config.ts", "app.py", "server.py",
    "main.py", "server.js", "server.cjs", "server.mjs", "manage.py", "pyproject.toml",
)
_DYNAMIC = re.compile(
    r"(?:/|\b)api/|\blocalhost\b|127\.0\.0\.1|\bWebSocket\s*\(|/@vite/|"
    r"<(?:script|link)\b[^<>]*(?:src|href)\s*=\s*['\"]?(?:\.?/)?src/|"
    r"\.(?:tsx?|jsx|vue|svelte)(?:['\"?#\s>])|<\?php|\{%|\{\{\s*url_for|"
    r"<input\b[^<>]*type\s*=\s*['\"]?password|\b(?:api[_-]?key|access[_-]?token)\b", re.I
)
_ASSET = re.compile(
    r"<(?:script|img|source|video|audio|link|iframe)\b[^<>]*?\b(?:src|href)\s*=\s*"
    r"['\"]?(?!['\"])(?!data:|https?://|//|#)", re.I
)
_LIMIT = 40
_INSTALL_DIR = Path(__file__).resolve().parent


def _entries(folder: Path) -> list[Path]:
    try:
        with os.scandir(folder) as entries:
            return sorted((Path(e.path) for e in islice(entries, 256)), key=lambda p: p.name.casefold())
    except OSError:
        return []


def _title(file: Path, index: bool, project: Path) -> str:
    try:
        with file.open("rb") as stream:
            sample = stream.read(256 * 1024 + 1)
    except OSError:
        return ""
    if len(sample) > 256 * 1024 or b"\0" in sample:
        return ""
    html = sample.decode("utf-8", errors="replace")
    if not re.search(r"<!doctype\s+html|<html\b|<title\b", html, re.I) or _DYNAMIC.search(html):
        return ""
    if not index and _ASSET.search(html):
        return ""  # A standalone file import won't bring adjacent assets with it.
    found = re.search(r"<title\b[^<>]*>([^<]{1,180})</title\s*>", html, re.I)
    name = " ".join(unescape(found[1]).split()) if found else ""
    return (name or (project.name if index else file.stem))[:36]


def _has_manifest(folder: Path) -> bool:
    # Even a broken link or an unreadable manifest must suppress HTML guessing.
    try:
        (folder / "qitai.json").lstat()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _declared(folder: Path):
    try:
        yield load_manifest(folder / "qitai.json")
    except ValueError:
        pass  # A direct import reports the error. A scan skips just this project.


def _pages(folder: Path, project: Path):
    # Generated sites often have hundreds of pages before index.html.
    entry = folder / "index.html"
    others = (p for p in _entries(folder) if p != entry and p.suffix.lower() in (".htm", ".html"))
    candidates = (p for p in chain((entry,), others) if not _SKIP.search(p.name) and regular(p))
    for file in islice(candidates, 10):
        index = file == entry
        name = _title(file, index, project)
        if not name or _SKIP.search(name):
            continue
        desc = "静态网站 · " + project.name if index else "独立网页 · " + file.name
        yield dict(name=name, desc=desc[:150], group="未分类", icon="globe" if index else "code",
                   color="blue" if index else "green", kind="static", path=str(folder if index else file),
                   spa=False, shared=False)


def _outputs(project: Path, dev: bool):
    for name in _OUTPUTS:
        folder = project / name
        if not regular(folder, directory=True):
            continue
        if _has_manifest(folder):
            yield from _declared(folder)
        elif not (dev and name == "public"):
            yield from _pages(folder, project)


def _children(project: Path, role: str, dev: bool):
    # A selected collection can contain projects named "docs" or "site".
    # Check these as peers first, even if the listing exceeds the entry cap.
    if role == "root" and not dev:
        for name in _OUTPUTS:
            folder = project / name
            if regular(folder, directory=True):
                yield folder, "peer"
    for child in _entries(project):
        name = child.name.casefold()
        if role == "root" and name in _OUTPUTS and project / name == child:
            continue
        if role == "peer" and name not in _WORKSPACES:
            continue
        if _SKIP.search(child.name) or not regular(child, directory=True):
            continue
        if role == "workspace":
            yield child, "member"
        elif name in _WORKSPACES:
            yield child, "workspace"
        elif not dev or _has_manifest(child):
            yield child, "peer"


def _projects(base: Path):
    # Breadth-first so a single large workspace cannot hide its siblings.
    # Only descend through one named workspace, never arbitrary child trees.
    pending = deque([(base, "root")])
    slots = _MAX_PROJECTS
    while pending:
        project, role = pending.popleft()
        if project == _INSTALL_DIR:
            continue
        if _has_manifest(project):
            yield from _declared(project)
            continue
        dev = any(regular(project / marker) for marker in _DEV)
        if not dev:
            owner = project.parent if role != "member" and project.name in _OUTPUTS else project
            yield from _pages(project, owner)
        if role != "workspace" and (role != "root" or dev):
            yield from _outputs(project, dev)
        if slots and role != "member":
            children = list(islice(_children(project, role, dev), slots))
            slots -= len(children)
            pending.extend(children)


def discover(base: Path) -> list[dict]:
    """Suggest entries at the selected root, nearby projects and workspace members."""
    try:
        base = local_directory(Path(base))
    except (OSError, ValueError):
        return []
    if _SKIP.fullmatch(base.name):
        return []
    return list(islice(_projects(base), _LIMIT))
