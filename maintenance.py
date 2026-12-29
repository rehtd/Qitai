"""Desktop-only diagnostics. Network checks never change a listener or choose a new origin."""
import asyncio
from pathlib import Path
import shutil
import time

from aiohttp import web

import desktop
from backups import History
from library import _available


class Maintenance:
    def __init__(self, hub):
        self.hub = hub
        self.history = History(hub)
        self.activity = {}

    def seen(self, device, action, data):
        if device is None:
            return
        row = self.activity.setdefault(device["id"], {})
        row["seen"] = int(time.time())
        if action == "manifest-served":
            row.update(project=data["id"], checked=row["seen"])

    def devices(self):
        now = int(time.time())
        result = []
        projects = {i["id"]: i["name"] for i in self.hub.state["items"] if i["shared"]}
        for device in self.hub.state["devices"]:
            if device["expires"] <= now:
                continue
            d = self.activity.get(device["id"], {})
            v, seen = self.hub.mobile.versions.get(device["id"], (0, 0))
            result.append(dict(id=device["id"], version=v, name=device["name"], since=device["since"],
                               last=max(seen, d.get("seen", 0)), project=projects.get(d.get("project")),
                               checked=d.get("checked", 0)))
        return result

    async def handle(self, action, data):
        if action == "health/check":
            return await self.check()
        if action == "health/devices":
            return {"devices": self.devices(), "saved": self.hub.state["address"]}
        if action == "health/history":
            return {"rows": self.history.list(), "error": self.history.error}
        if action == "health/backup":
            from backups import encode
            async with self.hub.lock:
                return {"id": self.history.save(encode(self.hub.state), manual=True)}
        if action == "health/preview":
            async with self.hub.lock:
                return self.history.prepare(data.get("id"))[0]
        if action == "health/restore":
            return await self.history.restore(data)
        raise web.HTTPNotFound()

    async def check(self):
        from server import addresses, LOOP
        hub = self.hub
        history = self.history
        rows = []

        def row(name, info, action="", warn=False, **extra):
            rows.append(dict(label=name, info=info, action=action, warn=warn, **extra))

        row("电脑端服务", f"正在运行 · 端口 {hub.port}")
        addresses_now = await asyncio.to_thread(addresses)
        active = hub.state["address"]
        addr = next((a for a in addresses_now if a["ip"] == active), None)
        if not active:
            row("手机访问", "仅本机使用", "connect")
        elif addr and active in hub.managers:
            n = sum(1 for d in self.devices() if time.time() - d["last"] < 75)
            row("手机访问", f"{addr['label']} · {active} · 近期有请求的设备 {n} 台", "connect")
        else:
            row("手机访问", "上次的网络不可用，请检查 Wi-Fi 或私有组网并重新选择地址。", "connect", True)
        try:
            current = await hub.mobile.admin("mobile/status", {})
            if desktop.BUNDLED:
                ok = current["universal"]
                row("栖台安卓版", "安装包可用 · 首次配对请核对电脑指纹" if ok else "安装包缺失，请重新安装栖台。",
                    "connect", not ok)
            else:
                message = "有未发布的界面变更" if current["changed"] else "与本机界面一致"
                row("安卓界面", f"已发布 v{current['version']} · {message}", "releases")
        except (OSError, ValueError):
            row("安卓界面", "暂时无法读取发布记录，请检查本机签名或文件。", "connect" if desktop.BUNDLED else "releases", True)
        free = shutil.disk_usage(hub.lib.path.parent).free
        row("存储空间", f"可用 {free/1024**3:.1f} GiB", warn=free < 512*1024**2)
        try:
            versions = history.list()
            faulty = sum(v["count"] is None for v in versions)
            info = (time.strftime("%Y-%m-%d %H:%M", time.localtime(versions[0]["created"])) +
                    f" · 共 {len(versions)} 份") if versions else "项目配置变更后自动保存"
            if faulty:
                info += f" · {faulty} 份损坏"
            row("配置备份", history.error or info, "history", bool(faulty or history.error))
        except OSError:
            row("配置备份", "备份目录不可用", "history", True)
        ops = await hub.ops.summary()
        for item in ops:
            row(item["name"], item["message"], "ops", item["level"] != "ok", id=item["id"])
        items = list(hub.state["items"])
        busy = {hub.port, *hub.lib.visitor_ports}
        for it in items:
            busy.update([it["port"], it["config"].get("target")])
        for it in items:
            key, port = it["id"], it["port"]
            if it["kind"] == "static" and not Path(it["config"]["path"]).is_file():
                row(it["name"], "文件已移动或不可用", "edit" if it.get("imported") else "repair", True, id=key)
            elif port and (LOOP, key) not in hub.sites and not _available(port):
                suggestion = next((p for p in range(18701, 19213) if p not in busy and _available(p)), 0)
                row(it["name"], f"项目端口 {port} 被占用" + (f"，可改用 {suggestion}" if suggestion else ""),
                    "fix-port", True, id=key, port=suggestion)
        for root in hub.state.get("roots", []):
            if not Path(root).is_dir():
                row("扫描目录失效", root, "roots", True)
        return {"rows": rows, "projects": len(items), "issues": sum(item["warn"] for item in rows)}
