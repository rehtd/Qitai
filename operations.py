"""Desktop-only service diagnostics, explicit dependency installation and opt-in upkeep."""
import asyncio
import importlib.metadata
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import urlsplit

from aiohttp import web

from manifest import local_directory, node_start, regular
from network import LAN, TAILNET
import desktop
from services import command, listener_state, listening, project_python, service_config, service_directory, system_python

RUNTIMES = {"python": ("Python", 8000), "flask": ("Flask", 5000), "fastapi": ("FastAPI", 8000),
            "streamlit": ("Streamlit", 8501), "node": ("Node.js", 3000), "vite": ("Vite", 5173)}
PY_MODULES = {"streamlit": ["streamlit"], "flask": ["flask"], "fastapi": ["fastapi", "uvicorn"]}
IDLE = (0, 5, 15, 30, 60, 120)


def _read(file):
    if not regular(file):
        return ""
    try:
        with file.open("rb") as source:
            return source.read(262144).decode("utf-8-sig", "replace")
    except OSError:
        return ""


def _package(root):
    try:
        data = json.loads(_read(root / "package.json"))
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


def _node_deps(package):
    return {name: version for kind in ("dependencies", "devDependencies")
            if isinstance(package.get(kind), dict) for name, version in package[kind].items()}


def _service(script, runtime, contents=""):
    title, port = RUNTIMES[runtime]
    if runtime in ("python", "node"):
        hint = re.search(r"(?:\bport\s*=\s*|\.listen\(\s*|PORT\s*\|\|\s*)(\d{4,5})\b", contents, re.I)
        if hint and 1024 <= int(hint[1]) <= 65535:
            port = int(hint[1])
    return dict(kind="service", name=script.parent.name[:60] or title, script=str(script), runtime=runtime,
                url=f"http://127.0.0.1:{port}", shared=False, icon="code", color="violet", group="本地服务",
                desc=f"{title} · {script.name} · 请确认端口 {port}"[:150])


def suggest_services(path):
    """Only read explicit local files. No imports, package scripts, processes or port probes."""
    path = Path(path)
    given = regular(path)
    try:
        folder = local_directory(path.parent if given else path)
    except ValueError:
        return []
    rows = []
    if not given or path.name == "package.json":
        package = _package(folder)
        if "vite" in _node_deps(package):
            rows.append(_service(folder / "package.json", "vite"))
        entry = node_start(folder)
        if entry:
            row = _service(entry, "node", _read(entry))
            row.update(nodeRoot=str(folder), name=folder.name[:60])
            rows.append(row)
        main = package.get("main")
        scripts = [main] if isinstance(main, str) and re.fullmatch(r"[\w-]+\.[mc]?js", main) else []
        scripts.extend(["server.js", "server.mjs", "server.cjs", "app.js", "index.js", "index.mjs"])
        names = [] if given else ["app.py", "main.py", "server.py", "streamlit_app.py", "api.py"]
        names.extend(dict.fromkeys(scripts))
    else:
        names = [path.name]
    for name in names:
        script = folder / name
        if any(r['script'] == str(script) for r in rows):
            continue
        code = _read(script)
        if not code:
            continue
        if script.suffix.lower() == ".py":
            if re.search(r"(?m)^\s*(?:from|import)\s+streamlit\b", code):
                runtime = "streamlit"
            elif re.search(r"=\s*(?:fastapi\.)?FastAPI\s*\(", code):
                runtime = "fastapi"
            elif re.search(r"=\s*(?:flask\.)?Flask\s*\(", code):
                runtime = "flask"
            elif given or re.search(r"\b(?:HTTPServer|TCPServer|ThreadingHTTPServer|run_app)\s*\(", code):
                runtime = "python"
            else:
                continue
        elif script.suffix.lower() in (".mjs", ".js", ".cjs"):
            if not given and not re.search(r"\.listen\s*\(", code):
                continue
            runtime = "node"
        else:
            continue
        rows.append(_service(script, runtime, code))
    return rows


# Only plain registry dependencies are candidates for an explicit installation.
# Requirements files can contain arbitrary indexes, paths and includes. Never
# forward the file wholesale or execute a package's install scripts.
_PY_REQ = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9_.-]*)(?:\[[\w.,-]+\])?"
                     r"(?:\s*(?:==|>=|<=|~=|!=|>|<)[\w.*+-]+(?:,\s*(?:==|>=|<=|~=|!=|>|<)[\w.*+-]+)*)?")
