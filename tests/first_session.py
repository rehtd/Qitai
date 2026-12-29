"""V2.5 clean-room UI flow. No GitHub or public web service is contacted."""
import asyncio
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


async def exercise(browser, hub):
    page = await browser.new_page(viewport={"width": 1360, "height": 850})
    errors, external = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(6500)

    async def local(route):
        if urlsplit(route.request.url).hostname in {"localhost", "127.0.0.1"}:
            return await route.continue_()
        external.append(urlsplit(route.request.url).hostname)
        await route.abort()

    async def click(action):
        await page.locator(f'button[data-do="{action}"]:visible').first.click()

    await page.route("**/*", local)
    await page.goto(f"http://localhost:{hub.port}/")
    await click("guide-demo")
    await click("more")
    await click("edit")
    await page.locator('#editor input[value="spark"]').check()
    await page.locator('#editor input[value="violet"]').check()
    await page.select_option('#editor select[name=cover]', "orbit")
    await page.fill('#editor input[name=name]', "晨间助手 <1>")
    await page.check('#editor [name=pin]')
    await expect(page.locator("#cover-preview strong")).to_have_text("晨间助手 <1>")
    await expect(page.locator("#cover-preview .scenery")).to_be_visible()
    await page.click("#editor [type=submit]")
    await expect(page.locator("button.feature.orbit")).to_be_visible()
    await click("grid")
    await page.reload()
    await expect(page.locator(".grid-art .scenery")).to_be_visible()
    item = hub.state["items"][0]
    assert (item["icon"], item["color"], item["cover"]) == ("spark", "violet", "orbit")
    assert not item["shared"] and not hub.state["address"]
    await click("settings")
    await click("privacy")
    await expect(page.locator("dialog")).to_contain_text("整个服务端口")
    await click("close")
    await click("settings")
    await click("versions")
    await expect(page.locator("#release-channel")).to_be_disabled()
    await page.click("#official-repo")
    await expect(page.locator("#repository")).to_have_value("rehtd/Qitai")
    assert not hub.distribution.repo()
    await page.select_option("#release-channel", "preview")
    await click("version-save")
    await expect(page.locator('[data-do=version-check]')).to_be_enabled()
    assert hub.distribution.preview("rehtd/Qitai")
    await page.fill("#repository", "")
    await click("version-save")
    await expect(page.locator("#release-channel")).to_be_disabled()
    assert not hub.distribution.repo()
    await click("close")
    for width in (320, 390, 1280):
        await page.set_viewport_size({"width": width, "height": 810})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    assert not external and not errors, (external, errors)
    print("PASS empty library, built-in demo, covers, grid, privacy and opt-in release channels")


async def main():
    with tempfile.TemporaryDirectory() as work, patch.object(server, "addresses", return_value=[]):
        hub = server.Hub(data=Path(work) / ".state", port=unused_port())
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
