"""Run only a disposable headless AVD. No saved AVD, phone or production APK is used."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import platform
import psutil
import re
import secrets
import socket
import subprocess
import sys
from time import monotonic, sleep
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from android import build


def release_apk():
    """Select a signed release candidate without replacing the desktop download."""
    candidate = Path(os.environ.get("QITAI_QA_CANDIDATE_APK", ROOT / "dist/Qitai-Universal.apk"))
    if not candidate.is_absolute() or not candidate.is_file() or candidate.is_symlink():
        raise RuntimeError("请指定完整的候选 APK 文件路径。")
    expected = os.environ.get("QITAI_QA_APK_SHA256")
    if expected:
        import hashlib
        if hashlib.sha256(candidate.read_bytes()).hexdigest() != expected:
            raise RuntimeError("待验证的 APK 文件已改变。")
    return candidate.resolve()


def sdk_files():
    try:
        _, platform_jar, _ = build.toolchain()
    except SystemExit as error:
        raise RuntimeError(f"请先配置 Android SDK 和 JDK。{error}") from None
    sdk = platform_jar.parents[2]
    emulator = sdk / "emulator" / ("emulator" + build.EXE)
    override = os.environ.get("QITAI_QA_EMULATOR")
    if override:
        candidate = Path(override)
        if not candidate.is_absolute() or not candidate.is_file():
            raise RuntimeError("QITAI_QA_EMULATOR 应指向 Android Emulator 可执行文件的绝对路径。")
        emulator = candidate.resolve(strict=True)
    adb = sdk / "platform-tools" / ("adb" + build.EXE)
    if not emulator.is_file() or not adb.is_file():
        raise RuntimeError("请在 SDK Manager 安装 Android Emulator 和 Android SDK Platform-Tools。")
    abi = "arm64-v8a" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
    images = []
    for path in (sdk / "system-images").glob(f"android-*/*/{abi}/system.img"):
        target, tag = path.parts[-4:-2]
        version = target.removeprefix("android-")
        if (tag in ("google_apis", "google_apis_playstore", "default")
                and re.fullmatch(r"\d+(\.\d+)?", version) and float(version) >= build.MIN_SDK):
            images.append((float(version), tag, path.parent))
    if not images:
        raise RuntimeError(f"请在 Android SDK Manager 安装 API {build.MIN_SDK} 或更高的 {abi} 手机系统镜像。")
    image = max(images)[2]
    return sdk, emulator, adb, image


def free_port(reservation=None):
    for port in range(5580, 5682, 2):
        with socket.socket() as a, socket.socket() as b:
            try:
                a.bind(("127.0.0.1", port))
                b.bind(("127.0.0.1", port + 1))
                # Keep an auxiliary loopback bind until teardown. Emulator launchers
                # can take seconds before claiming their actual console and ADB ports.
                if reservation is not None:
                    reservation.bind(("127.0.0.1", port + 20000))
                return port
            except OSError:
                pass
    raise RuntimeError("没有空闲的安卓模拟器端口。")


def prepare_avd(home, name, image, sdk):
    folder = home / (name + ".avd")
    folder.mkdir(parents=True)
    target, tag, abi = image.parts[-3:]
    (home / (name + ".ini")).write_text(
        f"avd.ini.encoding=UTF-8\npath={folder}\ntarget={target}\n", "utf-8")
    (folder / "config.ini").write_text(
        f"AvdId={name}\navd.ini.encoding=UTF-8\navd.ini.displayname={name}\n"
        f"abi.type={abi}\nhw.cpu.arch={abi}\nhw.cpu.ncore=8\n"
        f"image.sysdir.1={image.relative_to(sdk)}{os.sep}\ntarget={target}\ntag.id={tag}\n"
        "hw.lcd.width=900\nhw.lcd.height=1800\nhw.lcd.density=360\n"
        "hw.ramSize=2048\nhw.gpu.enabled=yes\nhw.keyboard=yes\nhw.mainKeys=no\n"
        "hw.initialOrientation=portrait\nhw.audioInput=no\nhw.camera.back=none\n"
        "hw.camera.front=none\nhw.sdCard=no\ndisk.dataPartition.size=2G\n"
        "skin.dynamic=yes\nskin.name=900x1800\nskin.path=900x1800\n"
        "fastboot.forceColdBoot=yes\nshowDeviceFrame=no\nvm.heapSize=256\n", "utf-8")


class Emulator:
    def __init__(self, work, package=build.PACKAGE):
        self.package = package
        self.component = f"{package}/{build.PACKAGE}.MainActivity"
        self.sdk, self.emulator, adb, self.image = sdk_files()
        self.port = free_port()
        self.name = "QitaiQA" + secrets.token_hex(6)
        self.adb = [str(adb), "-s", f"emulator-{self.port}"]
        self.work = work
        self.steps = []
        self.library_bounds = None
        self.virtual_mic = False

    def command(self, *args, timeout=20, input_text=None):
        # The pairing URL goes via stdin, never in a process argument or error log.
        result = subprocess.run(self.adb + list(args), input=input_text, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"测试模拟器的 ADB {args[0]} 调用失败。")
        return result.stdout.strip()

    def owned(self):
        try:
            return self.name in self.command("emu", "avd", "name", timeout=5).splitlines()
        except (RuntimeError, subprocess.TimeoutExpired):
            return False

    def boot(self):
        deadline = monotonic() + 210
        while monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("临时模拟器启动失败，请检查硬件虚拟化、SDK 系统镜像和临时目录空间。")
            if self.owned():
                try:
                    if self.command("shell", "getprop sys.boot_completed", timeout=5) == "1":
                        self.command("shell", "input keyevent 82; settings put system show_touches 1")
                        return
                except (RuntimeError, subprocess.TimeoutExpired):
                    pass
            sleep(1)
        raise RuntimeError("等待测试模拟器启动超时，请检查 ADB、系统镜像及硬件加速。")

    @contextmanager
    def session(self):
        with socket.socket() as reservation:
            self.port = free_port(reservation)
            self.adb[-1] = f"emulator-{self.port}"
            with self._launched():
                yield self

    def _owned_children(self):
        # On Windows the GUI-less launcher and QEMU are separate processes.
        # Only an exact, randomly named disposable AVD under our launcher qualifies.
        try:
            parent = psutil.Process(self.proc.pid)
            children = []
            for child in parent.children(recursive=True):
                args = child.cmdline()
                if (child.name().lower().startswith("qemu-system-") and "-avd" in args
                        and args[args.index("-avd")+1] == self.name and "-port" in args
                        and args[args.index("-port")+1] == str(self.port)
                        and "-no-window" in args and "-read-only" in args):
                    children.append(child)
            return children
        except (psutil.Error, IndexError):
            return []

    @contextmanager
    def _launched(self):
        target, tag, abi = self.image.parts[-3:]
        print(f"启动独立只读模拟器 {target} / {tag} / {abi}", flush=True)
        home = self.work / "avd"
        prepare_avd(home, self.name, self.image, self.sdk)
        if self.virtual_mic:
            # Present the guest's microphone capability, keeping host I/O
            # disconnected with -no-audio below.
            config = home / (self.name + ".avd") / "config.ini"
            config.write_text(config.read_text("utf-8").replace("hw.audioInput=no", "hw.audioInput=yes"), "utf-8")
        cmd = [self.emulator, "-avd", self.name, "-port", str(self.port), "-read-only",
               "-no-window", "-no-audio", "-no-snapshot", "-no-boot-anim", "-no-metrics",
               "-gpu", "swiftshader_indirect", "-dns-server", "127.0.0.1"]
        env = dict(os.environ, ANDROID_AVD_HOME=str(home), ANDROID_HOME=str(self.sdk),
                   ANDROID_SDK_ROOT=str(self.sdk))
        self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            self.boot()
            yield self
        finally:
            if self.proc.poll() is None:
                children = self._owned_children()
                if self.owned():
                    try:
                        self.command("emu", "kill", timeout=6)
                    except (RuntimeError, subprocess.TimeoutExpired):
                        pass
                else:
                    self.proc.terminate()
                try:
                    self.proc.wait(20)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(5)
                _, lingering = psutil.wait_procs(children, timeout=4)
                for child in lingering:
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                if lingering:
                    psutil.wait_procs(lingering, timeout=12)

    def install(self, apk):
        if not self.owned() or "Success" not in self.command("install", str(apk), timeout=60):
            raise RuntimeError("未能将测试版 APK 安装到本次临时模拟器。")

    def mark(self, label):
        elapsed = round(monotonic() - self.start, 2) if self.steps else 0
        self.steps.append({"t": elapsed, "label": label})
        print(f"{elapsed:5.1f}s  {label}", flush=True)

    @contextmanager
    def recording(self, out, name="android"):
        import av
        path = "/sdcard/qitai.mp4"
        args = ["shell", f"screenrecord --size 864x1728 --bit-rate 6000000 --time-limit 180 {path}"]
        rec = subprocess.Popen(self.adb + args, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pid = ""
        self.start = monotonic()
        try:
            sleep(.7)
            pid = self.command("shell", "pidof screenrecord || true")
            if not pid.isdigit():
                raise RuntimeError("模拟器未能启动 screenrecord。")
            yield
        finally:
            # Preserve a partial recording too if a UI assertion failed.
            error = sys.exc_info()[1]
            try:
                if rec.poll() is None and pid.isdigit():
                    self.command("shell", f"kill -2 {pid} || true")
                rec.wait(12)
                self.command("pull", path, str(out / (name + ".mp4")), timeout=40)
                with av.open(str(out / (name + ".mp4"))) as movie:
                    track = movie.streams.video[0]
                    seconds = movie.duration / 1e6
                    if not track.frames or not self.steps or seconds <= self.steps[-1]["t"]:
                        raise RuntimeError("安卓录屏不完整或超出 180 秒，请检查模拟器运行速度。")
                (out / "steps.json").write_text(json.dumps(self.steps, ensure_ascii=False, indent=2), "utf-8")
            except Exception:
                if error is None:
                    raise
            finally:
                if rec.poll() is None:
                    rec.kill()
                    rec.wait(5)

    def locate(self, labels, tap, timeout):
        deadline = monotonic() + timeout
        visible = []
        empty_trees = 0
        while monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("测试模拟器意外退出。")
            dump = self.command("shell", "uiautomator dump /sdcard/ui.xml >/dev/null && cat /sdcard/ui.xml || true")
            if "<?xml" not in dump:
                sleep(.3)
                continue
            root = ElementTree.fromstring(dump[dump.index("<?xml"):])
            visible = []
            for node in root.iter("node"):
                if node.get("package") != self.package:
                    continue
                bounds = list(map(int, re.findall(r"\d+", node.get("bounds", ""))))
                if (labels[0] == "离线" and node.get("class") == "android.webkit.WebView"
                        and len(bounds) == 4 and bounds[2] - bounds[0] > 0 and bounds[3] > bounds[1]):
                    self.library_bounds = bounds
                for key in ("text", "content-desc"):
                    text = (node.get(key) or "").strip()
                    if text and len(bounds) == 4 and bounds[2] > bounds[0] and bounds[3] > bounds[1]:
                        visible.append((text, bounds))
            matches = [next((box for text, box in visible if re.fullmatch(label, text, re.S)), None)
                       for label in labels]
            if all(matches):
                if tap:
                    x, y, x1, y1 = matches[0]
                    self.command("shell", f"input tap {(x+x1)//2} {(y+y1)//2}")
                # Let callers distinguish alternative, explicitly matched UI states.
                return next(text for text, box in visible
                            if box == matches[0] and re.fullmatch(labels[0], text, re.S))
            # WebView can render but return just its outer shell to UIAutomator.
            # Ask for keyboard focus once. Never activate a control or guess a tap.
            if any(node.get("package") == self.package and node.get("class") == "android.webkit.WebView"
                   and len(node) == 0 for node in root.iter("node")):
                empty_trees += 1
                if empty_trees == 2 and self.owned():
                    self.command("shell", "input keyevent KEYCODE_TAB")
            sleep(.2)
        missing = [label for label in labels if not any(re.fullmatch(label, t, re.S) for t, _ in visible)]
        raise RuntimeError(f"未找到模拟器界面元素 {'、'.join(missing)}，共识别 {len(visible)} 个标签")

    async def check(self, *labels, timeout=15):
        return await asyncio.to_thread(self.locate, labels, False, timeout)

    async def tap(self, label, *also, timeout=15):
        await asyncio.to_thread(self.locate, (label, *also), True, timeout)

    async def shell(self, cmd):
        await asyncio.to_thread(self.command, "shell", cmd)

