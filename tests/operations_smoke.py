"""Browser exercise using one disposable Python service, without dependency downloads."""
import asyncio
from pathlib import Path
import sys
import tempfile

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import Hub


async def check(page, app, root, key):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(8000)
    await page.goto(f"http://localhost:{app.port}/")
    await page.locator('.project [data-do="more"]').click()
    await page.locator('[data-do="ops"]').click()
    panel = page.locator("#service-ops")
    await expect(panel).to_contain_text("缺少 1 项")
    await panel.locator('[data-ops="preview"]').click()
    await expect(panel).to_contain_text("qitai-fixture-not-installed")
    await panel.locator('[data-ops="install"]').click()
    await expect(page.locator("#error")).to_contain_text("勾选")
    assert not app.ops.jobs and not (root / ".venv").exists()
    await panel.locator('[data-ops="inspect"]').click()
    await expect(page.locator("#error")).to_be_hidden()
    await panel.locator("summary").click()
    await panel.locator("#ops-idle").select_option("15")
    await panel.locator('[name="restart"]').check()
    await panel.locator('[data-ops="save"]').click()
    await expect(panel).to_contain_text("15 分钟闲置后停止")
    assert app.ops.policy(app.lib.find(key)) == {"idle": 15, "restart": True}
    (root / "requirements.txt").write_bytes(b"")
    await panel.locator('[data-ops="inspect"]').click()
    await expect(panel).to_contain_text("已配置按需启动")
    await panel.locator('[data-ops="start"]').click()
    await expect(panel).to_contain_text("已启动并核对服务端口")
    assert app.processes.owned(key)
    await panel.locator('[data-ops="stop"]').click()
    await expect(panel.locator('[data-ops="start"]')).to_be_visible()
    assert not app.processes.owned(key)
    await expect(page.locator("#toast")).to_contain_text("服务已停止")
    port = app.lib.find(key)["config"]["target"]
    async def respond(reader, writer):
        writer.close()
    async with await asyncio.start_server(respond, "127.0.0.1", port):
        await panel.locator('[data-ops="inspect"]').click()
        await expect(panel).to_contain_text("无法确认属于此项目")
        await expect(panel.locator('[data-ops="start"], [data-do="open"], [data-ops="stop"]')).to_have_count(0)
        await expect(panel.locator('[data-ops="edit"]')).to_be_enabled()
    await panel.locator('[data-ops="inspect"]').click()
    await expect(panel.locator('[data-ops="start"]')).to_be_enabled()
    for width in (320, 390, 820, 1366):
        await page.set_viewport_size(dict(width=width, height=740))
        assert await panel.evaluate("p=>p.closest('dialog').scrollWidth<=p.closest('dialog').clientWidth+1"), width
    assert not errors, errors


async def main():
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        app = Hub(data=root / ".state", port=unused_port())
        script = root / "app.py"
        script.write_text("from http.server import HTTPServer, SimpleHTTPRequestHandler\n"
                          "import os\nHTTPServer(('127.0.0.1',int(os.environ['PORT'])), "
                          "SimpleHTTPRequestHandler).serve_forever()\n", "utf8")
        (root / "requirements.txt").write_text("qitai-fixture-not-installed==1.0.0\n", "utf8")
        item = app.lib.build(dict(kind="service", script=str(script), runtime="python", name="测试服务",
                                   url=f"http://127.0.0.1:{unused_port()}", trusted=True), True)
        app.lib.replace(item)
        await app.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await check(await browser.new_page(), app, root, item["id"])
                finally:
                    await browser.close()
        finally:
            await app.close()
    print("PASS service health, dependency preview, explicit consent, scheduling, start and stop")


if __name__ == "__main__":
    asyncio.run(main())
