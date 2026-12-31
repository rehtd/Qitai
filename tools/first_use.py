"""Release acceptance, independent of source builds and saved devices (Windows).

    python -B tools/first_use.py --site site --assets dist/Qitai-v2.7.0
    python -B tools/first_use.py --site https://rehtd.github.io/Qitai/ --expected dist/Qitai-v2.7.0/SHA256SUMS.txt

Prerequisites for the runtime stages: qa/requirements.txt, Playwright Chromium,
opencv-python-headless and numpy. The full run also needs the Android QA SDK/AVD.
--artifacts-only checks the four links, trusted checksums and package contents.
--no-avd additionally runs the packaged desktop and decodes its actual QR code.
Default also installs the official APK on a fresh headless emulator and records it.
Setup is inspected as a payload, never installed into the current Windows profile.
"""
import argparse
import asyncio
from contextlib import contextmanager
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.check_version import VERSION, UNIVERSAL_PACKAGE
SETUP, PORTABLE, APK = "Qitai-Setup-x64.exe", "Qitai-Windows-x64.zip", "Qitai-Universal.apk"
SUMS = "SHA256SUMS.txt"
ASSETS = (SETUP, PORTABLE, APK)
LOOP, ALIAS = "127.0.0.1", "10.0.2.2"
MIB = 1024 * 1024


