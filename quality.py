"""Desktop-only test controls. No caller-supplied commands, paths, URLs or launch arguments."""
import asyncio
import json
import os
import re
import subprocess
import threading
import time
import webbrowser

import desktop
from qa.__main__ import atomic, exclusive
from qa.suite import COMPAT_SUITES, GROUPS, ROOT, SUITES, plan, snapshot, source_id

RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}")
TERMINAL = {"passed", "failed", "cancelled"}


def recommend(changes):
    changed = set(changes)
    if changed == {"native"}:
        return "android"
    if changed == {"desktop"}:
        return "browser"
    if changed == {"qa"}:
        return "quick"
    # Shared UI and backend changes can affect the web client and native app.
    return "full"


def valid_sources(groups):
    return (isinstance(groups, dict) and groups.keys() == GROUPS.keys()
            and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in groups.values()))


def ordinary(path):
    return path.is_file() and not path.is_symlink() and path.resolve() == path


def busy(output):
    if not (output / ".running").exists():
        return False
    try:
        with exclusive(output):
            return False
    except SystemExit:
        return True


def read_report(output, key):
    if not isinstance(key, str) or not RUN_ID.fullmatch(key):
        return None
    path = output / key / "report.json"
    try:
        if not ordinary(path) or path.stat().st_size > 2_000_000:
            return None
        data = json.loads(path.read_text("utf-8"))
        if (not isinstance(data, dict) or data.get("id") != key or data.get("status") not in TERMINAL | {"running"}
                or data.get("suite") not in SUITES or not isinstance(data.get("stages"), list)
                or not data["stages"] or not all(isinstance(s, dict) for s in data["stages"])):
            return None
        return data
    except (ValueError, OSError, TypeError, RuntimeError):
        return None


def summarize(report, fingerprint, running):
    stages = report["stages"]
    status = report["status"]
    if status == "running" and not running:
        status = "interrupted"
    stable = (report.get("stale") is False and valid_sources(report.get("sources"))
              and report.get("fingerprint") == fingerprint == source_id(report["sources"]))
    passed = sum(s.get("status") == "passed" for s in stages)
    verified = (stable and report["suite"] == "full" and status == "passed" and passed == len(stages)
                and all(s.get("exit") == 0 for s in stages)
                and [s.get("id") for s in stages] == [s["id"] for s in plan("full")])
    label = next((s.get("label") for s in stages if s.get("status") in {"running", "failed"}), "")
    return dict(id=report["id"], label=SUITES[report["suite"]], status=status, matched=stable,
                verified=verified, compatibility=report['suite'] in COMPAT_SUITES, full=report["suite"] == "full", passed=passed, total=len(stages), stage=str(label)[:80],
                started=str(report.get("started", ""))[:19], videos=sum(bool(s.get("video")) + (len(s["related"]) if isinstance(s.get("related"),dict) else 0) for s in stages))


