"""Desktop QA panel and stale-release protection, using only temporary reports and releases."""
import asyncio
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qa.suite import plan, snapshot, source_id
from quality import Quality
from releases import WEB_FILES
import server


def fixture_report(root, number=1):
    sources = snapshot(root)
    key = f"20261226-080000-{number:06d}"
    data = dict(id=key, suite="full", started="2026-12-26T08:00:00", status="passed",
                sources=sources, fingerprint=source_id(sources), stale=False,
                stages=[dict(stage, status="passed", exit=0) for stage in plan("full")])
    folder = root / "test-output" / key
    folder.mkdir(parents=True)
    (folder / "report.json").write_text(json.dumps(data), "utf8")
    (folder / "index.html").write_text("<title>Sample</title>", "utf8")
    return folder


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        for filename in WEB_FILES:
            dest = root / "web" / filename
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / "web" / filename, dest)
        hub = server.Hub(data=root / "data", port=unused_port())
        hub.quality = Quality(hub, root)
        hub.mobile.releases.web = root / "web"
        await hub.mobile.admin("mobile/status", {})
        style = root / "web/style.css"
        style.write_bytes(style.read_bytes() + b"\n/* fixture */\n")
        report = fixture_report(root)
        await hub.start()
        errors = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page(viewport={"width": 1280, "height": 850})
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.set_default_timeout(6500)
                await page.goto(f"http://localhost:{hub.port}/")
                await page.locator('aside [data-do="quality"]').click()
                await expect(page.locator("#qa-state")).to_contain_text("已通过完整回归")
                if hub.quality.nested:
                    await expect(page.locator("#qa-run")).to_be_disabled()
                # Simulate a non-nested UI. Keep both side effects stubbed for the entire flow.
                with patch.object(hub.quality, "_launch") as launch, patch("quality.webbrowser.open", return_value=True) as opener:
                    hub.quality.nested = False
                    await page.locator('dialog [data-do="close"]').click()
                    await page.locator('aside [data-do="quality"]').click()
                    for suite in ("compat-local", "compat"):
                        await page.locator("#qa-suite").select_option(suite)
                        await expect(page.locator("#qa-compat")).to_be_visible()
                    await page.locator("#qa-suite").select_option("quick")
                    await expect(page.locator("#qa-compat")).to_be_hidden()
                    async with page.expect_response(lambda r: r.url.endswith("/api/quality/run")) as response:
                        await page.locator("#qa-run").click()
                    assert (await response.value).status == 200
                    launch.assert_called_once_with("quick")
                    page.once("dialog", lambda dialog: dialog.accept())
                    await page.locator("#qa-watch").click()
                    await expect(page.locator("#qa-watch .switch")).to_have_attribute("aria-checked", "true")
                    await page.locator("#qa-watch").click()
                    await expect(page.locator("#qa-watch .switch")).to_have_attribute("aria-checked", "false")
                    async with page.expect_response(lambda r: r.url.endswith("/api/quality/open")):
                        await page.locator("[data-qa-report]").first.click()
                    opener.assert_called_once_with((report / "index.html").as_uri())
                    for width in (320, 390, 1280):
                        await page.set_viewport_size({"width": width, "height": 850})
                        assert await page.evaluate("dialog.scrollWidth<=dialog.clientWidth+1")
                    await page.locator('#qa-panel [data-do="releases"]').click()
                    await expect(page.locator("#release-check")).to_contain_text("已通过完整回归")
                    style.write_bytes(style.read_bytes() + b"\n/* drift */\n")
                    await page.locator("#publish [type=submit]").click()
                    await expect(page.locator("dialog #error")).to_contain_text("源码或测试结果已变化")
                    assert hub.mobile.releases.latest_version() == 1
                    await page.locator('#release-check [data-do="quality"]').click()
                    await expect(page.locator("#qa-changes")).to_contain_text("手机界面")
                    await expect(page.locator("#qa-state")).to_contain_text("尚未通过")
                    fixture_report(root, 2)
                    await page.locator('#qa-panel [data-do="releases"]').click()
                    await expect(page.locator("#release-check")).to_contain_text("已通过完整回归")
                    await page.locator("#publish [type=submit]").click()
                    await expect(page.locator("#dialog .summary")).to_contain_text("已发布 v2")
                    assert hub.mobile.releases.latest_version() == 2
                assert not errors, errors
                await browser.close()
        finally:
            await hub.close()
    print("PASS desktop QA controls, watch consent, history, source drift, verified test-fixture release")


if __name__ == "__main__":
    asyncio.run(main())