class Failure(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Failure(message)


class Links(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.links = []
        self.feed(page.decode("utf-8-sig"))
        self.close()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.links.append(href)


def download_links(page, repo, version):
    prefix = f"https://github.com/{repo}/releases/download/v{version}/"
    urls = Links(page).links
    result = {}
    for name in (*ASSETS, SUMS):
        matching = [href for href in urls if urlsplit(href).path.endswith("/" + name)]
        require(matching and set(matching) == {prefix + name}, f"官网的 {name} 下载链接错误或存在版本冲突。")
        result[name] = matching[0]
    return result


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        before, after = urlsplit(req.full_url), urlsplit(newurl)
        same = (before.scheme, before.netloc) == (after.scheme, after.netloc)
        release = before.netloc == "github.com" and after.netloc in (
            "release-assets.githubusercontent.com", "objects.githubusercontent.com")
        require(same or release and after.scheme == "https", "下载地址跳转到未批准的主机。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, target, limit):
    # Never use the browser session, GitHub CLI authentication or proxy credentials.
    opener = build_opener(ProxyHandler({}), Redirects())
    request = Request(url, headers={"User-Agent": "Qitai-Release-QA", "Cache-Control": "no-cache"})
    deadline = time.monotonic() + 240
    with opener.open(request, timeout=25) as response, target.open("xb") as output:
        require(response.status == 200, "下载未返回完整响应。")
        while chunk := response.read(256 * 1024):
            require(output.tell() + len(chunk) <= limit and time.monotonic() < deadline, "下载超时或文件超限。")
            output.write(chunk)


def checksums(data):
    result = {}
    for row in data.decode("utf-8-sig").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64}) [ *]([A-Za-z0-9_.-]+)", row)
        require(match and match[2] not in result, "校验表格式不正确或有重复记录。")
        result[match[2]] = match[1].lower()
    require(set(ASSETS) <= result.keys(), "校验表缺少公开版安装包、免安装包或 APK。")
    return {name: result[name] for name in ASSETS}


def digest(path):
    with path.open("rb") as source:
        hasher = sha256()
        while chunk := source.read(MIB):
            hasher.update(chunk)
        return hasher.hexdigest()


def stage(args, work):
    public = work / "public"
    public.mkdir()
    if args.site.startswith(("https://", "http://")):
        origin = urlsplit(args.site)
        require(not (origin.username or origin.password or origin.query or origin.fragment) and origin.hostname
                and (origin.scheme == "https" or origin.hostname in (LOOP, "localhost", "::1")),
                "请使用公开 HTTPS 官网地址或本地预览地址，不要包含凭据。")
        page = work / "index.html"
        fetch(args.site, page, 2 * MIB)
    else:
        page = Path(args.site)
        page = page / "index.html" if page.is_dir() else page
    links = download_links(page.read_bytes(), args.repo, args.version)
    expected = args.expected or (args.assets / SUMS if args.assets else None)
    require(expected, "远程验收要用 --expected 指定独立可信的本地 SHA256SUMS.txt。")
    trusted = checksums(expected.read_bytes())
    for name in (SUMS, *ASSETS):
        path = public / name
        limit = MIB if name == SUMS else 384 * MIB
        if args.assets:
            source = args.assets / name
            require(source.is_file() and not source.is_symlink() and source.stat().st_size <= limit,
                    f"本地产物不可用或过大：{name}")
            shutil.copyfile(source, path)
        else:
            fetch(links[name], path, limit)
        if name == SUMS:
            require(checksums(path.read_bytes()) == trusted, "发布校验表和可信校验表不一致。")
        else:
            require(digest(path) == trusted[name], f"SHA-256 核验失败：{name}")
    return public, trusted


def entries(archive):
    files = archive.infolist()
    require(len(files) < 10000 and sum(i.file_size for i in files) < 768 * MIB, "压缩包展开后过大。")
    seen = set()
    for info in files:
        name = info.filename
        require(not info.is_dir() and info.file_size < 128 * MIB and name.casefold() not in seen
                and not stat.S_ISLNK(info.external_attr >> 16) and not re.search(r'[\\:*?"<>|\x00-\x1f]', name)
                and all(part and not part.endswith((" ", ".")) and not re.fullmatch(
                    r"(?i)(?:con|nul|prn|aux|com\d|lpt\d)(?:\..*)?", part) for part in name.split("/")), "包内存在异常文件名、重复文件或符号链接。")
        seen.add(name.casefold())
    return set(archive.namelist())


def verify(public, version):
    # The .NET executable carries one ZIP resource. Verify each inventory entry,
    # and compare all shared files against the standalone portable archive.
    with (public / SETUP).open("rb") as f:
        require(f.read(2) == b"MZ", "Windows 安装程序头无效。")
    with ZipFile(public / SETUP) as setup, ZipFile(public / PORTABLE) as portable:
        tree, payload = entries(portable), entries(setup)
        require({"Qitai/Qitai.exe", "Qitai/runtime/python.exe", "Qitai/app/server.py",
                 "Qitai/app/dist/" + APK} <= tree and all(n.startswith("Qitai/") for n in tree),
                "免安装版目录缺少启动程序、运行时、服务或公开 APK。")
        names = {n[6:] for n in tree}
        require(payload == names | {".qitai-installed", "Uninstall.exe"}, "安装包和免安装版文件清单不一致。")
        rows = setup.read(".qitai-installed").decode("utf-8").splitlines()
        require(rows and rows[0] == "Qitai-Install/1 " + version, "安装程序版本不匹配。")
        expected = {}
        for row in rows[1:]:
            value, _, name = row.partition(" ")
            require(name not in expected, "安装清单重复。")
            expected[name] = value
        require(expected.keys() == payload - {".qitai-installed"}, "安装清单缺项。")
        for name, value in expected.items():
            body = setup.read(name)
            require(sha256(body).hexdigest() == value, "安装程序内嵌文件损坏。")
            if name in names:
                require(portable.read("Qitai/" + name) == body, "安装版和免安装版内容不一致。")
        require(portable.read("Qitai/app/dist/" + APK) == (public / APK).read_bytes(),
                "电脑端捆绑 APK 与公开下载 APK 不一致。")
    with ZipFile(public / APK) as apk:
        require(apk.read("assets/universal-version.txt").decode("ascii") == version
                and UNIVERSAL_PACKAGE.encode("utf-16le") in apk.read("AndroidManifest.xml")
                and "assets/builtin.zip" in apk.namelist() and apk.testzip() is None,
                "安卓包不是期望的通用版或已损坏。")


# Executed only by the verified embedded runtime. Keep the normal API, desktop
# UI, invitation issuance and signature checks. The emulator's virtual host is
# mapped to loopback; desktop and mobile have separate random loopback ports.
WORKER = r"""
import asyncio, json, sys, time
from pathlib import Path
root = Path.cwd().resolve()
bundle = root / "Qitai"
version, pc, phone, sample = sys.argv[1:]
pc, phone, sample = map(int, (pc, phone, sample))
alias, loop = "10.0.2.2", "127.0.0.1"
if not sys.flags.isolated or not all(Path(p).resolve().is_relative_to(bundle) for p in sys.path):
    raise RuntimeError("Unisolated runtime")
import desktop, server
if (not desktop.BUNDLED or server.VERSION != version or Path(server.__file__).parent != bundle / "app"
        or desktop.DATA.resolve() != root / "local" / "Qitai" / ".state" or desktop.DATA.exists()):
    raise RuntimeError("Unexpected build or profile")

original_bind, original_check = server.bind, server.check_host
async def bind(app, ip, port, **kw):
    if (ip, port) not in ((loop, phone), (alias, phone), (alias, sample)):
        raise RuntimeError("Unexpected listen address")
    return await original_bind(app, loop, pc if ip == loop else port, **kw)
def check(request, ip, port):
    original_check(request, ip, pc if ip == loop and port == phone else port)
async def no_discovery(ip, port):
    if (ip, port) != (alias, phone): raise RuntimeError("Unexpected discovery")
server.bind, server.check_host = bind, check
server.addresses = lambda: [dict(ip=alias, label="QA", rank=0)]
desktop.autostart_enabled = lambda: False
async def run():
    hub = server.Hub(data=desktop.DATA, port=phone)
    try:
        if hub.state["items"] or hub.state["devices"] or hub.state["address"]:
            raise RuntimeError("Expected an empty profile")
        hub.state["nextPort"] = sample
        hub.discovery.bind = no_discovery
        hub.managers[loop] = await hub.manager(loop)
        Path("identity.tmp").write_text(hub.mobile.releases.identity_fingerprint(), "ascii")
        Path("identity.tmp").rename("identity")
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and not Path("stop").exists():
            await asyncio.sleep(.25)
        Path("paired").write_text(str(len(hub.state["devices"])), "ascii")
    finally:
        await hub.close()
asyncio.run(run())
"""


@contextmanager
def desktop(work, public, version):
    with ZipFile(public / PORTABLE) as archive:
        archive.extractall(work)  # paths, inventory and independently pinned hashes checked above
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC") if k in os.environ}
    env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
    for name, key in (("profile", "USERPROFILE"), ("local", "LOCALAPPDATA"), ("roaming", "APPDATA"),
                      ("scratch", "TEMP")):
        (work / name).mkdir()
        env[key] = str(work / name)
    env["TMP"] = env["TEMP"]
    with socket.socket() as a, socket.socket() as b, socket.socket() as c:
        for sock in (a, b, c):
            sock.bind((LOOP, 0))
        pc, phone, demo = [sock.getsockname()[1] for sock in (a, b, c)]
    runtime = work / "Qitai/runtime/python.exe"
    proc = subprocess.Popen([runtime, "-B", "-I", "-X", "utf8", "-c", WORKER, version, str(pc), str(phone),
                             str(demo)], cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 30
        while not (work / "identity").is_file():
            require(proc.poll() is None and time.monotonic() < deadline, "隔离的免安装版服务启动失败。")
            time.sleep(.15)
        yield pc, phone, (work / "identity").read_text("ascii")
    finally:
        (work / "stop").touch()
        try:
            proc.wait(timeout=18)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=8)
            raise Failure("临时桌面实例未能按时退出。") from None
    require(proc.returncode == 0, "临时桌面实例退出异常。")


def decode_qr(data):
    import cv2
    import numpy as np
    qr = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), 0)
    for scale in (1, .5, .75, 1/3, 2, 3):
        image = cv2.resize(qr, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        found = cv2.QRCodeDetector().detectAndDecode(image)[0]
        if found:
            return found
    raise Failure("未能解码配对二维码。")


def first_desktop(pc, phone, fingerprint):
    from playwright.sync_api import sync_playwright
    import base64
    origin = f"http://{LOOP}:{pc}/"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1360, "height": 850}, service_workers="block")
            page.set_default_timeout(13000)
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin)
                       else route.abort())
            page.goto(origin)
            page.click(".welcome-demo")
            page.click("#first-next [data-do=guide-edit]")
            field = page.locator("#editor [name=shared]")
            require(not field.is_checked(), "示例未默认保持私有。")
            field.check()
            page.click("#editor [type=submit]")
            page.click("#first-next [data-do=guide-pair]")
            page.click("[data-pair-mode=app]")
            page.click("#before-pair [data-do=share]")
            page.locator("#qr").wait_for(state="visible")
            require(page.locator("#key-code").inner_text().strip() == fingerprint, "电脑界面显示的指纹不一致。")
            encoded = page.locator("#qr").evaluate("c=>c.toDataURL('image/png').split(',')[1]")
            url = decode_qr(base64.b64decode(encoded))
        finally:
            browser.close()
    host = f"{ALIAS}:{phone}"
    match = re.fullmatch(re.escape("http://" + host) + r"/android/([A-Za-z0-9_-]{20,80})/universal", url)
    require(match, "二维码未指向本次配对页面。")
    return urlsplit(url).path, f"qitai-universal://pair?host={ALIAS}&port={phone}&code={match[1]}"


