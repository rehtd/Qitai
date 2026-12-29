"""Explicit release checks and local network guidance. No self-executing updater."""
import asyncio
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import time
import zipfile

import aiohttp
from aiohttp import web

_FILES = {"windows": "Qitai-Setup-x64.exe", "android": "Qitai-Universal.apk", "portable": "Qitai-Windows-x64.zip"}
_VERSION = r"(?:0|[1-9]\d{0,7})(?:\.(?:0|[1-9]\d{0,7})){2}"
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")


def repository(value):
    if not isinstance(value, str) or (value and not _REPO.fullmatch(value)):
        raise ValueError("请填写可信 GitHub 公开仓库的所有者和仓库名，或留空关闭联网检查。")
    return value


def version(value):
    return tuple(int(i) for i in value.split(".")) if value else (0, 0, 0)


def parse_release(repo, data, *, preview=False):
    repository(repo)
    if not repo or not isinstance(data, dict) or data.get("draft") or (data.get("prerelease") and not preview):
        raise ValueError("未找到稳定发行版。")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch("v?" + _VERSION, tag, re.ASCII):
        raise ValueError("发行标签应采用 v1.8.0 或 1.8.0 格式。")
    result = {"version": tag.lstrip("v"), "assets": {}}
    if data.get("prerelease"):
        result["preview"] = True
    if not isinstance(data.get("assets"), list):
        raise ValueError("发行资源格式错误。")
    for platform, name in _FILES.items():
        url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
        for row in data.get("assets", []):
            if (not isinstance(row, dict) or row.get("name") != name or row.get("state") != "uploaded"
                    or str(row.get("browser_download_url")).lower() != url.lower()):
                continue
            digest = row.get("digest")
            if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                result["assets"][platform] = {"url": row["browser_download_url"], "sha256": digest[7:]}
                break
    if not {"windows", "android"}.intersection(result["assets"]):
        raise ValueError("发行版缺少带 SHA-256 摘要的标准安装包。")
    return result


def select_preview(repo, rows):
    """Opt-in beta channel. Only use complete, versioned, non-draft releases."""
    choices = []
    if isinstance(rows, list):
        for row in rows:
            try:
                release = parse_release(repo, row, preview=True)
            except ValueError:
                continue
            if {"windows", "android"}.issubset(release["assets"]):
                choices.append(release)
    if not choices:
        raise ValueError("近期没有同时提供电脑和安卓安装包及 SHA-256 的发行版。")
    return max(choices, key=lambda r: (version(r["version"]), not r.get("preview")))


