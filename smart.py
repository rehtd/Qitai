"""Desktop-only project inspection, opt-in discovery and confirmed library changes."""

import asyncio
from collections import deque
from copy import copy
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from aiohttp import web

import catalog
from compatibility import inspect_static
from entry_hints import suggest_entry
from library import candidate_key, clean, storage_key, validated_roots
from local_ports import development_ports
from manifest import load_manifest, local_directory, regular, website
from services import listening, service_config
from static_apps import (FOLDER_FIELDS, _DOCUMENTS, _OPTIONAL_TYPES, _PRIVATE_FILES,
                         _PRIVATE_FOLDERS, _locate, static_config)


_LIMIT = 48
_TEMPLATES = {"auto", "port", "docker", "static", "spa", "python", "node", "link"}
_HTML = {".htm", ".html"}
_THEMES = (
    (r"学习|语言|单词|课程|练习|learn|course|study|lesson|quiz", "学习", "book", "blue"),
    (r"音频|音乐|听力|music|audio|podcast", "音频", "music", "violet"),
    (r"视频|电影|video|movie", "视频", "play", "rose"),
    (r"相册|图片|图像|image|photo|gallery", "图片", "photo", "green"),
    (r"分析|报表|数据|看板|统计|dashboard|analytics|report", "数据分析", "chart", "orange"),
    (r"笔记|写作|文档|日记|notes?|docs?|journal", "文档", "pen", "teal"),
)


def _theme(name, suffix, kind):
    mime = _DOCUMENTS.get(suffix, "")
    for pattern, group, icon, color in _THEMES:
        if re.search(pattern, name + " " + mime, re.I):
            return group, icon, color
    if suffix in {".pdf", ".txt"}:
        return "文档", "book", "orange"
    if kind == "service":
        return "开发", "code", "violet"
    return ("网站" if kind == "link" else "网页"), "globe", "blue"


class _Resources(HTMLParser):
    """Sample declarative references only. Never fetch URLs or evaluate scripts."""

    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "link", "img", "video", "audio", "source", "iframe", "track"):
            for key, value in attrs:
                if key in ("src", "href", "poster") and value and len(self.urls) < 100:
                    self.urls.add(value.strip())


def _dependencies(config):
    path = Path(config["path"])
    with path.open("rb") as stream:
        head = stream.read(256 * 1024 + 1)
    warnings = []
    if len(head) > 256 * 1024:
        warnings.append("首页较大，仅检查开头 256 KiB。")
    html = head.decode("utf-8-sig", "replace")
    parser = _Resources()
    try:
        parser.feed(html)
    except (ValueError, AssertionError):
        warnings.append("页面结构不完整，资源检查可能有遗漏。")
    missing, extra, protected = [], set(), False
    local = remote = 0
    for value in sorted(parser.urls):
        if value.startswith(("#", "data:", "blob:")):
            continue
        try:
            url = urlsplit(value)
            if url.scheme or url.netloc:
                remote += 1
                continue
            local += 1
            path = "/" + unquote(url.path).removeprefix("./").lstrip("/")
            parts = path.strip("/").split("/")
            if (_PRIVATE_FILES.search(parts[-1]) or parts[-1].lower() == "qitai.json"
                    or any(part.lower() in _PRIVATE_FOLDERS for part in parts[:-1])):
                protected = True
            _locate(path, config)
        except (web.HTTPNotFound, OSError, RuntimeError, ValueError):
            missing.append(re.split(r"[?#]", value, maxsplit=1)[0][:90])
            ext = Path(missing[-1]).suffix.lower()
            if ext in _OPTIONAL_TYPES:
                extra.add(ext[1:])
    if remote or catalog._DYNAMIC.search(html):
        warnings.append("发现外部资源或动态页面特征，离线时部分功能可能无法使用。")
    if config["scope"] == "single" and local:
        warnings.append("单个网页不能读取相邻文件，建议改选发布目录。")
    if missing and config["scope"] == "folder":
        warnings.append(f"{len(missing)} 个引用未找到或不可访问，例如 " + "、".join(missing[:3]))
    if protected and config["scope"] == "folder":
        warnings.append("页面引用了受保护的文件名或目录，静态托管会阻止读取。请只为可公开的构建资源改名并更新引用，或改接项目自己的展示端口。")
    if extra:
        warnings.append("可在高级设置检查额外资源类型 " + "、".join(sorted(extra)))
    return local, warnings


