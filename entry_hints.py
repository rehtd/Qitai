"""Read-only suggestions for projects without an automatically usable entry."""

from __future__ import annotations

import json
from pathlib import Path
import re

from manifest import local_directory, regular


_LIMIT = 64 * 1024
_COMPOSE = {"compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"}
_PYTHON = ("manage.py", "app.py", "main.py", "server.py", "demo.py", "gradio_app.py",
           "api.py", "cli.py", "gui.py", "__main__.py")
_PORT = "请先按项目说明启动网页，再在「添加项目」填写电脑上实际运行的 HTTP 端口。"
_NEXT = ("发现 Next.js。需要服务端渲染时，" + _PORT +
         "若已静态导出，可直接选择含 index.html 的导出目录（通常为 out）。")
_DESKTOP = "发现桌面应用特征。手机无法直接显示桌面窗口，如有网页版，请接入它的本机 HTTP 端口。"
_CLI = "发现命令行入口。纯命令行工具需先提供网页界面，再接入本机 HTTP 端口。"


def _text(file: Path) -> str:
    if not regular(file):
        return ""
    try:
        with file.open("rb") as stream:
            data = stream.read(_LIMIT + 1)
        if len(data) <= _LIMIT and b"\0" not in data:
            return data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        pass
    return ""


def _node_hint(file: Path) -> str:
    try:
        package = json.loads(_text(file))
    except (ValueError, RecursionError):
        return ""
    if not isinstance(package, dict):
        return ""
    deps = set()
    for section in ("dependencies", "devDependencies"):
        values = package.get(section)
        if isinstance(values, dict):
            deps.update(k for k, v in values.items() if isinstance(v, str) and v.strip())
    scripts = package.get("scripts")
    if "next" in deps or (isinstance(scripts, dict) and any(
            isinstance(v, str) and re.match(r"^\s*next\s+(?:dev|start|build|export)\b", v)
            for v in scripts.values())):
        return _NEXT
    if deps & {"electron", "@tauri-apps/cli"}:
        return _DESKTOP
    if deps & {"nuxt", "astro", "react-scripts", "@angular/core", "@sveltejs/kit", "@vue/cli-service"}:
        return "发现前端项目。" + _PORT + "若已构建静态网页，也可选择含 index.html 的发布目录。"
    if deps & {"express", "koa", "fastify", "@nestjs/core", "hono"}:
        return "发现 Node.js 服务特征。" + _PORT + "只有 API 时，请接入配套前端。"
    if isinstance(package.get("bin"), (str, dict)) and package["bin"]:
        return _CLI
    return ""


def _python_hint(file: Path) -> str:
    source = _text(file)
    if not source:
        return ""
    imports = set(re.findall(r"(?m)^[ \t]*(?:import|from)[ \t]+(\w+)\b", source))
    if file.name == "manage.py" and "django" in imports:
        return "发现 Django 管理入口。" + _PORT
    if "gradio" in imports:
        return "发现 Gradio。请先启动应用，再用启动信息中的本机 HTTP 端口添加项目。"
    if re.search(r"\b(?:HTTPServer|ThreadingHTTPServer|run_app|serve_forever|uvicorn\.run)\s*\(", source):
        return ""
    if imports & {"tkinter", "PySide6", "PySide2", "PyQt5", "PyQt6", "wx", "customtkinter"}:
        return _DESKTOP
    if imports & {"argparse", "click", "typer"}:
        return _CLI
    if file.name in {"main.py", "cli.py", "__main__.py"} and re.search(r"(?m)^print[ \t]*\(", source):
        return "发现 Python 脚本。若只输出到终端，请先提供网页界面，再接入本机 HTTP 端口。"
    return ""


def _split(root: Path) -> bool:
    def includes(names, markers):
        return any(regular(root / name, directory=True) and
                   any(regular(root / name / marker) for marker in markers)
                   for name in names)

    return (includes(("frontend", "client", "web", "ui"), ("package.json", "index.html")) and
            includes(("backend", "server", "api"), ("package.json", "main.py", "app.py",
                     "manage.py", "requirements.txt", "pyproject.toml", "pom.xml", "go.mod")))


def suggest_entry(path: Path) -> str:
    """Suggest a next step. Only inspect fixed names, never follow manifest paths or run code."""
    try:
        path = path.absolute()
        if str(path).startswith(("//", "\\\\")) or path == path.parent:
            return ""
        try:
            local_directory(path)
            single = False
        except ValueError:
            local_directory(path.parent)
            if not regular(path):
                return ""
            single = True
    except (OSError, ValueError):
        return ""

    def present(names):
        if single:
            return path.name in names
        return any(regular(path / name) for name in names)

    if not single and _split(path):
        return ("发现前后端目录。请按项目说明启动所需服务，在「添加项目」填写前端网页的本机 HTTP 端口。"
                "若前端直接调用 localhost 上的 API，请先配置同源代理。")
    if present(_COMPOSE):
        return ("发现 Docker Compose 配置。启动容器后请选「Docker 映射端口」，"
                "填写映射到电脑的 HTTP 端口，也可以粘贴单条端口映射。")
    if present(("Dockerfile", "Containerfile")):
        return ("发现容器构建文件。请按项目说明运行容器并映射网页端口，"
                "选择「Docker 映射端口」，填写电脑上实际开放的 HTTP 端口。")
    if present(("next.config.js", "next.config.mjs", "next.config.ts")):
        return _NEXT
    if not single or path.name == "package.json":
        hint = _node_hint(path if single else path / "package.json")
        if hint:
            return hint
    files = [path] if single else (path / name for name in _PYTHON)
    for file in files:
        if file.name in _PYTHON:
            hint = _python_hint(file)
            if hint:
                return hint
    if present(("pom.xml", "build.gradle", "build.gradle.kts", "go.mod", "composer.json", "Cargo.toml")):
        return "发现项目构建文件。若项目提供网页，" + _PORT
    return ""