def apk_info(path):
    try:
        with zipfile.ZipFile(path) as apk:
            meta = apk.getinfo("assets/universal-version.txt")
            if meta.file_size > 40:
                return {}
            name = apk.read(meta).decode("ascii").strip()
            if not re.fullmatch(_VERSION, name, re.ASCII):
                return {}
        return {"version": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    except (OSError, KeyError, ValueError, RuntimeError, zipfile.BadZipFile):
        return {}


def tail_status(rows):
    """Run only a system-installed CLI, never a project working-directory binary."""
    if os.name == "nt":
        candidates = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale/tailscale.exe"]
    else:
        candidates = [Path(p) for p in ("/usr/bin/tailscale", "/usr/local/bin/tailscale",
                                       "/Applications/Tailscale.app/Contents/MacOS/Tailscale")]
    cli = next((p for p in candidates if p.is_absolute() and p.is_file()), None)
    detected = [r["ip"] for r in rows if r.get("rank") == 1]
    info = {"status": "unverified" if detected else "missing", "candidate": detected, "ip": ""}
    if cli:
        try:
            raw = subprocess.run([str(cli), "status", "--json"], stdout=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            status = json.loads(raw)
            running = status.get("BackendState") == "Running"
            ip = next((ip for ip in detected if ip in status.get("TailscaleIPs", [])), "")
            info.update(status=("ready" if ip else "no-ip") if running else "offline", ip=ip if running else "")
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
            info["status"] = "unknown"
    return info


class Distribution:
    def __init__(self, hub, current, addresses):
        self.hub, self.current, self.addresses = hub, current, addresses
        self.config = hub.lib.path.parent / "updates.json"
        self.lock = asyncio.Lock()
        self.cache = None

    def repo(self):
        if not self.config.exists():
            return ""
        return repository(json.loads(self.config.read_text("utf-8"))["repository"])

    def preview(self, repo):
        if not repo or not self.config.exists():
            return False
        settings = json.loads(self.config.read_text("utf-8"))
        return settings.get("repository") == repo and settings.get("preview") is True

    async def latest(self, repo, manual):
        async with self.lock:
            preview = self.preview(repo)
            key = (repo, preview)
            if self.cache and self.cache[0] == key and time.monotonic() < self.cache[1] and not manual:
                return self.cache[2]
            suffix = "?per_page=20" if preview else "/latest"
            url = f"https://api.github.com/repos/{repository(repo)}/releases{suffix}"
            try:
                async with self.hub.client.get(url, headers={"Accept": "application/vnd.github+json",
                        "Accept-Encoding": "identity", "User-Agent": "Qitai/" + self.current},
                        allow_redirects=False, timeout=aiohttp.ClientTimeout(total=8)) as reply:
                    if reply.status != 200:
                        raise ValueError("发行源暂不可用，请检查公开仓库、发行渠道或请求限额。")
                    raw = bytearray()
                    async for block in reply.content.iter_chunked(16384):
                        raw.extend(block)
                        if len(raw) > 1048576:
                            raise ValueError("发行信息过大。")
                    release = (select_preview if preview else parse_release)(repo, json.loads(raw))
            except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError, TypeError, RecursionError) as exc:
                raise ValueError("暂时无法读取 GitHub 发行信息，请稍后再试。") from exc
            self.cache = (key, time.monotonic() + 300, release)
            return release

    async def phone(self, ip):
        apk = await asyncio.to_thread(apk_info, self.hub.mobile.universal)
        message = "使用电脑提供的安卓安装包。" if apk else "电脑没有可识别版本的安卓安装包。"
        try:
            repo = self.repo()
            if repo:
                rel = await self.latest(repo, False)
                if "android" in rel["assets"] and version(rel["version"]) > version(apk.get("version")):
                    return dict(rel["assets"]["android"], source="github", version=rel["version"],
                                message=("公开测试版 · " if rel.get("preview") else "") + "来自电脑配置的 GitHub 发行源 " + repo)
        except (OSError, ValueError, KeyError, TypeError):
            message = "在线检查失败。" + message
        return dict(source="local", message=message, version=apk.get("version", ""),
                    url=f"http://{ip}:{self.hub.port}/android/Qitai-Universal.apk" if apk else "",
                    sha256=apk.get("sha256", ""))

    async def handle(self, action, data):
        if action == "distribution/dual":
            await self.hub.tail.configure(data)
            action = "distribution/network"
        if action == "distribution/network":
            rows = await asyncio.to_thread(self.addresses)
            tail = await asyncio.to_thread(tail_status, rows)
            active = self.hub.state["address"]
            return dict(tail=tail, extra=self.hub.tail.active, desired=self.hub.tail.desired,
                        addresses=rows, selected=active if active in self.hub.managers else "",
                        discovery=self.hub.discovery.active, error=self.hub.discovery.error)
        if action not in ("distribution/config", "distribution/status", "distribution/check"):
            raise web.HTTPNotFound()
        if action == "distribution/config":
            repo = repository(data.get("repository"))
            tmp = self.config.with_suffix(".new")
            tmp.write_text(json.dumps({"repository": repo, "preview": bool(repo) and data.get("preview") is True}), encoding="utf-8")
            tmp.replace(self.config)
            self.cache = None
        repo = self.repo()
        local = await asyncio.to_thread(apk_info, self.hub.mobile.universal)
        result = dict(repository=repo, preview=self.preview(repo), current=self.current, android=local)
        if action == "distribution/check" and repo:
            release = await self.latest(repo, True)
            result.update(release=release, newer=version(release["version"]) > version(self.current))
        return result


class TailAccess:
    """Optional, explicitly chosen second listener. Never choose a new IP after a network change."""
    def __init__(self, hub, addresses):
        self.hub = hub
        self.addresses = addresses
        self.path = hub.lib.path.parent / "remote.json"
        self.desired = self.active = ""
        self.task = None
        self.changed = asyncio.Event()

    def _eligible(self, address):
        from network import LAN, TAILNET
        try:
            primary = ipaddress.IPv4Address(self.hub.state["address"])
            return (any(primary in subnet for subnet in LAN)
                    and isinstance(address, str) and ipaddress.IPv4Address(address) in TAILNET)
        except ValueError:
            return False

    async def _verified(self, address):
        if not self._eligible(address):
            return False
        rows = await asyncio.to_thread(self.addresses)
        tail = await asyncio.to_thread(tail_status, rows)
        return tail["status"] == "ready" and tail["ip"] == address

    def _watch(self):
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._monitor())
        self.changed.set()

    async def start(self):
        if not self.path.is_file():
            return
        try:
            config = json.loads(self.path.read_text("utf8"))
            if config.get("primary") != self.hub.state["address"] or not self._eligible(config.get("ip")):
                return
            self.desired = config["ip"]
            await self.reconcile()
            self._watch()
        except (OSError, AttributeError, ValueError, TypeError):
            # A malformed auxiliary preference must not prevent starting the local library.
            return

    async def _monitor(self):
        while True:
            self.changed.clear()
            if not self.desired:
                await self.changed.wait()
                continue
            try:
                await asyncio.wait_for(self.changed.wait(), 45 if self.active else 15)
            except asyncio.TimeoutError:
                await self.reconcile()

    async def reconcile(self):
        target = self.desired
        if not target:
            return
        valid = await self._verified(target)
        async with self.hub.lock:
            if self.desired != target:
                return
            if not valid:
                await self._detach()
            elif not self.active:
                try:
                    self.hub.managers[target] = await self.hub.manager(target)
                except OSError:
                    return
                self.active = target

    async def _detach(self, keep=""):
        old, self.active = self.active, ""
        if old and old != keep and old in self.hub.managers:
            await self.hub.managers.pop(old).cleanup()
            await self.hub.unmount(ip=old)

    async def reset(self, keep=""):
        if self.desired or self.path.is_file():
            self.path.unlink(missing_ok=True)
        self.desired = ""
        self.changed.set()
        await self._detach(keep)

    async def configure(self, data):
        async with self.hub.lock:
            if data.get("enabled") is False:
                await self.reset()
                return
            target = data.get("ip")
            primary = self.hub.state["address"]
            if (data.get("enabled") is not True or primary not in self.hub.managers
                    or data.get("primary") != primary or not await self._verified(target)):
                raise ValueError("请先开启局域网手机访问，并确认 Tailscale 已连接，再刷新地址。")
            if self.desired and self.desired != target:
                raise ValueError("原组网地址已变化，请先关闭原来的额外访问，再重新开启。")
            if self.active == target:
                return
            runner = await self.hub.manager(target)
            try:
                tmp = self.path.with_suffix(".new")
                tmp.write_text(json.dumps(dict(primary=primary, ip=target)), encoding="utf8")
                tmp.replace(self.path)
            except OSError:
                await runner.cleanup()
                raise
            self.hub.managers[target] = runner
            self.active = self.desired = target
            self._watch()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