_NODE_NAME = re.compile(r"(?:@[A-Za-z0-9_-][\w.-]*/)?[A-Za-z0-9_][\w.-]*")
_NODE_VER = re.compile(r"(?:latest|\*|[~^<>=\d][\d.\w+*~^<>=| -]*)")
PYTHON = "Scripts/python.exe" if os.name == "nt" else "bin/python"


def _plain_path(folder):
    return not os.path.lexists(folder) or (folder.is_dir() and folder.resolve() == folder)


def _npm():
    node = shutil.which("node")
    if node:
        cli = Path(node).parent / "node_modules/npm/bin/npm-cli.js"
        if cli.is_file():
            return [node, str(cli)]
        npm = shutil.which("npm")
        if npm and Path(npm).resolve().name == "npm-cli.js":
            return [node, str(Path(npm).resolve())]
    return []


def _python_plan(script, runtime):
    root = script.parent
    try:
        python = project_python(script)
    except ValueError as exc:
        return [], [], "", str(exc)
    parent = Path(python).parent.parent
    env = parent if (parent.parent == root and parent.name in (".venv", "venv")) else None
    target = env or root / ".venv"
    available = {}
    # Never traverse a linked environment while reading an untrusted proposal.
    if env and (not _plain_path(env) or not _plain_path(env / ("Lib" if os.name == "nt" else "lib"))):
        return [], [], "", "虚拟环境目录使用链接，请在可信环境中手动检查依赖。"
    requirements = root / "requirements.txt"
    raw = _read(requirements)
    if os.path.lexists(requirements) and (not regular(requirements) or requirements.stat().st_size > 262144
                                         or (requirements.stat().st_size and not raw)):
        return [], [], "", "请在项目目录手动检查 requirements.txt。"
    unsupported = False
    for line in raw.splitlines():
        req = line.partition("#")[0].strip()
        if not req:
            continue
        match = _PY_REQ.fullmatch(req)
        if not match or len(req) > 256:
            unsupported = True
            continue
        available[match[1].lower()] = req
    for module in PY_MODULES.get(runtime, []):
        available.setdefault(module, module)
    if not available:
        return [], [], "", "依赖含自定义来源或复杂条件，需要手动处理。" if unsupported else ""
    if len(available) > 128:
        return [], [], "", "依赖清单超过 128 项，请手动安装。"
    if env:
        paths = [env / "Lib/site-packages"] if os.name == "nt" else list((env / "lib").glob("python*/site-packages"))
        if any(not _plain_path(base) for base in paths):
            return [], [], "", "虚拟环境使用链接，请在可信环境中手动检查依赖。"
        names = [p.name.split("-", 1)[0] for base in paths for p in base.glob("*.dist-info")]
        have = {re.sub("[-_.]+", "-", name.lower()) for name in names}
        missing = [value for name, value in available.items() if re.sub("[-_.]+", "-", name) not in have]
    elif desktop.BUNDLED:
        # Only inspect a project's own venv. A system interpreter need not match our runtime.
        if _plain_path(target) and not os.path.lexists(target) and not unsupported:
            return [], list(available.values()), str(target), ""
        return [], [], "", "请在项目旁准备独立虚拟环境并检查声明的依赖。"
    else:
        missing = []
        for name, value in available.items():
            try:
                importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                missing.append(value)
    if unsupported:
        return missing, [], "", "依赖含自定义来源或复杂条件，需要手动处理。"
    if not missing:
        return [], [], "", ""
    if (not _plain_path(target) or (env and not regular(env / "pyvenv.cfg"))
            or (not env and os.path.lexists(target))):
        return missing, [], "", "虚拟环境目录不是可用的独立环境，请手动检查。"
    # A new venv starts empty, even if some packages are in the host interpreter.
    return missing, missing if env else list(available.values()), str(target), ""