def from_phone(port, path):
    conn = HTTPConnection(LOOP, port, timeout=10)
    try:
        conn.request("GET", path, headers={"Host": f"{ALIAS}:{port}"})
        response = conn.getresponse()
        require(response.status == 200, "手机访问临时配对页或 APK 失败。")
        return response.read(128 * MIB)
    finally:
        conn.close()


def pairing_link(pc, phone, fingerprint, expected):
    path, link = first_desktop(pc, phone, fingerprint)
    links = Links(from_phone(phone, path)).links
    apk = "/android/" + APK
    require(link in links and apk in links, "配对页没有提供正确的打开链接或 APK。")
    require(sha256(from_phone(phone, apk)).hexdigest() == expected, "配对页提供的 APK 摘要不匹配。")
    return link


async def phone_flow(device, out, port, link, fingerprint):
    from android_run import Scenario
    await Scenario.wait_network(SimpleNamespace(hub=SimpleNamespace(port=port)), device)
    require(device.owned(), "临时模拟器的身份已变化。")
    # Never put a deep link on the command line, in an assertion or in the report.
    await asyncio.to_thread(device.command, "shell", input_text=(
        f'am start -a android.intent.action.VIEW -d "{link}" -p {UNIVERSAL_PACKAGE}\n'))
    await device.tap("确认配对", timeout=30)
    await device.tap("一致，确认配对", ".*" + re.escape(fingerprint) + ".*", timeout=30)
    await device.check("打开 随手计数", timeout=45)
    # Start after pairing: recordings cannot contain even the temporary pairing code.
    with device.recording(out, "first-project"):
        device.mark("空白安卓已核对指纹并配对，打开随手计数")
        await device.tap("打开 随手计数", timeout=25)
        await device.tap("加一|[+]1", timeout=25)
        await device.tap("加一|[+]1", timeout=20)
        await device.check("加一|[+]1", r"2|当前计数\s*2", timeout=15)
        device.mark("计数两次，返回后重新打开")
        await device.shell("input keyevent 4")
        await device.tap("打开 随手计数", timeout=25)
        await device.check("加一|[+]1", r"2|当前计数\s*2", timeout=20)
        # screenrecord emits frames on change. Finish with a real navigation
        # after the assertion so a static counter cannot truncate the last step.
        device.mark("重新打开时计数仍为 2，返回项目列表")
        await asyncio.sleep(1)
        await device.shell("input keyevent 4")
        await device.check("打开 随手计数", timeout=25)
        await asyncio.sleep(1)


