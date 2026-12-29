"""Exercise the desktop troubleshooting flow without a real LAN listener or clipboard."""
import asyncio
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

ADDRESS = "192.168.77.241"


async def exercise(page, hub):
    errors, calls = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: calls.append(urlsplit(r.url)))
    page.set_default_timeout(8500)
    await page.add_init_script("""
        window.copiedReports=[];
        Object.defineProperty(navigator,'clipboard',{value:{
          writeText:async text=>{
            if(window.rejectCopy)throw new Error('sensitive browser failure');
            window.copiedReports.push(text);
          }
        }});
    """)
    await page.goto(f"http://localhost:{hub.port}/?open#settings")
    await page.fill("#settings-search", "反馈")
    await page.click('#settings-common [data-do="support"]')
    topic = page.locator("#support-topic")
    advice = page.locator("#support-advice")
    preview = page.locator("#support-report")
    status = page.locator("#support-status")
    copy = page.locator("#support-copy")
    await expect(advice).to_contain_text("尚未开启")
    assert not hub.state["address"] and hub.invite is None
    await expect(preview).to_have_attribute("readonly", "")
    assert not await page.evaluate("window.copiedReports.length")
    for size in (320, 390, 820, 1366):
        await page.set_viewport_size(dict(width=size, height=740))
        assert await page.locator("dialog").evaluate("d=>d.scrollWidth<=d.clientWidth+1"), size
    await advice.locator('[data-do="support-connect"]').click()
    await expect(page.locator("#before-pair")).to_be_visible()
    await page.click('dialog [data-do="support"]')
    await expect(copy).to_be_enabled()
    await page.click('dialog header [data-do="support-connect"]')
    assert not hub.state["address"] and hub.invite is None
    await page.click('dialog [data-do="support"]')
    await expect(copy).to_be_enabled()

    # Simulate a configured desktop in memory, without opening any network port.
    hub.state["address"] = ADDRESS
    hub.invite = dict(code="18377419", token="private-token", expires=int(time.time()) - 1, attempts=1)
    with patch.dict(hub.managers, {ADDRESS: object()}):
        await page.click("#support-retry")
        await expect(advice).to_contain_text("配对码已失效")
        await topic.select_option("install")
        await expect(advice).to_contain_text("未找到安卓安装包")
        await expect(advice.locator('[data-do="versions"]')).to_be_visible()
        await topic.select_option("find")
        await expect(advice).to_contain_text("手动输入")
        await topic.select_option("pair")
        await expect(advice).to_contain_text("配对码已失效")
        hub.invite["expires"] = int(time.time()) + 300
        await page.click("#support-retry")
        await expect(advice).to_contain_text("仍在有效期")
        assert await topic.input_value() == "pair"
        await copy.click()
        await expect(status).to_contain_text("已复制")
        report = await preview.input_value()
        assert await page.evaluate("window.copiedReports") == [report]
        assert "扫码或配对失败" in report and "手机访问" in report
        assert all(secret not in report for secret in (
            ADDRESS, "private-token", "18377419", "private-project", "private-site", str(hub.port)))
        assert hub.invite["attempts"] == 1
        await topic.select_option("drop")
        await expect(advice).to_contain_text("有效期")
        await topic.select_option("remote")
        await expect(advice.locator('[data-do="remote-guide"]')).to_be_visible()
        await expect(status).to_be_empty()
        await topic.select_option("project")
        await expect(advice.locator('[data-do="health"]')).to_be_visible()
        hub.state["devices"].append(dict(id="private-id", digest="digest", name="private-device",
                                         since=int(time.time()), expires=int(time.time()) + 300))
        await topic.select_option("library")
        await page.click("#support-retry")
        await expect(advice).to_contain_text("手机访问权限")
        assert "private-device" not in await preview.input_value()
        await topic.select_option("other")
        await page.evaluate("window.rejectCopy=true")
        await copy.click()
        await expect(status).to_contain_text("手动复制")
        assert await preview.evaluate("p=>p.selectionStart===0 && p.selectionEnd===p.value.length")
        assert await page.evaluate("window.copiedReports.length") == 1

        async def unexpected_response(route):
            await route.fulfill(json={"version": "1.2.3\nsecret", "edition": "secret", "network": "__proto__",
                                      "access": "off", "projects": "private-site", "extra": "private-token"})

        await page.route("**/api/ops/support", unexpected_response)
        await page.click("#support-retry")
        await expect(copy).to_be_enabled()
        report = await preview.input_value()
        assert "未能检查" in report and all(s not in report for s in ("secret", "private", "__proto__"))
        await page.unroute("**/api/ops/support", unexpected_response)
        await page.route("**/api/ops/support", lambda route: route.fulfill(status=503, json={"error":"private path"}))
        await page.click("#support-retry")
        await expect(advice).to_contain_text("暂时无法")
        assert "private" not in await page.locator("#support-panel").inner_text()
        assert "private" not in await preview.input_value()
        assert not errors, errors
        assert not any(r.path in ("/api/share", "/api/invite") for r in calls)
        assert not any(r.netloc and r.hostname != "localhost" for r in calls)
    hub.state["address"] = ""


async def main():
    with tempfile.TemporaryDirectory() as work, patch.object(server, "addresses", return_value=[
            dict(ip=ADDRESS, label="test network", rank=0)]):
        root = Path(work)
        hub = server.Hub(data=root / ".state", port=unused_port())
        hub.mobile.universal = root / "universal.apk"
        hub.lib.replace(hub.lib.build(dict(kind="link", name="private-project",
                                          url="https://example.com/private-site", shared=False), True))
        await hub.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await exercise(await browser.new_page(), hub)
                finally:
                    await browser.close()
        finally:
            await hub.close()
    print("PASS pairing diagnostics, redacted preview, clipboard fallback, explicit user actions")


if __name__ == "__main__":
    asyncio.run(main())