def _node_plan(root, runtime, *, production=False):
    pkg = _package(root)
    # A direct Node server needs runtime dependencies. Development tools are optional.
    deps = _node_deps({"dependencies": pkg.get("dependencies")}) if production else _node_deps(pkg)
    if not pkg and ((root / "package.json").exists() or runtime == "vite"):
        return [], [], "", "请检查项目的 package.json。"
    valid = {n: v for n, v in deps.items() if _NODE_NAME.fullmatch(n)
             and isinstance(v, str) and len(v) <= 128 and _NODE_VER.fullmatch(v)}
    modules = root / "node_modules"
    if not _plain_path(modules):
        return [], [], "", "node_modules 目录使用链接，请在可信环境中手动检查依赖。"
    missing = [name for name in valid if not (modules / name / "package.json").is_file()]
    if runtime == "vite" and "vite" not in valid:
        return [*missing, "vite"], [], "", "请先在 package.json 中声明 Vite，或手动安装。"
    if (len(deps) > 128 or len(valid) != len(deps)
            or any(k in pkg for k in ("workspaces", "overrides", "optionalDependencies"))
            or any(os.path.lexists(root / f) for f in (".npmrc", "npm-shrinkwrap.json"))):
        return missing[:128], [], "", "项目使用自定义或工作区依赖，请手动安装。"
    if missing and not _npm():
        return missing, [], "", "未找到本机 Node.js 或 npm。"
    return missing, [f"{n}@{valid[n]}" for n in missing], str(modules), ""


def _plan(config):
    script = Path(config["script"])
    if not script.is_file():
        return [], [], "", "未找到服务入口，请编辑项目路径。"
    runtime = config["runtime"]
    if runtime in ("node", "vite"):
        try:
            directory = service_directory(config)
        except ValueError as exc:
            return [], [], "", str(exc)
        return _node_plan(directory, runtime, production=bool(config.get("nodeRoot")))
    return _python_plan(script, runtime)


def _log_hint(path):
    """Show a diagnosis rather than copying raw service output into the manager."""
    if not regular(path):
        return ""
    try:
        with path.open("rb") as f:
            f.seek(max(0, f.seek(0, 2) - 16384))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    if re.search("EADDRINUSE|Address already in use|WinError 10048", tail, re.I):
        return "日志提示启动端口冲突，请修改服务监听端口或先关闭占用程序。"
    if re.search(r"ERR_REQUIRE_ESM|Cannot use import statement outside a module|ERR_UNKNOWN_FILE_EXTENSION", tail):
        return "日志提示模块格式不兼容。请核对 Node.js 版本和打包方式，或启动构建后的网页再填端口。"
    if re.search(r"Error loading ASGI app|Could not import module|Could not locate a Flask application", tail):
        return "日志提示框架未找到应用。请检查模块名、应用变量与工作目录，或先自行启动后填端口。"
    if re.search(r"ENOSPC|No space left on device|WinError 112", tail, re.I):
        return "日志提示磁盘空间不足，请检查项目和临时文件所在磁盘。"
    match = re.search(r"""(?:No module named|Cannot find (?:module|package)) ["']([\w@.-]{1,72})["']""", tail)
    if match:
        return f"日志提示缺少模块 {match[1]}，请核对项目依赖和运行环境。"
    if "Cannot find module" in tail or "FileNotFoundError" in tail or "ENOENT" in tail:
        return "日志提示文件未找到，请核对入口、资源路径和工作目录。"
    if re.search("PermissionError|EACCES|Access is denied", tail):
        return "日志提示权限不足，请检查项目目录或端口权限。"
    if "SyntaxError" in tail:
        return "日志提示脚本语法错误，请检查启动文件。"
    return ""


async def _process(args, cwd):
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        if await asyncio.wait_for(proc.wait(), 240):
            raise ValueError("安装工具返回失败，请检查网络、软件源和环境权限，或在项目目录手动安装。")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def _install(config, plan):
    _, packages, destination, _ = plan
    root = service_directory(config)
    if config["runtime"] in ("node", "vite"):
        cli = _npm()
        if not cli:
            raise ValueError("未找到可用的 npm。")
        await _process([*cli, "install", "--ignore-scripts", "--no-audit", "--no-fund", "--no-save",
                        "--package-lock=false", "--workspaces=false", "--global=false", "--include=dev",
                        "--prefix", str(root), *packages], root)
    else:
        env = Path(destination)
        # A failed first installation must not switch the working project to an
        # incomplete interpreter. Isolate just the directory we created, never
        # rename a pre-existing environment or delete any files.
        created = None
        try:
            if not env.exists():
                env.mkdir()
                created = env.stat()
                await _process([system_python(), "-I", "-m", "venv", str(env)], root)
            if not _plain_path(env) or not regular(env / "pyvenv.cfg"):
                raise ValueError("虚拟环境无效，请先手动检查。")
            await _process([str(env / PYTHON), "-I", "-m", "pip", "--isolated", "install",
                            "--disable-pip-version-check", "--no-input", "--only-binary=:all:", *packages], root)
        except (ValueError, OSError, asyncio.TimeoutError, asyncio.CancelledError):
            if (created and env == root / ".venv" and env.resolve() == env
                    and env.parent.resolve() == root and os.path.samestat(created, env.stat())):
                env.rename(root / (".venv-incomplete-" + secrets.token_hex(6)))
            raise


