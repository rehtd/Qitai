"""Desktop-only bridge. Client experiences and private administration share no keys."""
import asyncio
from contextlib import suppress
import ipaddress
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess

from aiohttp import web, ClientError, ClientSession, ClientTimeout, DummyCookieJar

from releases import _atomic

SITE = "https://feedback.rehtd.top"
FAIL = "暂时无法连接体验中心，请稍后重试。"
EVENTS = {"launch", "add", "pair", "open", "return", "pair_fail"}
CATEGORIES = {"problem": "使用问题", "connection": "连接", "install": "安装",
              "experience": "首次体验", "suggestion": "建议", "rating": "体验评分"}
PLATFORM = {"android": "安卓", "windows": "Windows", "browser": "浏览器", "other": "其他"}
STAGES = {"launch": "启动", "add": "接入", "pair": "配对", "open": "打开项目",
          "offline": "离线", "share": "分享", "update": "更新", "other": "其他"}
STATES = ("new", "doing", "fixed", "closed")
ID = re.compile(r"[0-9a-f]{16}")
VERSION = re.compile(r"(?:[0-9]{1,5}\.){2}[0-9]{1,5}")


def _checked(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(FAIL)
    return path


def _operator(folder):
    try:
        if folder.resolve() != folder.absolute() or (folder / "disabled").exists():
            return None
        conf = json.loads(_checked(folder / "config.json", 1024).read_bytes())
        if not isinstance(conf, dict) or conf.get("enabled") is not True or conf.get("schema") != 1:
            return None
        host = conf["host"]
        if not isinstance(host, str) or str(ipaddress.IPv4Address(host)) != host or not shutil.which("ssh"):
            return None
        for name in ("admin.key", "hosts"):
            _checked(folder / name, 16384)
        return {"host": host, "notify": conf.get("notify") is True}
    except (ValueError, KeyError, OSError, TypeError, RuntimeError):
        return None


async def rpc(folder, conf, action, data):
    """Only the forced JSON RPC account, pinned host, no interactive login or forwarding."""
    args = [shutil.which("ssh"), "-T", "-F", "none", "-i", str(folder / "admin.key"),
            "-o", "StrictHostKeyChecking=yes", "-o", "IdentityAgent=none",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "GlobalKnownHostsFile=none",
            "-o", 'UserKnownHostsFile="' + (folder / "hosts").as_posix() + '"',
            "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=6",
            "qitai-feedback-admin@" + conf["host"]]
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        wire = json.dumps({"action": action, "data": data}, ensure_ascii=False).encode("utf-8")
        output, _ = await asyncio.wait_for(proc.communicate(wire), 18)
        if proc.returncode or len(output) > 1_000_000:
            raise ValueError(FAIL)
        result = json.loads(output)
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ValueError(FAIL)
        return result
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


def _request(action, data):
    if action == "stats":
        return not data
    if action == "list":
        return (not set(data) - {"status", "offset", "limit"} and
                ("status" not in data or data["status"] in STATES) and
                type(data.get("limit", 20)) is int and 1 <= data.get("limit", 20) <= 100 and
                type(data.get("offset", 0)) is int and 0 <= data.get("offset", 0) <= 5000)
    if action == "update":
        return (set(data) == {"id", "status", "reply"} and isinstance(data["id"], str)
                and ID.fullmatch(data["id"]) and data["status"] in STATES
                and isinstance(data["reply"], str) and len(data["reply"]) <= 500)
    return False


async def send_event(action, data):
    """Proxy only fixed-format events from the local desktop UI. No caller URL/headers."""
    client = data.get("client")
    if not isinstance(client, str) or not re.fullmatch("[a-f0-9]{32}", client):
        raise ValueError("体验统计标识无效。")
    if action == "event":
        if (set(data) != {"client", "event", "platform", "os", "version"}
                or not all(isinstance(x, str) for x in data.values())
                or data["event"] not in EVENTS or data["platform"] not in ("windows", "other")
                or not VERSION.fullmatch(data["version"]) or not re.fullmatch("[0-9]{0,3}", data["os"])):
            raise ValueError("体验统计只允许固定的匿名字段。")
    elif action != "forget" or set(data) != {"client"}:
        raise ValueError("统计请求无效。")
    try:
        async with ClientSession(trust_env=False, cookie_jar=DummyCookieJar(),
                                 timeout=ClientTimeout(total=7), auto_decompress=False,
                                 headers={"User-Agent": "Qitai", "Accept-Encoding": "identity"}) as session:
            async with session.post(SITE + "/v1/" + action, json=data, allow_redirects=False) as res:
                if res.status == 200 and res.content_type == "application/json":
                    raw = await res.content.read(1025)
                    if len(raw) <= 1024 and json.loads(raw).get("ok") is True:
                        return {"ok": True}
    except (ValueError, ClientError, OSError, asyncio.TimeoutError, AttributeError):
        pass
    raise ValueError(FAIL)


class Feedback:
    def __init__(self, hub):
        self.hub = hub
        self.folder = hub.lib.path.with_name("feedback-admin").absolute()
        self.job = None
        self.gate = asyncio.Semaphore(3)

    @property
    def enabled(self):
        return _operator(self.folder) is not None

    async def handle(self, action, data):
        if action in ("experience/event", "experience/forget"):
            return await send_event(action.split("/")[1], data)
        cfg = _operator(self.folder)
        cmd = action.partition("/")[2]
        if not cfg or not action.startswith("feedback/") or not _request(cmd, data):
            raise web.HTTPForbidden()
        if self.gate.locked():
            raise ValueError("请等待当前请求完成。")
        async with self.gate:
            try:
                return await rpc(self.folder, cfg, cmd, data)
            except (ValueError, OSError, asyncio.TimeoutError, TypeError):
                raise ValueError("反馈后台暂不可用，请检查专用连接。回复请限 500 字且勿包含联系方式或链接。") from None

    async def tick(self):
        config = _operator(self.folder)
        if not config or not config["notify"]:
            return
        path = self.folder / "notified.json"
        seen = json.loads(_checked(path, 160000).read_bytes()) if path.exists() else []
        if not isinstance(seen, list) or not all(isinstance(k, str) and ID.fullmatch(k) for k in seen):
            raise ValueError(FAIL)
        rows = []
        for offset in range(0, 5000, 50):
            batch = await self.handle("feedback/list", {"status": "new", "offset": offset, "limit": 50})
            entries = batch["items"]
            if not isinstance(entries, list):
                raise ValueError(FAIL)
            rows.extend(entries)
            if len(entries) < 50 or offset + len(entries) >= batch["total"]:
                break
        known = set(seen)
        fresh = [x for x in rows if isinstance(x, dict) and isinstance(x.get("id"), str)
                 and ID.fullmatch(x["id"]) and x["id"] not in known]
        if not fresh:
            return
        # The normal inbox can be read by paired devices. Never forward user text,
        # diagnostics, reply, status receipt, account data or URLs into that feed.
        head = fresh[0]
        kind = CATEGORIES.get(head.get("category"), "反馈")
        phase = STAGES.get(head.get("stage"), "其他")
        device = PLATFORM.get(head.get("platform"), "其他")
        qty = len(fresh)
        summary = f"{device} · {phase} · {kind}" if qty == 1 else f"收到 {qty} 条反馈，最新一条涉及{phase}。"
        detail = f"{summary}\n请在管理电脑打开「设置 → 反馈管理」查看详情和回复。"
        await self.hub.inbox.publish("qitai-feedback", "用户反馈", {
            "externalId": "new-" + head["id"], "title": "栖台收到新反馈",
            "summary": summary, "content": detail, "format": "text", "notify": True,
            "actions": [{"action": "done", "label": "已查看提醒"}, {"action": "snooze", "label": "稍后提醒"}]})
        active = {r.get("id") for r in rows}
        updated = [x["id"] for x in fresh] + [k for k in seen if k in active]
        _atomic(path, json.dumps(updated[:5000]).encode())

    async def watch(self):
        while True:
            try:
                await self.tick()
            except (ValueError, KeyError, OSError, TypeError, web.HTTPException, RuntimeError, asyncio.TimeoutError):
                pass  # fail closed, do not expose report contents or disrupt project access
            await asyncio.sleep(90)

    def start(self):
        cfg = _operator(self.folder)
        if cfg and cfg["notify"] and not self.job:
            self.job = asyncio.create_task(self.watch())

    async def close(self):
        if self.job:
            self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
            self.job = None
