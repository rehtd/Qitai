"""Use separate Chromium profiles for two clients, never the current user's server."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


async def exercise(browser, hub):
    page = await browser.new_page(viewport={"width": 1360, "height": 850})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(7500)
    base = f"http://localhost:{hub.port}/"

    async def click(action):
        await page.locator(f'button[data-do="{action}"]:visible').first.click()

    async def width():
        for size in (320, 390, 1360):
            await page.set_viewport_size({"width": size, "height": 840})
            assert await page.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1"), size

    await page.goto(base)
    await expect(page.locator(".first-project .primary")).to_have_attribute("data-do", "add")
    await expect(page.locator(".welcome-demo")).to_be_visible()
    for size in (320, 390, 1360):
        await page.set_viewport_size({"width": size, "height": 840})
        assert await page.locator(".first-project").evaluate("el=>el.scrollWidth<=el.clientWidth+1"), size
    assert not hub.state["items"]
    await click("guide-demo")
    await expect(page.locator(".project .info strong")).to_have_text("随手计数")
    assert not hub.state["items"][0]["shared"] and not hub.state["address"] and not hub.invite
    await page.locator(".project .open").click()
    await page.click("#add")
    await expect(page.locator("#value")).to_have_text("1")
    await page.go_back()
    await expect(page.locator("#first-next")).to_be_visible()
    await page.reload()
    await expect(page.locator("#first-next")).to_be_visible()
    await click("settings")
    await click("first-run")
    await expect(page.locator(".welcome-progress")).to_contain_text("1 / 3")
    await expect(page.locator("#guide-access [data-do=guide-edit]")).to_be_visible()
    await width()
    await page.locator("dialog summary", has_text="体验内置示例").click()
    await page.click("dialog [data-do=guide-demo]")
    await expect(page.locator("dialog")).not_to_be_visible()
    await expect(page.locator(".project")).to_have_count(1)
    await click("guide-hide")
    await page.reload()
    await expect(page.locator(".project")).to_have_count(1)
    await expect(page.locator("#first-next")).to_have_count(0)
    await click("more")
    await click("remove")
    await click("yes-remove")
    await expect(page.locator(".first-project")).to_be_visible()
    assert (ROOT / "examples/hello/public/index.html").is_file()
    await page.locator(".first-project .primary").click()
    await expect(page.locator("#smart-source")).to_be_visible()
    await page.fill("#smart-source [name=value]", "https://example.com/")
    await page.click("#smart-source [type=submit]")
    await expect(page.locator("#smart-review [name=shared]")).not_to_be_checked()
    assert hub.state["items"] == [] and not hub.state["address"]
    await page.click("#smart-review [type=submit]")
    await page.click("#first-next [data-do=guide-edit]")
    await expect(page.locator("#editor [name=shared]")).not_to_be_checked()
    await page.check("#editor [name=shared]")
    await page.click("#editor [type=submit]")
    await page.click("#first-next [data-do=guide-pair]")
    await expect(page.locator("#before-pair")).to_be_visible()
    assert hub.state["items"][0]["shared"] and not hub.state["address"] and not hub.invite
    await click("close")
    await click("guide-hide")
    await expect(page.locator("#first-next")).to_have_count(0)
    await click("more")
    await click("remove")
    await click("yes-remove")
    await expect(page.locator(".first-project")).to_be_visible()
    await click("first-run")
    await expect(page.locator("dialog")).to_contain_text("0 / 3")
    await expect(page.locator("dialog [data-do=connect]")).to_have_count(1)
    await expect(page.locator("dialog [data-do=universal-connect]")).to_have_count(0)
    await width()
    await click("close")
    await page.goto(base + "?open#settings")
    await expect(page.locator("#settings-common [data-do=connect]")).to_be_visible()
    await expect(page.locator("#settings-advanced [data-do=remote-guide]")).to_be_hidden()
    await expect(page.locator("#settings-developer [data-do=quality]")).to_be_hidden()
    await page.fill("#settings-search", "自动化测试")
    await expect(page.locator("#settings-developer [data-do=quality]")).to_be_visible()
    await expect(page.locator("#settings-common")).to_be_hidden()
    await page.fill("#settings-search", "无此设置项目")
    await expect(page.locator("#settings-none")).to_be_visible()
    await page.fill("#settings-search", "")
    await expect(page.locator("#settings-developer [data-do=quality]")).to_be_hidden()
    await page.click("#settings-advanced > summary")
    await width()
    await click("remote-guide")
    await expect(page.locator("dialog")).to_contain_text("Tailscale")
    await width()
    assert not hub.state["address"]
    await page.click("dialog button[data-do=connect]")
    await expect(page.locator("[data-pair-mode=app]")).to_have_attribute("aria-pressed", "true")
    await page.click("[data-pair-mode=web]")
    assert not hub.state["address"] and not hub.invite
    await click("share")
    await expect(page.locator("[data-do=web-qr]")).to_have_attribute("aria-pressed", "true")
    await expect(page.locator("#qr")).to_be_visible()
    await page.click(".stable summary")
    await expect(page.locator("#stable-qr")).to_be_visible()
    stable = await page.locator(".stable button[data-url]").get_attribute("data-url")
    assert stable.endswith("/android/Qitai-Universal.apk") and hub.invite["token"] not in stable
    phone = await browser.new_page(viewport={"width": 360, "height": 720}, is_mobile=True, has_touch=True)
    await phone.goto(f"http://127.0.0.2:{hub.port}/")
    await phone.locator("#pair-form input").fill("000")
    attempts = hub.invite["attempts"]
    await phone.locator("#pair-form button").click()
    await expect(phone.locator("#pair-msg")).to_contain_text("8 位数字")
    assert hub.invite["attempts"] == attempts
    code = hub.invite["code"]
    await phone.locator("#pair-form input").fill(code[:4] + "-" + code[4:])
    await phone.locator("#pair-form button").click()
    await expect(phone.locator(".first-project")).to_contain_text("已连接电脑")
    assert len(hub.state["devices"]) == 1 and hub.invite is None
    await phone.locator(".mobile-nav [data-do=settings]").click()
    await expect(phone.locator("#settings-developer")).to_have_count(0)
    await expect(phone.locator("dialog [data-do=releases]")).to_have_count(0)
    await phone.click("dialog [data-do=close]")
    await expect(phone.locator("[data-do=guide-demo]")).to_have_count(0)
    denied = await phone.evaluate("""async () => (await fetch('/api/welcome/demo', {
        method:'POST', headers:{'Content-Type':'application/json','X-Qitai':'1','X-Device':guestKey},
        body:'{}'})).status""")
    assert denied == 403 and not hub.state["items"]
    await page.evaluate("refresh()")
    await expect(page.locator("#shared-count")).to_contain_text("还没有项目")
    await click("add-device")
    await expect(page.locator("#qr")).to_be_visible()
    hub.invite["expires"] = 0
    res = await page.request.get(stable)
    assert res.status == 200 and await res.body() == b"generic"
    await width()
    await click("close")
    await click("settings")
    await click("versions")
    await expect(page.locator("dialog")).to_contain_text(server.VERSION)
    await expect(page.locator('[data-do="version-save"]')).to_be_disabled()
    await page.fill("#repository", "demo/qitai")
    await expect(page.locator('[data-do="version-save"]')).to_be_enabled()
    await click("version-save")
    await expect(page.locator("button[data-do=version-check]")).to_be_visible()
    await page.fill("#repository", "other/new-source")
    await expect(page.locator("[data-do=version-check]")).to_be_disabled()
    await expect(page.locator("#repository-dirty")).to_be_visible()
    assert hub.distribution.repo() == "demo/qitai"
    await page.fill("#repository", "demo/qitai")
    await expect(page.locator("[data-do=version-check]")).to_be_enabled()
    await expect(page.locator("#repository-dirty")).to_be_hidden()
    await expect(page.locator('[data-do="version-save"]')).to_be_disabled()
    with patch.object(hub.distribution, "latest", return_value=dict(version="1.10.0", assets=dict(
            windows=dict(url="https://github.com/demo/qitai/releases/download/v1.10.0/Qitai-Setup-x64.exe",
                         sha256="a"*64)))):
        await click("version-check")
        await expect(page.locator(".release-link")).to_contain_text("1.10.0")
        await page.fill("#repository", "another/source")
        await expect(page.locator(".release-link")).to_be_hidden()
        await click("version-save")
        await expect(page.locator("#repository-dirty")).to_be_hidden()
        assert hub.distribution.repo() == "another/source"
        await width()
    await click("close")
    await page.locator(".first-project [data-do=first-run]").click()
    await expect(page.locator(".welcome-progress")).to_contain_text("1 / 3")
    await page.click("dialog [data-do=guide-demo]")
    await expect(page.locator("#first-next")).to_be_visible()
    await phone.evaluate("refresh()")
    await expect(phone.locator(".first-project")).to_be_visible()
    await expect(phone.locator(".project")).to_have_count(0)
    await page.click("#first-next [data-do=guide-edit]")
    await page.check("#editor [name=shared]")
    await page.click("#editor [type=submit]")
    await expect(page.locator("#editor")).to_have_count(0)
    item = hub.state["items"][0]
    assert item["shared"] and item["config"]["scope"] == "single"
    await phone.evaluate("refresh()")
    await expect(phone.locator(".project .info strong")).to_have_text("随手计数")
    await phone.click(".project .open")
    await phone.click("#add")
    await expect(phone.locator("#value")).to_have_text("1")
    await phone.close()
    await expect(page.locator("#first-next")).to_have_count(0)
    await page.reload()
    await click("settings")
    await click("first-run")
    await expect(page.locator(".welcome-progress")).to_contain_text("3 / 3")
    await expect(page.locator("#guide-access summary")).to_contain_text("1 / 1")
    previous = hub.invite["token"] if hub.invite else None
    await page.click("#guide-access summary")
    await width()
    await page.click("#guide-access [data-do=guide-edit]")
    await expect(page.locator("#editor [name=shared]")).to_be_checked()
    await page.uncheck("#editor [name=shared]")
    await page.click("#editor [type=submit]")
    await expect(page.locator("#editor")).to_have_count(0)
    await click("settings")
    await click("first-run")
    await expect(page.locator("#guide-access summary")).to_contain_text("0 / 1")
    await expect(page.locator("#guide-access [data-do=guide-edit]")).to_be_visible()
    await page.click("#guide-access [data-do=guide-edit]")
    await page.check("#editor [name=shared]")
    await page.click("#editor [type=submit]")
    await expect(page.locator("#editor")).to_have_count(0)
    assert (hub.invite["token"] if hub.invite else None) == previous
    await click("more")
    await click("progress")
    await click("progress-toggle")
    await expect(page.locator("dialog")).to_contain_text("已开启")
    await width()
    pc = (await hub.open(server.LOOP, item, ""))["url"]
    first, other = await browser.new_page(), await browser.new_page()
    for tab in (first, other):
        tab.on("pageerror", lambda e: errors.append(str(e)))
        await tab.goto(pc)
        await tab.click("#sync")
        await expect(tab.locator("#status")).to_contain_text("第 0 版")
    await first.click("#add")
    await expect(first.locator("#status")).to_contain_text("第 1 版")
    await other.click("#add")
    await expect(other.locator("#resolve")).to_be_visible()
    assert await other.evaluate("QitaiProgress.pending().revision===0")
    await other.click("#remote")
    await expect(other.locator("#status")).to_contain_text("第 1 版")
    await other.context.set_offline(True)
    await other.click("#add")
    await expect(other.locator("#status")).to_contain_text("本机暂存")
    assert await other.evaluate("QitaiProgress.pending().values.count===2")
    await other.context.set_offline(False)
    await expect(other.locator("#status")).to_contain_text("第 2 版")
    await first.reload()
    await expect(first.locator("#value")).to_have_text("2")
    assert not errors, errors
    print("PASS desktop demo, permission, phone usage, removal, guide, settings shortcut, Tailscale, stable download, versions, sync conflict and offline retry")


async def main():
    with tempfile.TemporaryDirectory() as work, patch.object(server, "addresses", return_value=[
            dict(ip="127.0.0.2", label="回环", rank=0)]), patch("distribution.tail_status", return_value={
                "ip": "", "status": "missing", "candidate": []}):
        root = Path(work)
        hub = server.Hub(data=root / ".state", port=unused_port())
        hub.mobile.universal = root / "generic.apk"
        hub.mobile.universal.write_bytes(b"generic")
        await hub.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await exercise(browser, hub)
                finally:
                    await browser.close()
        finally:
            await hub.close()


if __name__ == "__main__":
    asyncio.run(main())