def _inspect(config, log=None):
    try:
        missing, install, destination, issue = _plan(config)
    except (OSError, RuntimeError):
        missing, install, destination, issue = [], [], "", "无法读取依赖目录，请检查路径和访问权限。"
    try:
        tool = command(config)[0]
    except ValueError as exc:
        tool = ""
        issue = issue or str(exc)
    except (OSError, RuntimeError):
        tool = ""
        issue = issue or "无法读取启动入口，请检查脚本路径和访问权限。"
    if not issue and desktop.BUNDLED and install and not missing:
        issue = "未检测到项目虚拟环境。可确认后新建 .venv 并安装声明的依赖。"
    if not issue and missing:
        issue = f"缺少 {len(missing)} 项声明的依赖。"
    return dict(missing=missing, packages=install, destination=destination, issue=issue, tool=tool,
                hint=_log_hint(log) if log else "")


def preflight(row):
    """Read-only check of an explicitly proposed launch. No version commands or imports."""
    runtime = row["runtime"]
    try:
        config = service_config(row["url"], row["script"], runtime, row.get("nodeRoot", ""))
        info = _inspect(config)
    except ValueError as exc:
        return dict(level="warn", runtime=RUNTIMES[runtime][0], message=str(exc), missing=[], tool="")
    issue = info["issue"]
    if info["packages"]:
        issue += " 添加后可在「运行与诊断」核对安装方案。"
    return dict(level="warn" if issue else "ok", runtime=RUNTIMES[runtime][0],
                tool=info["tool"], missing=info["missing"],
                message=issue or "未发现启动环境缺项。请核对监听端口和入口脚本。")


def connection_snapshot(hub, addresses):
    """Allowlisted states only. Never serialize network records, credentials, errors or library data."""
    now = time.time()
    networks = {}
    for row in addresses or ():
        try:
            address = ipaddress.IPv4Address(row["ip"])
        except (ValueError, KeyError, TypeError):
            continue
        if address in TAILNET:
            networks[str(address)] = "private"
        elif any(address in block for block in LAN):
            networks[str(address)] = "lan"
    kinds = set(networks.values())
    network = ("unknown" if addresses is None else "both" if len(kinds) == 2 else next(iter(kinds), "none"))
    selected = hub.state["address"]
    if not selected:
        access = "off"
    elif addresses is None:
        access = "unknown"
    elif selected not in networks:
        access = "changed"
    elif selected not in hub.managers:
        access = "stopped"
    else:
        access = networks[selected]
    extra = hub.tail.active
    secondary = ("ready" if extra in hub.managers and networks.get(extra) == "private"
                 else "waiting" if hub.tail.desired or extra else "off")
    discovery = ("off" if access != "lan" else "ready" if hub.discovery.active else "manual")
    ticket = hub.invite
    invitation = ("none" if not ticket else "expired" if ticket["expires"] <= now or ticket["attempts"] <= 0
                  else "valid")
    devices = hub.maintenance.devices()
    pairing = ("none" if not devices else "recent" if any(0 <= now - d["last"] < 75 for d in devices)
               else "paired")
    items = hub.state["items"]
    projects = ("empty" if not items else "shared" if any(i["shared"] for i in items) else "private")
    version = hub.distribution.current
    return dict(version=version if re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){2}", version) else "",
                edition="bundle" if desktop.BUNDLED else "source", network=network, access=access,
                secondary=secondary, discovery=discovery, invitation=invitation, pairing=pairing,
                projects=projects, apk="available" if hub.mobile.universal.is_file() else "absent")


