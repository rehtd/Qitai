"""End-to-end intake from a clean desktop library, without reading real listeners."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


async def exercise(page, hub, collection):
    port = dict(label="Python", port=7860, url="http://127.0.0.1:7860")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(6000)
    add = page.locator('[data-do="add"]:visible').first
    with patch("smart.development_ports", return_value=[port]) as lookup, \
            patch("smart.listening", side_effect=AssertionError("no connection on discovery")), \
            patch("desktop.pick_path", side_effect=["", str(collection)]) as picker:
        await page.goto(f"http://127.0.0.1:{hub.port}/")
        await add.click()
        candidate = page.locator("[data-smart-port]")
        await expect(candidate).to_have_text("Python · 7860")
        await expect(candidate).to_be_visible()
        for width in (320, 700, 1240):
            await page.set_viewport_size(dict(width=width, height=740))
            assert await page.locator("dialog").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        await page.fill("#smart-source [name=value]", "8123")
        await expect(candidate).to_be_hidden()
        await page.fill("#smart-source [name=value]", "")
        await expect(candidate).to_be_visible()
        lookup.return_value = []
        await candidate.click()
        await expect(page.locator("#error")).to_contain_text("刷新")
        await page.click("#smart-ports-refresh")
        await expect(candidate).to_have_count(0)
        lookup.return_value = [port]
        await expect(page.locator("#smart-port-heading")).to_contain_text("未发现")
        await page.click("#smart-ports-refresh")
        await candidate.click()
        form = page.locator("#smart-review")
        await expect(form).to_contain_text("未验证网页")
        await expect(form).to_contain_text(port["url"])
        await expect(form.locator("[name=shared]")).not_to_be_checked()
        assert hub.state["items"] == []
        await form.locator("[type=submit]").click()
        await expect(page.locator(".project")).to_have_count(1)
        service, = hub.state["items"]
        assert not service["shared"] and set(service["config"]) == {"url", "target"}
        assert not hub.processes.children

        await add.click()
        heading = page.locator("#smart-port-heading")
        await expect(heading).to_contain_text("未发现")
        await page.click("#smart-ports summary")
        lookup.return_value = None
        await page.click("#smart-ports-refresh")
        await expect(heading).to_contain_text("手填")
        await page.click("#smart-scan")
        await page.click("#smart-pick-root")
        assert not hub.state["roots"]
        await page.click("#smart-pick-root")
        await expect(page.locator("#smart-results .smart-item")).to_have_count(2)
        assert hub.state["roots"] == [str(collection)]
        assert picker.call_count == 2
        await expect(page.locator("input[name=watch]")).not_to_be_checked()
        await page.click("#smart-all")
        await expect(page.locator("#smart-batch")).to_contain_text("1 项")
        await page.click("#smart-batch")
        await expect(page.locator(".project")).to_have_count(2)
        assert [row["kind"] for row in hub.state["items"]] == ["service", "static"]
        assert not any(row["shared"] for row in hub.state["items"])
        assert not hub.processes.children and not errors, errors


async def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        collection = root / "项目集合"
        for name in ("Reader", "Notes"):
            (collection / "apps" / name).mkdir(parents=True)
        (collection / "apps/Reader/index.html").write_text("<title>Reader</title>", "utf8")
        (collection / "apps/Notes/app.py").write_text("app = Flask(__name__)", "utf8")
        hub = server.Hub(data=root / ".state", port=unused_port())
        await hub.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await exercise(await browser.new_page(), hub, collection)
                finally:
                    await browser.close()
        finally:
            await hub.close()
    print("PASS read-only port hints, stale entry, manual fallback, folder discovery and private batch")


if __name__ == "__main__":
    asyncio.run(main())