def _project(row):
    """Enrich a proposed item for review without overriding manifest metadata."""
    row = dict(row, shared=False)
    kind = row["kind"]
    warnings = []
    suffix = ""
    if kind == "static":
        config = static_config(row["path"], **{k: row[k] for k in FOLDER_FIELDS if k in row})
        entry = Path(config["path"])
        row["scope"] = config["scope"]
        suffix = entry.suffix.lower()
        title = config["title"]
        if config["scope"] == "folder":
            detail = "发布目录 · " + entry.name
            if title == entry.parent.name and entry.parent.name in catalog._OUTPUTS:
                title = entry.parent.parent.name
        else:
            detail = "单个文件 · " + suffix[1:].upper()
        _locate("/", config)
        if suffix in _HTML:
            count, warnings = _dependencies(config)
            warnings.extend(inspect_static(config))
            row["localRefs"] = count
            if count:
                detail += f" · {count} 个本地引用"
        elif suffix == ".pdf":
            warnings.append("PDF 可在线打开，当前安卓 App 不提供 PDF 离线下载。")
    else:
        title = urlsplit(row["url"]).netloc
        detail = "仅连接端口" if kind == "service" else "网站链接"
        if row.get("script"):
            detail = "本地服务 · " + row["runtime"]
            warnings.append("请核对启动方式、脚本和端口。首次运行需确认信任。")
    row["name"] = (row.get("name") or title)[:60]
    if not row.get("manifest"):
        group, icon, color = _theme(row["name"], suffix, kind)
        if row.get("group", "未分类") == "未分类":
            row.update(group=group, icon=icon, color=color)
    return dict(row, detail=detail, warnings=warnings, bulk=kind != "service" and not warnings)


def _path(raw):
    value = raw.strip().strip('"')
    path = Path(value)
    if not path.is_absolute() or path == path.parent or value.startswith(("//", "\\\\")):
        raise ValueError("请输入本机 HTTP 端口（如 5173）、完整网址，或选择电脑上的文件或目录。")
    if any(p.startswith(".") or ":" in p for p in path.parts[1:]):
        raise ValueError("不能从隐藏路径、上级目录或私有数据目录接入。")
    if regular(path, directory=True):
        return local_directory(path)
    local_directory(path.parent)
    if not regular(path):
        raise ValueError("找不到可读取的文件或文件夹，不能使用链接或隐藏文件。")
    return path


def _local_services(path):
    from operations import suggest_services
    return [_project(row) for row in suggest_services(path)[:8]]


def _static(path, start=""):
    row = dict(kind="static", path=str(path))
    if start and start != "index.html":
        row["startPage"] = start
    return _project(row)


def _pages(folder):
    if catalog._has_manifest(folder):
        return [_project(load_manifest(folder / "qitai.json"))]
    pages = []
    first = folder / "index.html"
    entries = [first] + [p for p in catalog._entries(folder) if p != first]
    for entry in entries:
        if entry.suffix.lower() not in _HTML or catalog._SKIP.search(entry.name) or not regular(entry):
            continue
        try:
            pages.append(_static(folder, entry.name))
        except (OSError, ValueError, web.HTTPNotFound):
            continue
        if len(pages) >= 10:
            break
    return pages


def docker_address(value):
    """Read a single published TCP mapping. Never query Docker or inspect Compose secrets."""
    value = value.strip()
    if re.fullmatch(r"[0-9]+", value):
        return service_config(value)["url"]
    match = re.fullmatch(
        r"(?:(127\.0\.0\.1|0\.0\.0\.0|localhost|\[::1\]|\[::\]):)?"
        r"([1-9][0-9]{0,4})(?::|->)([1-9][0-9]{0,4})(?:/tcp)?", value, re.I)
    if not match or int(match[3]) > 65535:
        raise ValueError("请填一个映射到电脑的 HTTP 端口，或一条 TCP 映射，如 8080:80。多条映射请只选网页服务。")
    host = "[::1]" if match[1] in ("[::1]", "[::]") else "127.0.0.1"
    return service_config(f"{host}:{match[2]}")["url"]