class Operations:
    def __init__(self, hub):
        self.hub = hub
        self.processes = hub.processes
        self.worker = None
        self.messages = {}
        self.restarts = {}
        self.pending = {}
        self.jobs = {}

    def policy(self, item):
        row = self.hub.state.get("servicePolicies", {}).get(item["id"], {})
        if row.get("config") != item["config"]:
            return dict(idle=0, restart=False)
        return dict(idle=row["idle"], restart=row["restart"])

    async def start(self):
        if not self.worker:
            self.worker = asyncio.create_task(self.watch())

    async def close(self):
        jobs = list(self.jobs.values())
        if self.worker:
            jobs.append(self.worker)
            self.worker = None
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def watch(self):
        while True:
            await asyncio.sleep(10)
            await self.tick()

    async def tick(self):
        # A manual stop removes the child. Do not resurrect a stopped, edited
        # or deleted service or launch anything just because the hub started.
        for key, proc in list(self.processes.children.items()):
            async with self.hub.lock:
                if self.processes.children.get(key) is not proc or key in self.processes.installing:
                    continue
                try:
                    item = self.hub.lib.find(key)
                    cfg = item["config"]
                    if item["kind"] != "service" or not cfg.get("script"):
                        continue
                    policy = self.policy(item)
                    now = time.monotonic()
                    if proc.poll() is not None:
                        await self.processes.stop(key)
                        if not policy["restart"]:
                            self.messages[key] = "进程已退出，请查看诊断并重新打开。"
                            continue
                        retries = [t for t in self.restarts.get(key, []) if now - t < 600]
                        if len(retries) >= 2:
                            self.messages[key] = "十分钟内已尝试重启两次，请检查服务后手动启动。"
                            continue
                        self.restarts[key] = [*retries, now]
                        await self.processes.start(item)
                        self.messages[key] = "服务异常退出后已自动重启。"
                    elif policy["idle"] and now - self.processes.access.get(key, now) >= policy["idle"] * 60:
                        url = self.processes.upstream(item)["url"]
                        ours, active = await asyncio.to_thread(listener_state, proc, urlsplit(url).hostname, cfg["target"])
                        if active:
                            self.processes.access[key] = now
                        elif ours and now - self.processes.access.get(key, now) >= policy["idle"] * 60:
                            await self.processes.stop(key)
                            self.messages[key] = "闲置时间已到，服务已停止。下次打开时将按需启动。"
                except (ValueError, OSError, KeyError, web.HTTPBadGateway) as exc:
                    self.messages[key] = f"自动管理未完成，请查看诊断。{exc}"

    async def detail(self, item):
        key, config = item["id"], item["config"]
        managed = bool(config.get("script"))
        owned = self.processes.owned(key)
        busy = key in self.processes.installing
        result = dict(id=key, name=item["name"], managed=managed, url=config["url"], owned=owned,
                      busy=busy, policy=self.policy(item), note=self.messages.get(key, ""), missing=[])
        host = urlsplit(config["url"]).hostname
        hosts = ("127.0.0.1", "::1") if host == "localhost" else (host,)
        live = None
        for host in hosts:
            if await listening(config["target"], host):
                live = host
                break
        if not managed:
            return dict(result, level="ok" if live else "warn", runtime="已运行的服务",
                        listening=bool(live),
                        nextStep=("请在浏览器确认该端口实际提供的页面和权限。" if live else
                                  "先用电脑浏览器打开上方地址。若来自 Docker，请检查容器是否正在运行，并填写映射到电脑的端口。"),
                        message="目标端口有响应，由外部程序管理。" if live else "目标端口没有响应，请先启动服务。")
        result["runtime"] = RUNTIMES[config["runtime"]][0]
        result.update(await asyncio.to_thread(_inspect, config, self.hub.lib.path.parent / f"{key}.log"))
        issue = result.get("issue")
        result["listening"] = bool(live)
        next_step = ""
        if live:
            ours, _ = await asyncio.to_thread(listener_state, self.processes.children.get(key), live, config["target"])
            if not ours:
                issue = "目标端口有响应，但无法确认属于此项目。请检查占用情况，栖台不会停止其他程序。"
                next_step = "如已自行启动，请编辑项目并选择「使用已运行的服务」。若要按需启动，请让脚本与服务地址使用同一个空闲端口。"
        elif owned:
            issue = "进程正在运行，但目标端口没有响应。"
            next_step = "请等待启动完成后重新检查，或核对运行配置中的服务地址和监听端口。"
        if not issue and not owned and not busy:
            issue = result["hint"] or self.processes.failures.get(key, "")
        if not issue and not owned and key in self.processes.children:
            issue = "进程已退出，请检查启动日志。"
        if (not issue and not owned and result["note"]
                and any(w in result["note"] for w in ("失败", "超时", "已退出", "两次", "未完成"))):
            issue = result["note"]
        if busy:
            return dict(result, level="ok", nextStep="", message="安装中，完成后可重新检查。")
        if not next_step and result["packages"] and not owned:
            next_step = "可先查看安装方案，核对来源和环境后再安装。也可自行安装后重新检查。"
        if not next_step and issue and not owned:
            next_step = "修改后重新检查并打开。若需要自定义启动命令，可先自行运行，再编辑为「使用已运行的服务」。"
        return dict(result, level="warn" if issue else "ok", nextStep=next_step,
                    message=issue or ("已启动并核对服务端口。" if owned else "已配置按需启动。"))

    async def summary(self):
        rows = []
        for item in list(self.hub.state["items"]):
            if item["kind"] == "service":
                row = await self.detail(item)
                rows.append({k: row[k] for k in ("id", "name", "level", "message", "owned", "missing")})
        return rows

    async def install(self, key, cfg, plan):
        try:
            await _install(cfg, plan)
            self.messages[key] = "安装已完成，请核对依赖状态。"
        except asyncio.TimeoutError:
            self.messages[key] = "安装超时，请检查软件源或网络。"
        except (ValueError, OSError) as exc:
            self.messages[key] = f"安装失败。{exc}"
        finally:
            self.processes.installing.discard(key)
            self.jobs.pop(key, None)

    async def handle(self, action, data):
        if action == "ops/support":
            # Like other ops actions this is restricted to the loopback manager.
            # Do not open listeners, issue invites, contact update sites or inspect user projects.
            try:
                rows = await asyncio.wait_for(asyncio.to_thread(self.hub.distribution.addresses), 4)
            except (OSError, ValueError, RuntimeError, asyncio.TimeoutError):
                rows = None
            return connection_snapshot(self.hub, rows)
        key = data.get("id")
        item = self.hub.lib.find(key)
        if item["kind"] != "service":
            raise ValueError("请选择服务项目。")
        if action == "ops/status":
            return await self.detail(item)
        cfg = item["config"]
        if not cfg.get("script"):
            raise ValueError("外部服务由启动它的程序管理。")
        async with self.hub.lock:
            if self.hub.lib.find(key) is not item:
                raise ValueError("配置已改变，请刷新。")
            if key in self.processes.installing:
                raise ValueError("正在安装依赖，请等待完成。")
            if action == "ops/configure":
                idle, restart = data.get("idle"), data.get("restart")
                if type(idle) is not int or idle not in IDLE or type(restart) is not bool:
                    raise ValueError("请选择有效的自动管理策略。")
                policies = self.hub.state.setdefault("servicePolicies", {})
                policies[key] = dict(config=dict(cfg), idle=idle, restart=restart)
                self.hub.lib.save()
                return self.policy(item)
            if action == "ops/start":
                await self.processes.start(item)
                self.messages[key] = "已核对服务进程和端口。"
                return {"owned": self.processes.owned(key)}
            if action not in ("ops/preview", "ops/install"):
                raise ValueError("不支持此操作。")
            if self.processes.owned(key):
                raise ValueError("请先停止此服务，再安装依赖。")
            plan = await asyncio.to_thread(_plan, cfg)
            if not plan[1] or plan[3]:
                raise ValueError(plan[3] or "没有可以安装的缺失依赖。")
            if action == "ops/preview":
                token = secrets.token_urlsafe(24)
                self.pending[key] = (token, time.monotonic() + 120, dict(cfg), plan)
                return dict(token=token, packages=plan[1], destination=plan[2])
            preview = self.pending.pop(key, None)
            if (not preview or preview[0] != data.get("token") or preview[1] < time.monotonic()
                    or preview[2] != cfg or preview[3] != plan or data.get("confirmed") is not True):
                raise ValueError("请重新核对安装范围并确认。")
            self.processes.installing.add(key)
            self.jobs[key] = asyncio.create_task(self.install(key, cfg, plan))
            self.messages[key] = "安装任务已启动。"
            return {"busy": True}
