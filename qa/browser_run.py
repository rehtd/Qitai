"""Record an isolated user journey with real hub, paired browser and visitor origins."""
import argparse
import asyncio
from contextlib import ExitStack
from fractions import Fraction
import json
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

import av
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from releases import WEB_FILES, web_asset

DEVICE = "127.0.0.2"
SIZE = {"width": 1280, "height": 800}


def test_port():
    # Reserve space for an imported project on both the owner and device listeners.
    for _ in range(64):
        first = 33000 + secrets.randbelow(8000)
        try:
            with ExitStack() as stack:
                for ip in (server.LOOP, DEVICE):
                    for port in (first, first + 1):
                        stack.enter_context(socket.socket()).bind((ip, port))
            return first
        except OSError:
            continue
    raise RuntimeError("找不到两组空闲的本机测试端口")


# A pointer is missing from Chromium's screencast. Draw one in the active dialog
# or document, without intercepting clicks. Mask even the disposable invitations.
POINTER = """
(() => {
  const dot = document.createElement('div');
  dot.setAttribute('aria-hidden','true');
  dot.style.cssText = 'position:fixed;pointer-events:none;left:0;top:0;width:20px;height:20px;'+
    'border-radius:50%;border:2px solid white;background:#f06a20ce;z-index:2147483647';
  const move = e => {
    const parent = document.querySelector('dialog[open]') || document.documentElement;
    if (dot.parentNode !== parent) parent.append(dot);
    dot.style.transform = 'translate('+(e.clientX-10)+'px,'+(e.clientY-10)+'px)';
  };
  document.addEventListener('pointermove', move, true);
  document.addEventListener('pointerdown', e => {
    move(e);
    dot.animate([{boxShadow:'0 0 0 1px #f07523'},{boxShadow:'0 0 0 18px #f0752300'}],
      {duration:420});
  }, true);
  new MutationObserver(() => {
    document.querySelectorAll('#digits strong, #pair-form input, #visitor-url, #x-url, #x-link [name=url], .x-modal [name=code]')
      .forEach(e => e.style.webkitTextSecurity = 'disc');
    const qr = document.querySelector('#qr,#x-qr');
    if (qr) qr.style.filter = 'blur(8px)';
  }).observe(document, {childList:true, subtree:true});
})();
"""


class Recording:
    def __init__(self, page):
        self.page = page
        self.start = time.monotonic()
        self.steps = []

    def step(self, label):
        t = round(time.monotonic() - self.start, 2) if self.steps else 0
        self.steps.append({"t": t, "label": label})
        print(f"{t:6.2f}s  {label}", flush=True)

    async def click(self, selector):
        # Pauses pace the film. Assertions and actions use Playwright's own waits.
        button = self.page.locator(selector).first
        await button.hover()
        await asyncio.sleep(.2)
        await button.click()
        await asyncio.sleep(.55)

    async def action(self, key):
        await self.click(f'[data-do="{key}"]:visible')

    async def fill(self, selector, text):
        await self.page.locator(selector).fill(text)
        await asyncio.sleep(.6)


async def library(rec, app):
    page = rec.page
    rec.step("项目库 · 检查空文件能否被拦截")
    await expect(page.locator(".welcome")).to_be_visible()
    await rec.action("add")
    await rec.click("#smart-manual summary")
    await rec.action("import")
    upload = page.locator("#import input[type=file]")
    await upload.set_input_files({"name": "空白.html", "mimeType": "text/html", "buffer": b""})
    await rec.click("#import [type=submit]")
    await expect(page.locator("dialog #error")).to_contain_text("非空文件")
    assert not app.state["items"], "空文件不应进入项目库"

    rec.step("项目库 · 导入随手计数网页")
    await upload.set_input_files({"name": "随手计数.html", "mimeType": "text/html",
                                  "buffer": (ROOT / "examples/hello/public/index.html").read_bytes()})
    await asyncio.sleep(.65)
    await rec.click("#import [type=submit]")
    await expect(page.locator(".info strong")).to_have_text("随手计数")
    assert app.state["items"][0]["imported"]
    rec.step("项目库 · 收藏并按名称搜索")
    await rec.action("more")
    await rec.action("pinItem")
    await expect(page.locator(".feature")).to_have_count(1)
    await rec.action("pin")
    await rec.fill("#search", "相册")
    await expect(page.locator(".project")).to_have_count(0)
    await rec.fill("#search", "计数")
    await expect(page.locator(".project")).to_have_count(1)
    await rec.fill("#search", "")
    await rec.action("home")