class Quality:
    def __init__(self, hub, root=ROOT):
        self.root = root.resolve()
        self.output = self.root / "test-output"
        self.settings = hub.lib.path.parent / "quality.json"
        self.nested = os.environ.get("QITAI_TEST_RUN") == "1"
        self.lock = asyncio.Lock()
        self.task = self.process = None
        self.failure = ""
        self.pending = None
        self.watched = None
        if not self.nested and self.settings.exists():
            try:
                groups = json.loads(self.settings.read_text("utf-8")).get("watch")
                if valid_sources(groups):
                    self.watched = groups
            except (OSError, ValueError, AttributeError):
                self.failure = "自动测试设置不可用，请重新开启。"

    async def start(self):
        if self.watched and (not self.task or self.task.done()):
            self.task = asyncio.create_task(self._watch())

    async def close(self):
        # A launched QA job owns its lock and output; closing the dashboard
        # must not strand an emulator by killing the parent test process.
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    def _remember(self, sources):
        atomic(self.settings, json.dumps({"watch": sources}))
        self.watched = sources
        self.pending = None

    def _running(self):
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return True
            self.process = None
            self.failure = "上次启动的测试未通过，请查看报告及运行环境。" if code else ""
        return busy(self.output)

    def _status(self):
        sources = snapshot(self.root)
        fingerprint = source_id(sources)
        running = self._running()
        history = []
        baseline = None
        if self.output.is_dir() and self.output.resolve() == self.output:
            for key in sorted((p.name for p in self.output.iterdir() if RUN_ID.fullmatch(p.name)), reverse=True)[:32]:
                report = read_report(self.output, key)
                if not report:
                    continue
                if (baseline is None and report["suite"] not in COMPAT_SUITES
                        and report["status"] == "passed" and report.get("stale") is False):
                    if valid_sources(report.get("sources")):
                        baseline = report["sources"]
                history.append(summarize(report, fingerprint, running and not history))
                if len(history) == 12:
                    break
        old = baseline or self.watched
        changes = [name for name in sources if old and old.get(name) != sources[name]]
        # A more recent failure on these sources invalidates an older success.
        eligible = False
        if not running:
            for row in history:
                if row["compatibility"]:
                    continue
                if not row["matched"] or row["status"] != "passed":
                    break
                if row["full"]:
                    eligible = row["verified"]
                    break
        return dict(history=history, changed=[GROUPS[key] for key in changes], suggested=recommend(changes),
                    baseline=bool(old), fingerprint=fingerprint, eligible=eligible, running=running,
                    watch=bool(self.watched), nested=self.nested, failure=self.failure)

    def _launch(self, suite):
        if not isinstance(suite, str) or suite not in SUITES:
            raise ValueError("请检查测试范围。")
        if self.nested:
            raise ValueError("隔离测试中不能再次启动测试。")
        if self.output.resolve() != self.output or (self.output / ".running").is_symlink():
            raise ValueError("测试输出目录或锁文件不能使用链接。")
        if self._running():
            raise ValueError("已有测试在运行，请等待本轮完成。")
        self.process = subprocess.Popen(
            [desktop._python(), "-B", "-m", "qa", "--suite", suite], cwd=self.root,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", QITAI_TEST_RUN="1"))
        threading.Thread(target=self.process.wait, daemon=True).start()
        self.failure = ""

    def _observe(self, now):
        if not self.watched or self.nested:
            return
        current = snapshot(self.root)
        if current == self.watched:
            self.pending = None
            return
        if not self.pending or self.pending[0] != current:
            self.pending = (current, now)
            return
        if now - self.pending[1] < 20 or self._running():
            return
        suite = recommend(key for key in current if current[key] != self.watched[key])
        self._launch(suite)
        self._remember(current)

    async def _watch(self):
        while self.watched:
            await asyncio.sleep(8)
            async with self.lock:
                try:
                    await asyncio.to_thread(self._observe, time.monotonic())
                except (OSError, ValueError):
                    self.failure = "自动测试启动失败，请检查本机环境并重新开启。"
                    self.watched = None

    def _open(self, key):
        if self.nested:
            raise ValueError("隔离测试不会在电脑上打开外部窗口。")
        if not read_report(self.output, key):
            raise ValueError("未找到对应的测试报告。")
        page = self.output / key / "index.html"
        if not ordinary(page) or not webbrowser.open(page.as_uri()):
            raise ValueError("请在本机 test-output 目录中打开对应报告。")
        return {"opened": True}

    async def handle(self, action, data):
        if action == "quality/open":
            return await asyncio.to_thread(self._open, data.get("id"))
        async with self.lock:
            if action == "quality/watch":
                enabled = data.get("enabled")
                if self.nested or type(enabled) is not bool:
                    raise ValueError("无法启用自动回归，请检查设置。")
                if enabled and data.get("confirmed") is not True:
                    raise ValueError("请先确认允许本机自动运行仓库中的测试代码。")
                sources = await asyncio.to_thread(snapshot, self.root) if enabled else None
                await asyncio.to_thread(self._remember, sources)
                self.failure = ""
                if enabled:
                    await self.start()
                else:
                    await self.close()
            elif action == "quality/run":
                sources = await asyncio.to_thread(snapshot, self.root) if self.watched else None
                await asyncio.to_thread(self._launch, data.get("suite"))
                if sources:
                    await asyncio.to_thread(self._remember, sources)
            elif action != "quality/status":
                raise ValueError("未知的测试操作。")
            return await asyncio.to_thread(self._status)

    async def check_release(self, data):
        # Existing clients can still publish without a claimed QA result.
        if "tested" in data:
            state = await self.handle("quality/status", {})
            if not state["eligible"] or data["tested"] != state["fingerprint"]:
                raise ValueError("源码或测试结果已变化，请重新核对后发布。")