def run(args, report, out):
    def passed(label):
        report["checks"].append(label)
        print("PASS", label, flush=True)

    with tempfile.TemporaryDirectory(prefix="qitai-first-") as tmp:
        work = Path(tmp).resolve()
        report["stage"] = "官网链接与 SHA-256"
        public, trusted = stage(args, work)
        report["sha256"] = trusted
        passed("官网四个下载链接及三个发行包 SHA-256")
        report["stage"] = "安装清单和 APK 一致性"
        verify(public, args.version)
        passed("安装包内嵌清单、免安装版文件及通用 APK 字节一致")
        if args.artifacts_only:
            return
        require(os.name == "nt", "免安装版验收需要 Windows。")
        report["stage"] = "免安装版首次使用和配对二维码"
        with desktop(work, public, args.version) as (pc, phone, fingerprint):
            link = pairing_link(pc, phone, fingerprint, trusted[APK])
            passed("空白桌面添加私有示例、授权手机、解码二维码、核对指纹与配对页 APK")
            if not args.no_avd:
                report["stage"] = "全新模拟器安装、配对、示例和录屏"
                sys.path.insert(0, str(ROOT / "qa"))
                from android_device import Emulator
                device = Emulator(work, UNIVERSAL_PACKAGE)
                with device.session():
                    require(device.owned(), "只允许在本次临时模拟器安装。")
                    device.install(public / APK)
                    asyncio.run(phone_flow(device, out, phone, link, fingerprint))
        expected = "0" if args.no_avd else "1"
        require((work / "paired").read_text("ascii") == expected, "本次配对数量与预期不一致。")
        if not args.no_avd:
            report["recording"] = "first-project.mp4"
            passed("空白 AVD 安装、指纹配对、示例计数及重新打开后保存")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--site", required=True, help="官网 URL、本地目录或 index.html")
    parser.add_argument("--assets", type=Path, help="预发布产物目录。省略时使用官网真实下载链接")
    parser.add_argument("--expected", type=Path, help="可信的本地 SHA256SUMS.txt。远程下载时必须提供")
    parser.add_argument("--version", default=VERSION, help="目标版本号（默认与当前源码相同）")
    parser.add_argument("--repo", default="rehtd/Qitai", help="GitHub owner/repository")
    parser.add_argument("--out", type=Path, help="新建或空的结果目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-avd", action="store_true", help="运行桌面验收，跳过安卓安装和录屏")
    mode.add_argument("--artifacts-only", action="store_true", help="只核验下载和包内容，不执行任何发行包")
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version) or not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        parser.error("版本号或仓库名格式无效。")
    if not args.expected and not args.assets:
        parser.error("远程下载时须用 --expected 指定可信发布校验表。")
    out = args.out or ROOT / "test-output" / time.strftime("first-use-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("请选择新的输出目录，避免覆盖已有验收结果。")
    report = dict(version=args.version, source="local-release" if args.assets else "website-download",
                  mode="artifacts-only" if args.artifacts_only else "desktop" if args.no_avd else "desktop+avd",
                  installer="inspected-not-installed", checks=[], passed=False, stage="准备")
    try:
        run(args, report, out)
        report.update(passed=True, stage="完成")
    except Exception as exc:
        # Unfiltered HTTP/Playwright/subprocess errors may contain signed URLs or tokens.
        report["error"] = str(exc) if isinstance(exc, Failure) else type(exc).__name__
        if isinstance(exc, ModuleNotFoundError):
            report["error"] += ": " + str(exc.name)
        print("FAIL", report["stage"], report["error"], file=sys.stderr)
    finally:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print("RESULT=" + str(out.resolve()))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
