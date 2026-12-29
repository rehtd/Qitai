"""Run from the repository root with python -B -m qa [--suite ...] [--open]."""
import argparse
import base64
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import webbrowser

from .suite import ROOT, SUITES, execute, plan, snapshot, source_id

OUTPUT = ROOT / "test-output"
LABELS = {"waiting": "等待", "running": "运行中", "passed": "通过", "failed": "未通过",
          "cancelled": "已取消", "omitted": "未执行"}


@contextlib.contextmanager
def exclusive(folder):
    """A process lock is released by the OS even after an unclean exit."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".running").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SystemExit("测试中心正在运行或无法锁定输出目录，请查看 test-output/index.html。") from exc
        yield


def revision():
    try:
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=ROOT, timeout=5,
                                           stderr=subprocess.DEVNULL).decode("utf-8", "replace").strip()
        head = git("rev-parse", "--short", "HEAD")
        return head + (" · 工作区有改动" if git("status", "--porcelain") else "")
    except (OSError, subprocess.SubprocessError):
        return "本地源码"


def new_report(suite):
    now = datetime.now().astimezone()
    match = re.search(r'^VERSION\s*=\s*"([^"]+)"', (ROOT / "server.py").read_text("utf-8"), re.M)
    sources = snapshot()
    return dict(sources=sources, fingerprint=source_id(sources), id=now.strftime("%Y%m%d-%H%M%S-%f"), suite=suite, label=SUITES[suite],
                started=now.isoformat(timespec="seconds"), version=match[1] if match else "开发版",
                revision=revision(), status="running", stages=plan(suite))


def atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    for attempt in range(6):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.08)


def recent(folder, current):
    results = []
    for file in sorted(folder.glob("*/report.json"), reverse=True):
        key = file.parent.name
        if key == current or not re.fullmatch(r"\d{8}-\d{6}-\d{6}", key):
            continue
        try:
            old = json.loads(file.read_text("utf-8"))
            if not isinstance(old, dict) or old.get("status") not in ("passed", "failed", "cancelled"):
                continue
            results.append(dict(id=key, **{k: str(old[k]) for k in ("label", "version", "started", "status")}))
        except (KeyError, ValueError, OSError):
            continue
        if len(results) >= 12:
            break
    return results


def render(template, data, prefix="", history=()):
    model = dict(**data, prefix=prefix, history=history, labels=LABELS)
    safe = json.dumps(model, ensure_ascii=False).replace("<", "\\u003c")
    return template.replace("@@MODEL", safe)


def parallel_stages(stages, folder, publish):
    """Run independent desktop and emulator lanes. Only one AVD is active at a time."""
    import concurrent.futures as futures
    import threading
    stop = threading.Event()
    emulators = {"peer", "android", "universal", "routes", "sharing-android", "move", "project-screen"}
    lanes = [iter(s for s in stages if s["id"] in emulators),
             iter(s for s in stages if s["id"] not in emulators)]
    pending = {}
    with futures.ThreadPoolExecutor(max_workers=2) as pool:
        def advance(lane):
            stage = next(lane, None)
            if stage is not None:
                stage["status"] = "running"
                trial = dict(stage)
                pending[pool.submit(execute, trial, folder, stop)] = (lane, stage, trial)
                print(f"开始 {stage['label']}", flush=True)
            publish()

        try:
            for lane in lanes:
                advance(lane)
            while pending:
                done, _ = futures.wait(pending, timeout=1, return_when=futures.FIRST_COMPLETED)
                for task in done:
                    lane, stage, result = pending.pop(task)
                    task.result()
                    stage.update(result)
                    print(f"{stage['label']} {LABELS[stage['status']]} {stage['elapsed']:.1f} 秒", flush=True)
                    if stage["status"] == "failed":
                        print(stage["log"][-650:], flush=True)
                    advance(lane)
        finally:
            stop.set()


def run(suite, output, auto_open=False, parallel=False):
    report = new_report(suite)
    key = report["id"]
    folder = output / key
    folder.mkdir()
    template = Path(__file__).with_name("report.html").read_text("utf-8")
    icon = base64.b64encode((ROOT / "web/icon.svg").read_bytes()).decode("ascii")
    template = template.replace("@@ICON", "data:image/svg+xml;base64," + icon)
    history = recent(output, key)
    start = time.monotonic()

    def publish():
        if not report.get("stale"):
            try:
                report["stale"] = snapshot() != report["sources"]
            except OSError:
                report["stale"] = True
        report["elapsed"] = round(time.monotonic() - start, 2)
        report["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
        atomic(folder / "report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        atomic(folder / "index.html", render(template, report))
        atomic(output / "index.html", render(template, report, key + "/", history))

    stages = report["stages"]
    print(f"栖台 · {report['label']}   V{report['version']}   {report['revision']}")
    print(f"本次报告  {folder / 'index.html'}\n", flush=True)
    try:
        if parallel:
            publish()
            if auto_open:
                try:
                    webbrowser.open((output / "index.html").as_uri())
                except (OSError, webbrowser.Error):
                    print("可手动打开 test-output/index.html 查看进度。")
            parallel_stages(stages, folder, publish)
        for i, stage in enumerate([] if parallel else stages, 1):
            stage["status"] = "running"
            publish()
            if auto_open and i == 1:
                try:
                    webbrowser.open((output / "index.html").as_uri())
                except (OSError, webbrowser.Error):
                    print("可手动打开 test-output/index.html 查看进度。")
            print(f"[{i:02}/{len(stages)}] {stage['label']} … ", end="", flush=True)
            execute(stage, folder)
            print(f"{LABELS[stage['status']]}  {stage['elapsed']:.1f} 秒", flush=True)
            if stage["status"] == "failed":
                print(stage["log"][-650:], flush=True)
    except KeyboardInterrupt:
        report["status"] = "cancelled"
    finally:
        for stage in stages:
            if stage["status"] in ("waiting", "running"):
                stage["status"] = "omitted"
        if report["status"] != "cancelled":
            report["status"] = "passed" if all(s["status"] == "passed" for s in stages) else "failed"
        publish()
    print(f"\n{LABELS[report['status']]} · {report['elapsed']:.1f} 秒   {output / 'index.html'}")
    return {"passed": 0, "failed": 1, "cancelled": 130}[report["status"]]


def main():
    parser = argparse.ArgumentParser(description="栖台自动化测试中心")
    parser.add_argument("--suite", choices=SUITES, default="full", help="默认运行完整测试及八组录屏")
    parser.add_argument("--open", action="store_true", help="启动时在本机浏览器打开进度页")
    parser.add_argument("--parallel", action="store_true", help="让模拟器回归与桌面测试并行，适合资源充足的电脑")
    parser.add_argument("--retry-emulator-ui", action="store_true",
                        help="安卓自动化未找到控件时，在全新模拟器复测该阶段一次，保留首次失败记录")
    args = parser.parse_args()
    if args.retry_emulator_ui:
        os.environ["QITAI_QA_RETRY_UI"] = "1"
    with exclusive(OUTPUT):
        return run(args.suite, OUTPUT, args.open, args.parallel)


if __name__ == "__main__":
    sys.exit(main())