async def pair(rec, app, owner, device):
    page = rec.page
    rec.step("电脑 · 生成一次性配对码")
    await rec.action("connect")
    await expect(page.locator("#ip")).to_have_value(DEVICE)
    await rec.action("share")
    await expect(page.locator("#qr")).to_be_visible()
    code = (await page.locator("#digits strong").text_content()).replace(" ", "")
    assert len(code) == 8 and code.isdecimal(), "配对码格式异常"
    rec.step("设备浏览器 · 输入配对码并连接")
    await page.goto(device)
    await rec.fill("#pair-form input", code)
    await rec.click("#pair-form button")
    await expect(page.locator(".info strong")).to_have_text("随手计数")
    assert app.invite is None and len(app.state["devices"]) == 1
    rec.step("设备浏览器 · 打开共享项目并计数")
    await rec.click(".project .open")
    await rec.click("#add")
    await rec.click("#add")
    await expect(page.locator("#value")).to_have_text("2")

    rec.step("电脑 · 移除已配对设备")
    await page.goto(owner)
    await rec.action("connect")
    await rec.action("revoke")
    await rec.action("yes-revoke")
    await expect(page.locator('[data-do="revoke"]')).to_have_count(0)
    assert not app.state["devices"], "已移除的设备仍有授权"
    rec.step("设备浏览器 · 检查是否要求重新配对")
    await page.goto(device)
    await expect(page.locator("#pair-form")).to_be_visible()
    await asyncio.sleep(1)
    await page.goto(owner)
    await rec.action("connect")
    await rec.action("disable")
    await rec.action("yes-disable")
    await rec.click("dialog header [data-do=close]")
    assert not app.state["address"]


async def visitor(rec, app, owner):
    page = rec.page
    rec.step("电脑 · 预览可分享文件并设置 15 分钟期限")
    await rec.action("more")
    await rec.action("visitor-share")
    await rec.click(".visitor-files summary")
    await expect(page.locator(".visitor-files li")).to_have_count(1)
    await expect(page.locator("#visitor-create [name=access]")).to_have_value(server.LOOP)
    await rec.click('[data-preset="1"]')
    await expect(page.locator("#visitor-create [name=lifetime]")).to_have_value("900")
    await expect(page.locator("#visitor-create [name=limit]")).to_have_value("1")
    password = secrets.token_hex(4)
    await rec.fill("#visitor-create [name=password]", password)
    await rec.click("#visitor-create [type=submit]")
    link = await page.locator("#visitor-url").input_value()
    await expect(page.locator("#title")).to_have_text("仅本机预览")
    await expect(page.locator("[data-do=visitor-copy]")).to_have_text("复制预览链接")
    url = urlsplit(link)
    assert url.hostname == server.LOOP and url.fragment and url.port in app.lib.visitor_ports
    rec.step("访客 · 检查错误密码会被拒绝")
    await page.goto(link)
    await rec.fill("#gate [name=password]", "wrong")
    await rec.click("#gate button[type=submit]:visible")
    await expect(page.locator("#error")).to_contain_text("密码不正确")
    rec.step("访客 · 使用正确密码打开项目")
    await rec.fill("#gate [name=password]", password)
    await rec.click("#gate button[type=submit]:visible")
    await rec.click("#add")
    await expect(page.locator("#value")).to_have_text("1")

    rec.step("电脑 · 核对访客记录并撤销分享")
    await page.goto(owner)
    await rec.action("settings")
    await rec.action("visitor-list")
    await rec.action("visitor-detail")
    await expect(page.locator(".visitor-meta")).to_contain_text("1 / 1 位访客")
    await rec.action("visitor-revoke")
    await rec.click("#visitor-change [type=submit]")
    await expect(page.locator(".visitor-meta-wrap")).to_contain_text("已撤销")
    await expect(page.locator("#visitor-url")).to_have_count(0)
    assert not app.visitors.live, "分享撤销后仍有活跃访客服务"
    await rec.click("dialog header [data-do=close]")


