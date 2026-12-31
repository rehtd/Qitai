"""Local, fixed test plan. Test processes never receive a production data directory."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
SUITES = {"full": "完整回归", "quick": "基础检查", "browser": "浏览器回归", "android": "安卓回归",
          "compat": "真实项目兼容性", "compat-local": "真实项目兼容性（不含 Docker）"}
# Never fetch or execute third-party applications during ordinary regression or release.
COMPAT = {
    "ai": "Python AI · rembg 背景分离",
    "vue": "Vue · tomatoClock 番茄钟",
    "react": "React · drawDB 数据库设计",
    "wbo": "Node.js · WBO 协作白板",
    "memos": "Go · Memos 原生发行版",
    "tools": "单页 HTML · Simon 工具箱",
    "docker": "Docker · Memos 容器",
}
COMPAT_SUITES = {"compat", "compat-local"}
# id, label, suites besides full, command, timeout
PLAN = [
    ("web", "管理端脚本", "quick browser", "node --check web/app.js", 30),
    ("js-inbox", "内置消息阅读器", "quick browser", "node --check web/inbox.js", 30),
    ("js-inbox-bridge", "手机离线消息接口", "quick browser", "node --check web/inbox-bridge.js", 30),
    ("js-inbox-admin", "推送管理界面", "quick browser", "node --check web/inbox-admin.js", 30),
    ("js-station", "分享站访问页", "quick browser", "node --check sharing/assets/gate.js", 30),
    ("js-exchange", "分享中心", "quick browser", "node --check web/exchange.js", 30),
    ("guest", "访客端脚本", "quick browser", "node --check guest/gate.js", 30),
    ("js-smart", "项目识别脚本", "quick browser", "node --check web/smart.js", 30),
    ("js-ops", "服务运维脚本", "quick browser", "node --check web/operations.js", 30),
    ("js-quality", "测试中心脚本", "quick browser", "node --check web/quality.js", 30),
    ("js-desktop", "桌面管理脚本", "quick browser", "node --check web/desktop.js", 30),
    ("js-guide", "连接与版本指南", "quick browser", "node --check web/guide.js", 30),
    ("js-progress", "项目进度接口", "quick browser", "node --check web/qitai-sync.js", 30),
    ("js-migration", "迁移界面", "quick browser", "node --check web/migration.js", 30),
    ("versions", "桌面与安卓版本一致性", "quick", "python -B tools/check_version.py", 40),
    ("core", "服务端与通用功能", "quick", "python -B -W error::ResourceWarning -m unittest discover -s tests -v", 300),
    ("build", "安卓构建配置", "quick android", "python -B android/tests/test_build.py", 60),
    ("discovery", "局域网发现与重连", "quick android", "python -B android/tests/test_discovery.py", 60),
    ("bundle", "界面包签名与回滚", "android", "python -B android/tests/test_bundles.py", 120),
    ("share-store", "安卓分享签名与独立存储", "android", "python -B android/tests/test_sharing.py", 220),
    ("store", "离线存储与增量校验", "android", "python -B android/tests/test_offline.py", 180),
    ("smoke", "项目管理与配对", "browser", "python -B tests/smoke.py", 180),
    ("inbox", "消息阅读、订阅和操作", "browser", "python -B tests/inbox_smoke.py", 180),
    ("connection", "离线页与连接恢复", "browser android", "python -B tests/offline_smoke.py", 120),
    ("exchange", "独立分享、接收与版本更新", "browser", "python -B tests/exchange_smoke.py", 240),
    ("sharing", "访客权限与撤销", "browser", "python -B tests/share_smoke.py", 150),
    ("phone-visitors", "手机授权与好友体验", "browser", "python -B tests/phone_visitor_smoke.py", 150),
    ("station-volume", "分享文件去重与流式 ZIP", "browser", "python -B tests/station_volume.py", 150),
    ("station-https", "分享站 HTTPS、二维码与作品域隔离", "browser", "python -B tests/station_https.py", 140),
    ("https", "本地 HTTPS 转发", "browser", "python -B tests/share_https.py", 120),
    ("smart", "项目识别与批量接入", "browser", "python -B tests/smart_smoke.py", 150),
    ("operations", "服务环境与运行选项", "browser", "python -B tests/operations_smoke.py", 120),
    ("desktop", "设备、备份与健康检查", "browser", "python -B tests/desktop_smoke.py", 180),
    ("quality", "测试与发布联动", "browser", "python -B tests/quality_smoke.py", 120),
    ("intake-discovery", "开发端口与工作区自动发现", "browser", "python -B tests/discovery_smoke.py", 120),
    ("site", "发布网站交互演示与下载链接", "browser", "python -B tests/site_smoke.py", 120),
    ("first-session", "从空项目库到个性化和隐私确认", "browser", "python -B tests/first_session.py", 120),
    ("support", "连接诊断与脱敏反馈", "browser", "python -B tests/support_smoke.py", 120),
    ("feedback-web", "自愿反馈、未配对入口、匿名统计和撤回", "browser", "python -B tests/feedback_web_smoke.py", 150),
    ("feedback-admin", "反馈管理、隐私隔离与消息去重", "browser", "python -B tests/feedback_admin_smoke.py", 150),
    ("guide", "入门、分发与跨端进度", "browser", "python -B tests/guide_smoke.py", 120),
    ("migration", "加密备份与跨实例恢复", "browser", "python -B tests/migration_smoke.py", 120),
    ("sharing-desktop", "分享中心双端操作录屏", "browser", "python -B qa/exchange_run.py", 300),
    ("browser", "浏览器操作录屏", "browser", "python -B qa/browser_run.py", 300),
    ("peer", "两部未配对手机双向直传与断开后打开", "android", "python -B qa/peer_run.py", 960),
    ("android", "安卓模拟器录屏", "android", "python -B qa/android_run.py", 600),
    ("sharing-android", "安卓接收、版本订阅与离线副本", "android", "python -B qa/sharing_run.py", 600),
    ("routes", "自动选路、身份验证与后台收件", "android", "python -B qa/route_run.py", 600),
    ("move", "旧版迁入统一客户端与离线进度保留", "android", "python -B qa/move_run.py", 720),
    ("project-screen", "安卓横竖屏、全屏与下载确认", "android", "python -B android/tests/project_screen.py", 600),
    ("universal", "统一客户端安装、动态更新与覆盖升级", "android", "python -B qa/universal_run.py", 600),
]
RECORDERS = {"move", "peer", "browser", "android", "universal", "routes", "sharing-android", "sharing-desktop"}


# Compare content, not mtimes, Git history or test artifacts. Keep new projects,
# mutable instance data, installed SDKs, build output and reports outside the scan.
GROUPS = {"web": "手机界面", "desktop": "电脑与访客界面", "native": "安卓原生",
          "server": "电脑服务", "qa": "测试与示例"}


def snapshot(root=ROOT):
    from releases import WEB_FILES, EXTRA_WEB

    groups = {name: hashlib.sha256() for name in GROUPS}

    def include(name, path):
        if not path.is_file() or path.is_symlink() or path.resolve() != path:
            return
        digest = groups[name]
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\x00")
        file_hash = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(131072), b""):
                file_hash.update(block)
        digest.update(file_hash.digest())

    for path in sorted(root.glob("*.py")):
        include("server", path)
    include("server", root / "requirements.txt")
    for name in ("tools/check_source.py", "tools/check_version.py", "tools/build_site.py", "tools/first_use.py", "examples/port-only/demo.py"):
        include("qa", root / name)
    for name in (".dockerignore", "packaging/station/Dockerfile", "packaging/station/compose.yml"):
        include("server", root / name)
    include("native", root / "android/build.py")
    include("native", root / "android/publish_feed.py")
    include("native", root / "web/qitai-sync.js")
    include("native", root / "android/AndroidManifest.xml")
    for name, directory in (("desktop", "web"), ("desktop", "guest"), ("qa", "site"), ("native", "android/src"),
                            ("native", "android/res"), ("qa", "qa"), ("qa", "tests"),
                            ("qa", "android/tests"), ("server", "tools/windows"), ("server", "control"), ("server", "feedback_service"), ("server", "sharing"),
                            ("server", "packaging/windows"), ("qa", "examples/hello"), ("qa", "sdk"), ("qa", "examples/messages")):
        base = root / directory
        for path in sorted(base.rglob("*")):
            if set(path.relative_to(base).parts) & {"__pycache__", "test-output", "node_modules", ".state"}:
                continue
            if path.suffix.lower() not in {".py", ".js", ".css", ".html", ".svg", ".png", ".txt",
                                            ".json", ".webmanifest", ".java", ".xml", ".cs", ".cmd", ".ps1", ".ico", ".manifest"}:
                continue
            mobile = directory == "web" and (path.relative_to(base).as_posix() in WEB_FILES or
                any(path.name in group for group in EXTRA_WEB.values()))
            include("web" if mobile else name, path)
    return {key: value.hexdigest() for key, value in groups.items()}


def source_id(groups):
    return hashlib.sha256(json.dumps(groups, sort_keys=True).encode("utf-8")).hexdigest()


def plan(suite):
    if suite not in SUITES:
        raise ValueError(suite)
    if suite in COMPAT_SUITES:
        return [dict(id="compat-" + key, label=label, timeout=480 if key == "docker" else 300, status="waiting",
                     command="python -B -m qa.compat --case " + key)
                for key, label in COMPAT.items() if suite == "compat" or key != "docker"]
    return [dict(id=key, label=label, command=cmd, timeout=limit, status="waiting")
            for key, label, groups, cmd, limit in PLAN if suite == "full" or suite in groups.split()]


def clean(text):
    """Keep troubleshooting detail, without copying local account names or invites into HTML."""
    for path, name in ((ROOT, "<repo>"), (Path(tempfile.gettempdir()), "<temp>"), (Path.home(), "<home>")):
        for spelling in (str(path), path.as_posix(), str(path).replace("\\", "\\\\")):
            text = re.sub(re.escape(spelling), name, text, flags=re.I if os.name == "nt" else 0)
    text = text.replace("\r\n", "\n").replace("\r", "")
    text = re.sub(r"(?i)((?:pair|password|token|secret|code|X-Device|Authorization)[\"']?\s*[:=]\s*[\"']?)[^\s&\"',}]+",
                  r"\1***", text)
    return re.sub(r"(?i)(https?://[^\s/'\"]+)/[^\s'\"]+", r"\1/…", text).strip()


def check_recording(folder, key):
    """Decode the actual file, including its tail, and reject unusable chapter indexes."""
    import av
    path = folder / f"{key}.mp4"
    with av.open(str(path)) as source:
        stream = source.streams.video[0]
        if stream.codec_context.name != "h264" or not stream.duration:
            raise ValueError("需要带时长的 H.264 录屏")
        duration = float(stream.duration * stream.time_base)
        frames = 0
        end = -1
        for frame in source.decode(stream):
            if frame.time is None or frame.time < end or frame.is_corrupt:
                raise ValueError("视频帧异常或时间倒退")
            end = frame.time
            frames += 1
        if frames < 2 or duration < 1 or (stream.frames and frames != stream.frames):
            raise ValueError("录屏过短或帧不完整")
    steps = json.loads((folder / "steps.json").read_text(encoding="utf-8"))
    if not isinstance(steps, list) or not steps:
        raise ValueError("没有录制操作步骤")
    last = 0
    for step in steps:
        t = step["t"]
        if not (isinstance(t, (float, int)) and math.isfinite(t) and last <= t < duration
                and isinstance(step["label"], str) and step["label"].strip()):
            raise ValueError("录屏步骤缺少名称或时间超出视频")
        last = t
    return dict(path=f"{key}/{path.name}", duration=duration, frames=frames,
                steps=[{"t": s["t"], "label": clean(s["label"])} for s in steps])


def stop(proc):
    if proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        proc.wait(timeout=25)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        import psutil
        try:
            children = psutil.Process(proc.pid).children(recursive=True)
        except psutil.Error:
            children = []
        for child in reversed(children):
            try:
                if child.name().lower() not in ("adb", "adb.exe"):
                    child.kill()
            except psutil.Error:
                pass
    except (ImportError, OSError):
        pass
    finally:
        proc.kill()
        proc.wait()


def check_compat(folder, key):
    """Only attach evidence from this run, for the requested project and version."""
    from qa.compat import receipt, recipe

    data = json.loads((folder / "result.json").read_text("utf-8"))
    expected = receipt(recipe(key.removeprefix("compat-")))
    if not isinstance(data, dict) or any(data.get(k) != v for k, v in expected.items()):
        raise ValueError("项目版本与用例不符")
    images, steps = data.get("images"), data.get("steps")
    if (data.get("finished") is not True or not isinstance(steps, list) or len(steps) < 7
            or not all(isinstance(t, str) and t.strip() for t in steps)
            or not isinstance(images, list) or not images):
        raise ValueError("缺少操作记录、移除验证或截图")
    for name in images:
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]+\.png", name):
            raise ValueError("截图文件名无效")
        path = folder / name
        if path.resolve() != path or not path.is_file() or path.stat().st_size < 64:
            raise ValueError("截图文件异常")
        with path.open("rb") as stream:
            if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("截图格式无效")
            stream.seek(-12, 2)
            if stream.read() != b"\0\0\0\0IEND\xaeB\x60\x82":
                raise ValueError("截图不完整")
    notes = data.get("notes", [])
    if not isinstance(notes, list) or not all(isinstance(t, str) for t in notes):
        raise ValueError("兼容性限制说明无效")
    return dict(**expected, steps=[clean(t) for t in steps], notes=[clean(t) for t in notes], images=images)


def execute(stage, run, cancel=None):
    """Optional one fresh emulator run for a missing UI label, retaining both attempts."""
    initial = stage.copy()
    _execute(stage, run, cancel)
    key = stage["id"]
    if not (os.environ.get("QITAI_QA_RETRY_UI") == "1" and stage.get("status") == "failed"
            and key in {"move", "android", "universal", "routes", "sharing-android", "peer", "project-screen"}
            and stage.get("exit") not in (0, None) and "未找到模拟器界面元素" in stage.get("log", "")
            and not (cancel and cancel.is_set())):
        return
    first = stage.copy()
    saved = run / ("first-" + key)
    if key in RECORDERS:
        (run / key).rename(saved)
    else:
        saved.mkdir()
    (saved / "attempt.json").write_text(json.dumps(first, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{key} 未找到模拟器控件，首轮日志和录屏保留在 {saved.name}，即将用全新设备复测。", flush=True)
    stage.clear()
    stage.update(initial)
    try:
        _execute(stage, run, cancel)
    finally:
        stage["firstAttempt"] = dict(status="failed", exit=first["exit"], elapsed=first["elapsed"],
                                     evidence=saved.name + "/attempt.json")
        stage["log"] = ("首次未通过 · " + saved.name + "\n" + first["log"][-1800:] +
                        "\n\n新模拟器完整复测\n" + stage.get("log", ""))
        stage["elapsed"] = round(first["elapsed"] + stage.get("elapsed", 0), 2)


def _execute(stage, run, cancel=None):
    key = stage["id"]
    args = stage["command"].split()
    if args[0] == "python":
        args[0] = sys.executable
    compatibility = key.startswith("compat-")
    if key in RECORDERS or compatibility:
        folder = run / key
        folder.mkdir()
        args.extend(["--out", str(folder)])
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", QITAI_TEST_RUN="1")
    # Assertions in the integration scripts must run, even on an optimized host.
    env.pop("PYTHONOPTIMIZE", None)
    started = time.monotonic()
    stage["status"] = "failed"
    lines = ""
    failure = ""
    try:
        with tempfile.TemporaryFile() as log:
            proc = subprocess.Popen(args, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
            try:
                if cancel is not None:
                    while proc.poll() is None:
                        if cancel.wait(.2):
                            stop(proc)
                            raise KeyboardInterrupt
                        if time.monotonic() - started > stage["timeout"]:
                            raise subprocess.TimeoutExpired(args, stage["timeout"])
                stage["exit"] = proc.wait(timeout=stage["timeout"])
            except subprocess.TimeoutExpired:
                failure = f"运行超过 {stage['timeout']} 秒，已中止。"
                stop(proc)
            except KeyboardInterrupt:
                stop(proc)
                raise
            finally:
                log.seek(0)
                lines = clean(log.read().decode("utf-8", "replace"))
        # A background HTTP task can fail after the foreground UI checks
        # have succeeded. Keep the recording but fail this release gate.
        if not failure and stage["exit"] == 0 and re.search(
                r"(?m)^(?:Traceback \(most recent call last\):|(?:ERROR:asyncio:)?"
                r"(?:Task exception was never retrieved|Future exception was never retrieved|"
                r"Task was destroyed but it is pending!|Unhandled exception(?: in .*)?)\s*$)", lines):
            failure = "子进程记录了未处理的后台异常，请检查日志。"
        if not failure and stage["exit"] == 0:
            if key in ("core", "build", "discovery"):
                count = re.search(r"(?m)^Ran (\d+) tests? in ", lines)
                if not count or not int(count[1]):
                    raise ValueError("未发现有效的单元测试结果")
                stage["tests"] = int(count[1])
                skipped = re.search(r"skipped=(\d+)", lines)
                if skipped:
                    stage["skipped"] = int(skipped[1])
                    raise ValueError("包含跳过的用例，未完成全部验证")
            if compatibility:
                stage["compat"] = check_compat(folder, key)
                stage["tests"] = len(stage["compat"]["steps"])
            if key in RECORDERS:
                stage["video"] = check_recording(folder, key)
                if key == "peer":
                    # Include the sender and return trip as playable evidence, not
                    # just the receiving phone's recording.
                    for clip in ("sender", "return"):
                        extra = check_recording(folder / clip, clip)
                        extra["path"] = "peer/" + extra["path"]
                        stage.setdefault("related", {})[clip] = extra
            stage["status"] = "passed"
        elif key in RECORDERS and (folder / f"{key}.mp4").exists():
            # Keep usable evidence after a failed assertion. The stage remains failed.
            try:
                stage["video"] = check_recording(folder, key)
            except Exception as exc:
                failure += "\n录屏未能通过完整性检查 " + clean(str(exc))
    except KeyboardInterrupt:
        stage["status"] = "cancelled"
        failure = "用户取消了本轮测试。"
        raise
    except Exception as exc:
        failure = clean(f"{type(exc).__name__}: {exc}")
    finally:
        stage["elapsed"] = round(time.monotonic() - started, 2)
        stage["log"] = (lines + "\n" + failure).strip()[-64000:]
        if stage["status"] == "failed" and not stage["log"]:
            stage["log"] = f"子进程异常退出，退出码 {stage.get('exit', '?')}。"