def _proposals(raw, template):
    if template not in _TEMPLATES:
        raise ValueError("请选择有效的接入模板。")
    if template in ("port", "docker"):
        url = docker_address(raw) if template == "docker" else service_config(raw)["url"]
        row = _project(dict(kind="service", url=url))
        if template == "docker":
            row["detail"] = "Docker · 仅接入电脑映射端口"
            row["warnings"].append("请核对电脑端口与容器网页的对应关系。仅本机使用时，建议容器只发布到回环地址。")
        return [row]
    if template == "link":
        return [_project(dict(kind="link", **website(raw)))]
    rows = inspect_source(raw)
    if template == "auto":
        return rows
    if template in ("static", "spa"):
        selected = [r for r in rows if r["kind"] == "static"]
        if template == "spa":
            selected = [r for r in selected if r["scope"] == "folder"]
            for row in selected:
                if not row.get("manifest"):
                    row["spa"] = True
                    row["detail"] += " · 单页路由回退"
        if not selected:
            raise ValueError("请选静态发布文件夹，如含 index.html 的 dist 或 build。尚未构建时可先启动项目再按端口接入。")
    else:
        runtimes = ("node", "vite") if template == "node" else ("python", "flask", "fastapi", "streamlit")
        selected = [r for r in rows if r.get("runtime") in runtimes]
        if not selected:
            raise ValueError("未找到对应的启动入口。请选择实际入口脚本，或切换为自动识别查看其他可用入口。")
    return selected


def inspect_source(raw):
    raw = raw.strip().strip('"')
    if re.fullmatch(r"[0-9]+", raw) or re.match(
            r"^(?:localhost|127\.0\.0\.1|\[::1\]):[0-9]+(?:/|$)", raw, re.I):
        return [_project(dict(kind="service", url=service_config(raw)["url"]))]
    if re.match(r"^https?://", raw, re.I):
        url = urlsplit(raw)
        if url.hostname in {"127.0.0.1", "localhost", "::1"}:
            return [_project(dict(kind="service", url=service_config(raw)["url"]))]
        return [_project(dict(kind="link", **website(raw)))]
    path = _path(raw)
    if path.name == "qitai.json":
        return [_project(load_manifest(path))]
    if path.is_file():
        if path.suffix.lower() not in _DOCUMENTS:
            services = _local_services(path)
            if not services or (path.suffix.lower() == ".py" and services[0].get("runtime") == "python"):
                hint = suggest_entry(path)
                if hint:
                    raise ValueError(hint)
            if not services:
                raise ValueError("未识别到网页。已有服务请填写本机 HTTP 端口，或选择网页发布目录。")
            return services
        row = _static(path)
        options = [row]
        if row.get("localRefs") and path.parent != Path(path.anchor):
            try:
                folder = _static(path.parent, path.name)
            except (ValueError, OSError, web.HTTPNotFound):
                return options
            folder["warnings"].append("改为目录后会提供其中允许的文件，请检查范围。")
            options.insert(0, folder)
        return options

    if catalog._has_manifest(path):
        return [_project(load_manifest(path / "qitai.json"))]
    rows = []
    for name in catalog._OUTPUTS:
        output = path / name
        if regular(output, directory=True):
            rows.extend(_pages(output))
        if len(rows) >= 20:
            break
    rows.extend(_local_services(path))
    if not any(regular(path / marker) for marker in catalog._DEV):
        rows.extend(_pages(path))
    if not rows:
        raise ValueError(suggest_entry(path) or "未找到网页或启动入口。请选发布目录或 qitai.json，"
                         "已有服务可直接填写本机 HTTP 端口。")
    return rows