async def desktop_tools(rec, app):
    rec.step("智能接入 · 识别网址并检查访问范围")
    await rec.action("add")
    await rec.fill("#smart-source [name=value]", "https://example.invalid/tools")
    await rec.click("#smart-source [type=submit]")
    await expect(rec.page.locator("#smart-review [name=shared]")).not_to_be_checked()
    await rec.fill("#smart-review [name=name]", "示例工具")
    await rec.click("#smart-review [type=submit]")
    assert len(app.state["items"]) == 2 and not app.state["items"][-1]["shared"]
    rec.step("接入展示端口 · 检查独立服务，不选择目录或启动脚本")
    async with TestServer(web.Application(), host=server.LOOP) as demo:
        await rec.action("add")
        await rec.fill("#smart-source [name=value]", str(demo.port))
        await rec.click("#smart-source [type=submit]")
        await expect(rec.page.locator("#smart-review [name=shared]")).not_to_be_checked()
        await rec.click("#check-port")
        await expect(rec.page.locator("#port-state")).to_contain_text("端口有响应")
        await rec.fill("#smart-review [name=name]", "在线展示")
        await rec.click("#smart-review [type=submit]")
        entry = next(it for it in app.state["items"] if it["name"] == "在线展示")
        assert entry["config"] == {"target": demo.port, "url": f"http://127.0.0.1:{demo.port}"}
        assert not entry["shared"] and not app.processes.owned(entry["id"])
        rec.step("移除项目入口 · 原服务仍由作者管理")
        await rec.click('[aria-label="在线展示 的操作"]')
        await rec.action("remove")
        await rec.action("yes-remove")
        await expect(rec.page.locator('[aria-label="在线展示 的操作"]')).to_have_count(0)
        assert len(app.state["items"]) == 2
    rec.step("系统健康 · 查看本机连接和备份")
    await rec.action("health")
    await expect(rec.page.locator("#health-checks")).to_be_visible()
    await asyncio.sleep(1)
    await rec.action("history")
    rec.step("配置历史 · 新建备份并预览恢复范围")
    await rec.click("#snapshot")
    await rec.click("[data-snapshot]")
    await expect(rec.page.locator("#restore")).to_be_visible()
    await rec.click("dialog header [data-do=close]")
    rec.step("测试中心 · 核对回归进度和最近记录")
    await rec.action("quality")
    await expect(rec.page.locator("#qa-state")).not_to_be_empty()
    await asyncio.sleep(1)
    await rec.click("dialog header [data-do=close]")


