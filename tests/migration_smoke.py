"""Browser migration on two localhost ports with unrelated temporary profiles."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


async def exercise(page, src, dst, base):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(10000)
    panel = page.locator("#migration-panel")
    password = "migration test passphrase"

    async def open_page(hub, action):
        await page.goto(f"http://localhost:{hub.port}/")
        await page.locator('[data-do="settings"]:visible').first.click()
        await page.click("#settings-advanced > summary")
        await page.locator('[data-do="migration"]').click()
        await press(action)
        with patch.object(server.desktop, "pick_path", return_value=str(base)):
            await press("pick-folder-folder")
            await expect(panel.locator("#folder")).to_have_value(str(base))
        await panel.locator("#password").fill(password)

    async def press(key):
        await panel.locator(f'[data-migrate="{key}"]').click()

    async def width():
        for w in (320, 390, 1360):
            await page.set_viewport_size({"width": w, "height": 820})
            assert await page.locator("dialog").evaluate("d=>d.scrollWidth<=d.clientWidth+1"), w

    await open_page(src, "exportPage")
    await panel.locator("#again").fill(password)
    await panel.locator("summary").click()
    await panel.locator("[name=embed0]").check()
    await width()
    await press("export")
    await expect(panel).to_contain_text("加密备份已保存")
    archive, = base.glob("*.qitai")
    await open_page(dst, "restorePage")
    with patch.object(server.desktop, "pick_path", return_value=str(archive)) as picker:
        await press("pick-archive-backup")
        await expect(panel.locator("#archive")).to_have_value(str(archive))
        picker.assert_called_once_with("backup")
    await press("preview")
    await expect(panel.locator("[name=confirmed]")).to_be_visible()
    await width()
    await panel.locator("[name=confirmed]").check()
    await press("restore")
    await expect(panel).to_contain_text("已恢复 1 个项目")
    assert dst.state["items"][0]["id"] == src.state["items"][0]["id"]
    assert not dst.state["items"][0]["shared"]
    await press("main")
    await expect(panel).to_contain_text("当前库不会被覆盖")
    await press("exportPage")
    await panel.locator("summary").click()
    await expect(panel.locator("[name=embed0]")).to_be_visible()
    await expect(panel).to_contain_text(dst.state["items"][0]["name"])
    await page.reload()
    await expect(page.locator(".project")).to_have_count(1)
    assert not errors, errors
    print("PASS encrypted export, local picker, transfer, confirmation and dashboard refresh")


async def main():
    with tempfile.TemporaryDirectory() as work:
        base = Path(work).resolve()
        source = base / "project.html"
        source.write_text("<title>Reader</title>")
        src = server.Hub(base / "source" / ".state", port=unused_port())
        src.lib.replace(src.lib.build(dict(kind="static", path=str(source), projectPort=unused_port()), True))
        await src.start()
        try:
            dst = server.Hub(base / "target" / ".state", port=unused_port())
            await dst.start()
            try:
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch()
                    try:
                        await exercise(await browser.new_page(), src, dst, base)
                    finally:
                        await browser.close()
            finally:
                await dst.close()
        finally:
            await src.close()


if __name__ == "__main__":
    asyncio.run(main())