def _service_candidates(roots):
    # Treat named workspaces like the static catalog. Never crawl arbitrary
    # descendants, follow links, or infer entries under a project's own manifest.
    pending = deque()
    for raw in roots:
        try:
            root = local_directory(Path(raw))
        except (ValueError, OSError):
            continue
        if not catalog._SKIP.search(root.name):
            pending.append((root, "root"))
    seen = set()
    markers = (*catalog._DEV, "api.py", "streamlit_app.py", "app.js", "index.js", "index.mjs")
    while pending and len(seen) < catalog._MAX_PROJECTS:
        folder, role = pending.popleft()
        if folder in seen:
            continue
        seen.add(folder)
        if (folder == catalog._INSTALL_DIR or not regular(folder, directory=True)
                or catalog._has_manifest(folder)):
            continue
        dev = any(regular(folder / marker) for marker in markers)
        if dev:
            try:
                yield from _local_services(folder)
            except (ValueError, OSError):
                pass
        if role != "member" and len(seen) + len(pending) < catalog._MAX_PROJECTS:
            for child in catalog._children(folder, role, dev):
                pending.append(child)
                if len(seen) + len(pending) >= catalog._MAX_PROJECTS:
                    break


def _identity(row):
    # Never accept an opaque id as an authorization to execute or publish anything.
    payload = json.dumps(row, ensure_ascii=True, sort_keys=True)
    return sha256(payload.encode()).hexdigest()[:24]


def _suggestions(lib):
    rows = []
    seen = {storage_key(it) for it in lib.state["items"]}
    scripts = {it["config"]["script"] for it in lib.state["items"] if it["config"].get("script")}
    for proposal in lib.suggestions():
        try:
            row = _project(proposal)
        except (ValueError, OSError, RuntimeError, web.HTTPNotFound):
            continue
        rows.append(row)
        seen.add(candidate_key(row))
        if row.get("script"):
            scripts.add(row["script"])
    for row in _service_candidates(lib.state["roots"]):
        if row.get("script") in scripts or (not row.get("script") and candidate_key(row) in seen):
            continue
        if candidate_key(row) in seen:
            row["warnings"].append("建议端口已有项目使用，请按服务实际设置更改。")
        scripts.add(row.get("script"))
        seen.add(candidate_key(row))
        rows.append(row)
    for old in lib.state["items"]:
        if (old["kind"] != "static" or old.get("imported") or old["config"].get("restricted")
                or Path(old["config"]["path"]).exists()):
            continue
        for row in _matches(old, rows):
            row.setdefault("moved", []).append(dict(id=old["id"], name=old["name"]))
            row["bulk"] = False
    return [dict(row, key=_identity(row)) for row in rows]


def _missing(lib, key):
    item = lib.find(key)
    if item["kind"] != "static" or item.get("imported") or item["config"].get("restricted"):
        raise ValueError("仅支持修复已移动的普通本机网页或文件。")
    if Path(item["config"]["path"]).exists():
        raise ValueError("原入口仍存在，请在编辑项目中修改。")
    return item


def _matches(old, rows):
    entry = Path(old["config"]["path"])
    folder = old["config"]["scope"] == "folder"
    matches = []
    for row in rows:
        if row["kind"] != "static":
            continue
        path = Path(row["path"])
        if (row.get("scope") == "folder") != folder:
            continue
        if folder and (row.get("startPage") or "index.html") != entry.name:
            continue
        if path.name == (entry.parent.name if folder else entry.name) or (
                row["name"] in (old["name"], old["config"].get("title"))):
            matches.append(row)
    return matches[:8]