async def updates(rec, app):
    rec.step("电脑 · 发布测试用安卓界面包")
    releases = app.mobile.releases
    # Only change a copy in the test hub. Distinct bytes make a no-op rollback fail.
    staging = releases.root.parent / "staging"
    for member in WEB_FILES:
        copy = staging / member
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(web_asset(releases.web, member))
    releases.web = staging
    initial = releases.latest_version()
    baseline = releases.bundle(initial)
    with (staging / "style.css").open("ab") as css:
        css.write(b"\n/* Qitai QA */\n")
    await rec.action("settings")
    await rec.click("#settings-developer > summary")
    await rec.action("releases")
    await expect(rec.page.locator(".release-state")).to_contain_text("检测到新版界面")
    await rec.fill("#publish [name=notes]", "界面发布回归测试")
    await rec.click("#publish [type=submit]")
    await expect(rec.page.locator("#dialog .summary")).to_contain_text(f"已发布 v{initial + 1}")
    assert releases.latest_version() == initial + 1 and releases.bundle(initial + 1) != baseline
    rec.step("电脑 · 回退并核对原始版本内容")
    await rec.action("rollback")
    await rec.action("yes-rollback")
    await expect(rec.page.locator("#dialog .summary")).to_contain_text(f"已发布 v{initial + 2}")
    assert releases.latest_version() == initial + 2 and releases.bundle(initial + 2) == baseline
    await asyncio.sleep(1)


def encode(webm, target):
    with av.open(str(webm)) as source, av.open(str(target), "w", options={"movflags": "+faststart"}) as dest:
        output = dest.add_stream("libx264", rate=25)
        output.width, output.height, output.pix_fmt = SIZE["width"], SIZE["height"], "yuv420p"
        output.options = {"preset": "veryfast", "crf": "19"}
        frames = 0
        for frame in source.decode(video=0):
            frame.pts, frame.time_base = frames, Fraction(1, 25)
            dest.mux(output.encode(frame))
            frames += 1
        dest.mux(output.encode())
    with av.open(str(target)) as check:
        if not frames or sum(1 for _ in check.decode(video=0)) != frames:
            raise ValueError("浏览器视频帧数异常")
    return frames / 25


async def record(app, raw, out):
    owner = f"http://localhost:{app.port}/"
    device = f"http://{DEVICE}:{app.port}/"
    errors = []

    async def local_only(route):
        url = urlsplit(route.request.url)
        ports = {app.port, *app.lib.visitor_ports, *(item["port"] for item in app.state["items"])}
        if url.scheme == "http" and url.hostname in {"localhost", server.LOOP, DEVICE} and url.port in ports:
            await route.continue_()
        else:
            errors.append("意外的非测试地址请求")
            await route.abort()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(viewport=SIZE, locale="zh-CN", record_video_dir=raw,
                                            record_video_size=SIZE, service_workers="block")
        await context.route("**/*", local_only)
        await context.add_init_script(POINTER)
        page = await context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        rec = Recording(page)
        duration = 0
        path = Path(await page.video.path())
        try:
            await page.goto(owner)
            await library(rec, app)
            await pair(rec, app, owner, device)
            await visitor(rec, app, owner)
            await desktop_tools(rec, app)
            await updates(rec, app)
            assert not errors, errors
        finally:
            await context.close()
            await browser.close()
            (out / "steps.json").write_text(json.dumps(rec.steps, ensure_ascii=False, indent=2), "utf-8")
            if path.is_file():
                duration = encode(path, out / "browser.mp4")
    if duration <= rec.steps[-1]["t"]:
        raise RuntimeError("浏览器录屏不完整")
    print(f"PASS 浏览器实录共 {len(rec.steps)} 步，{duration:.1f} 秒。导入、收藏、配对、访客及发布回退验证通过。")


async def main(out):
    out.mkdir(parents=True, exist_ok=True)
    if any((out / name).exists() for name in ("browser.mp4", "steps.json")):
        raise FileExistsError("输出目录已有浏览器测试结果，请使用新目录")
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[
        {"ip": DEVICE, "label": "测试回环", "rank": 0}
    ]):
        root = Path(tmp).resolve()
        app = server.Hub(data=root / ".state", port=test_port())
        app.state["nextPort"] = app.port + 1
        await app.start()
        try:
            await record(app, root / "capture", out)
        finally:
            await app.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="栖台浏览器回归录屏")
    cli.add_argument("--out", type=Path, required=True, help="录屏及步骤输出目录")
    asyncio.run(main(cli.parse_args().out))