class Smart:
    def __init__(self, hub):
        self.hub = hub

    async def _ports(self):
        candidates = await asyncio.to_thread(development_ports)
        if candidates is None:
            return {"available": False, "rows": []}
        # Read current state after enumeration. Project proxies, guest listeners
        # and registered service targets must not be offered as new projects.
        lib = self.hub.lib
        registered = {storage_key(it) for it in lib.state["items"] if it["kind"] == "service"}
        rows = []
        for candidate in candidates:
            if candidate["port"] in registered:
                continue
            try:
                lib.check_service_port(candidate["port"])
            except ValueError:
                continue
            rows.append(candidate)
        return {"available": True, "rows": rows}

    async def _scan(self):
        lib = copy(self.hub.lib)
        lib.state = dict(lib.state, items=list(lib.state["items"]), roots=list(lib.state["roots"]))
        rows = await asyncio.to_thread(_suggestions, lib)
        if lib.state["roots"] != self.hub.state["roots"]:
            raise ValueError("扫描范围已变化，请重新扫描。")
        return rows

    def _save(self, **changes):
        state = self.hub.state
        previous = state.copy()
        state.update(changes)
        try:
            self.hub.lib.save()
        except Exception:
            state.clear()
            state.update(previous)
            raise

    def _batch(self, rows):
        if not all(row["bulk"] and row["kind"] in ("static", "link") for row in rows):
            raise ValueError("本地服务或需检查资源的项目请逐项确认。")
        # Stage the complete batch, including duplicate checks and port allocation,
        # then persist exactly once. A rejected item never leaves a partial batch.
        staged = copy(self.hub.lib)
        staged.state = dict(staged.state, items=list(staged.state["items"]))
        for row in rows:
            item = staged.build(dict(row, shared=False), True)
            staged.state["items"].append(item)
        self._save(items=staged.state["items"], nextPort=staged.state["nextPort"])
        return {"count": len(rows)}

    async def _repair(self, data):
        lib = self.hub.lib
        old = _missing(lib, clean(data, "id", 32))
        if data.get("confirm") is not True or data.get("original") != old["config"]["path"]:
            raise ValueError("请核对原路径和新路径，再确认修复。")
        if old["shared"] and data.get("resumeSharing") is not True:
            raise ValueError("此项目已允许手机访问，请先确认新位置的共享范围。")
        target = _path(clean(data, "value", 4096))
        config = old["config"]
        if (target.is_dir() != (config["scope"] == "folder") or
                (target.is_file() and target.suffix.lower() != Path(config["path"]).suffix.lower())):
            raise ValueError("新位置需要和原项目的目录或文件类型一致。")
        staged = copy(lib)
        staged.state = lib.state.copy()
        new = staged.build(dict(path=str(target), spa=config.get("spa", False),
                                **{key: config[key] for key in FOLDER_FIELDS if key in config}), True, old)
        if lib.profiles.site(new["config"]) or lib.profiles.site(config):
            raise ValueError("此项目配置了本机适配规则，请先检查规则和新位置。")
        try:
            _locate("/", new["config"])
        except (OSError, RuntimeError, web.HTTPNotFound):
            raise ValueError("无法读取新位置的项目入口，请检查访问权限。") from None
        # Preserve the association only if the relocated declaration still
        # resolves to the exact entry the owner chose. Do not apply its settings.
        if old.get("manifest"):
            root, entry = Path(old["manifest"]).parent, Path(config["path"])
            if entry.is_relative_to(root):
                depth = len(entry.relative_to(root).parts) - 1
                updated = Path(new["config"]["path"])
                if len(updated.parents) > depth:
                    manifest = updated.parents[depth] / "qitai.json"
                    try:
                        declared = load_manifest(manifest)
                    except ValueError:
                        declared = None
                    if declared and declared["kind"] == "static" and candidate_key(declared) == updated:
                        new.update(manifest=str(manifest), version=old.get("version", ""))
        new["port"] = old["port"]
        # The owner explicitly confirmed these are the same project and origin.
        await self.hub.unmount(old["id"])
        await self.hub.visitors.invalidate(old["id"])
        changes = {}
        if old["id"] in lib.state.get("progressEnabled", []):
            changes["progressEnabled"] = [k for k in lib.state["progressEnabled"] if k != old["id"]]
        self._save(items=[new if it["id"] == old["id"] else it for it in lib.state["items"]], **changes)
        return {"name": new["name"]}

    async def handle(self, action, data):
        if not isinstance(data, dict):
            raise ValueError("请检查请求格式。")
        if action == "smart/ports":
            return await self._ports()
        if action == "smart/check-port":
            # Explicit, desktop-only check. No URL fetch, redirects, scripts or port range.
            config = service_config(clean(data, "url", 4096))
            self.hub.lib.check_service_port(config["target"])
            host = urlsplit(config["url"]).hostname
            addresses = ("127.0.0.1", "::1") if host == "localhost" else (host,)
            for address in addresses:
                if await listening(config["target"], address):
                    return {"listening": True}
            return {"listening": False}
        if action == "smart/inspect":
            try:
                rows = await asyncio.to_thread(_proposals, clean(data, "value", 4096),
                                               clean(data, "template", 16, "auto"))
            except (OSError, RuntimeError, web.HTTPNotFound):
                raise ValueError("无法访问入口，请确认项目目录或文件是否可读。") from None
            if "detected" in data:
                if data.get("template") != "port" or len(rows) != 1:
                    raise ValueError("请从本机开发端口列表选择。")
                row = rows[0]
                candidates = (await self._ports())["rows"]
                current = next((c for c in candidates if c["url"] == row["url"]), None)
                if not current or current["label"] != data["detected"]:
                    raise ValueError("该端口已关闭、变更或已添加，请刷新端口列表。")
                row["name"] = f'{current["label"]} · {current["port"]}'
                row["warnings"].append("只确认了端口正在监听，未验证网页。请核对这是你的 HTTP 展示服务。"
                                       "端口可能被其他程序复用，请勿接入管理后台。")
            known = {storage_key(it): it for it in self.hub.state["items"]}
            for row in rows:
                direct = row["kind"] == "service" and not row.get("script")
                if direct:
                    self.hub.lib.check_service_port(candidate_key(row))
                    row["canCheckPort"] = True
                if row.get("script"):
                    from operations import preflight
                    row["environment"] = await asyncio.to_thread(preflight, row)
                    try:
                        self.hub.lib.check_service_port(candidate_key(row))
                    except ValueError:
                        row["warnings"].append("此服务端口已被栖台占用，请改为实际监听的其他端口。")
                existing = known.get(candidate_key(row))
                if existing:
                    if row["kind"] == "service" and not direct:
                        row["warnings"].append("端口已分配给「" + existing["name"] + "」，请核对实际端口。")
                    else:
                        row["existing"] = dict(id=existing["id"], name=existing["name"])
            return {"rows": rows}
        state = self.hub.state
        if action == "smart/status":
            return {"watch": state.get("watchRoots") is True}
        if action == "smart/scan":
            rows = await self._scan()
            ignored = set(state.get("smartIgnored", []))
            visible = [row for row in rows if row["key"] not in ignored]
            return {"rows": visible, "watch": state.get("watchRoots") is True, "ignored": len(ignored)}
        if action == "smart/matches":
            old = _missing(self.hub.lib, clean(data, "id", 32))
            return {"rows": _matches(old, await self._scan())}
        async with self.hub.lock:
            if action == "smart/add-root":
                # Append under the manager lock, even if a second tab added a
                # different folder while the native picker was open.
                roots = state["roots"]
                path = clean(data, "path", 4096)
                updated = await asyncio.to_thread(validated_roots, [*roots, path], roots)
                if updated != roots:
                    self._save(roots=updated)
                return {"roots": updated}
            if action == "smart/watch":
                if type(data.get("enabled")) is not bool:
                    raise ValueError("请选择是否监测扫描目录。")
                self._save(watchRoots=data["enabled"])
                return {"watch": data["enabled"]}
            if action == "smart/reset":
                self._save(smartIgnored=[])
                return {}
            if action == "smart/repair":
                return await self._repair(data)
            if action in ("smart/batch", "smart/ignore"):
                keys = data.get("keys")
                if (not isinstance(keys, list) or not 0 < len(keys) <= _LIMIT
                        or any(not isinstance(k, str) for k in keys) or len(set(keys)) != len(keys)):
                    raise ValueError(f"请勾选 1 至 {_LIMIT} 个不同的项目。")
                latest = {row["key"]: row for row in await self._scan()}
                if not all(k in latest for k in keys):
                    raise ValueError("候选项目已更改，请重新扫描后添加。")
                if action == "smart/ignore":
                    ignored = list(dict.fromkeys([*state.get("smartIgnored", []), *keys]))
                    self._save(smartIgnored=ignored[-512:])
                    return {"count": len(keys)}
                return self._batch([latest[k] for k in keys])
        raise web.HTTPNotFound()
