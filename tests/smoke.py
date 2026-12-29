"""Run manually from the repository root with python -B tests/smoke.py. Loopback only."""
import asyncio
import json
import secrets
import socket
from contextlib import ExitStack
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server

PHONE = "127.0.0.2"


def test_ports():
    # Checking just one ephemeral port doesn't reserve the next project port.
    # Use a contiguous block outside the Windows ephemeral range and check both listeners.
    for _ in range(60):
        first = 33000 + secrets.randbelow(8000)
        try:
            with ExitStack() as stack:
                for ip in (server.LOOP, PHONE):
                    for port in range(first, first + 6):
                        sock = stack.enter_context(socket.socket())
                        sock.bind((ip,port))
                return first
        except OSError:
            continue
    raise RuntimeError("No free loopback ports for the browser fixture")


async def open_page(phone, title, text):
    async with phone.expect_response(lambda r: r.url.endswith("/api/open")) as response:
        await phone.get_by_role("button", name="打开 "+title, exact=True).click()
    result = await response.value
    if result.status != 200:
        raise AssertionError((title, result.status, await result.text()))
    await expect(phone.locator("p")).to_have_text(text)


async def click(page, action):
    await page.locator(f'[data-do="{action}"]:visible').first.click()


async def check_discovery_and_manifest(page, data, app):
    site, tool = data / "reports", data / "tools"
    site.mkdir()
    tool.mkdir()
    (site / "index.html").write_text("<title>月度报告</title>", encoding="utf-8")
    (tool / "main.py").write_text("# Never launched by this test.\n", encoding="utf-8")
    manifest = tool / "qitai.json"
    port = unused_port()
    while port == app.port or any(i["port"] == port for i in app.state["items"]):
        port = unused_port()
    manifest.write_text(json.dumps({
        "name": "数据看板", "version": "1.2", "category": "办公",
        "runtime": {"type": "python", "entry": "main.py", "port": port},
        "trusted": True, "shared": True,
    }), encoding="utf-8")

    await page.reload()
    await click(page, "settings")
    await page.click("#settings-advanced > summary")
    await click(page, "roots")
    for count, root in enumerate((site, tool), 1):
        await page.fill('#roots [name="path"]', str(root))
        await page.click("#roots [type=submit]")
        await expect(page.locator(".root-list li")).to_have_count(count)
    await page.click('#roots [data-do="discover"]')
    results = page.locator('[data-do="suggest"]')
    await expect(results).to_have_count(2)
    await results.filter(has_text="月度报告").click()
    await expect(page.locator('[name="shared"]')).not_to_be_checked()
    await page.click("#editor [type=submit]")
    report = page.locator(".info strong", has_text="月度报告")
    await expect(report).to_be_visible()
    await click(page, "settings")
    await page.click("#settings-advanced > summary")
    await click(page, "roots")
    await page.locator('[data-do="remove-root"]').first.click()
    await expect(page.locator(".root-list li")).to_have_count(1)
    await click(page, "close")
    await expect(report).to_be_visible()
    assert (site / "index.html").is_file()

    await click(page, "add")
    await page.click("#smart-manual summary")
    await click(page, "manifest")
    await page.fill('#manifest [name="path"]', str(manifest))
    await page.click("#manifest [type=submit]")
    await expect(page.locator('[name="group"]')).to_have_value("办公")
    await expect(page.locator('[name="shared"]')).not_to_be_checked()
    trusted = page.locator('[name="trusted"]')
    await expect(trusted).not_to_be_checked()
    await page.click("#editor [type=submit]")
    assert await trusted.evaluate("el => el.validity.valueMissing")
    await page.fill('[name="name"]', "本机看板")
    await trusted.check()
    await page.click("#editor [type=submit]")
    await expect(page.locator(".info strong", has_text="本机看板")).to_be_visible()
    item = next(row for row in app.state["items"] if row["name"] == "本机看板")
    assert item["manifest"] == str(manifest) and item["version"] == "1.2"
    assert not item["shared"] and not app.processes.owned(item["id"])


async def check_custom_site(page, phone, data, hub):
    root = data / "city charts" / "out"
    root.mkdir(parents=True)
    (root / "board.htm").write_text(
        '<title>城市地图</title><link rel="stylesheet" href="/main.css"><p>loading</p>'
        '<script type="module" src="/main.js"></script>', encoding="utf-8")
    (root / "main.js").write_text(
        'const r=await fetch("/city.geojson");const d=await r.json();'
        'document.querySelector("p").textContent=d.name;', encoding="utf-8")
    (root / "main.css").write_text("p{color:rgb(12,34,56)}", encoding="utf-8")
    (root / "city.geojson").write_text('{"name":"Porto"}', encoding="utf-8")
    (root / "draft.csv").write_text("draft", encoding="utf-8")
    (root / "notes.txt").write_text("unused", encoding="utf-8")
    await click(page, "add")
    await page.click("#smart-manual summary")
    await click(page, "new-static")
    await page.fill("#editor [name=path]", str(root))
    await page.click(".folder-options summary")
    await page.fill("#editor [name=startPage]", "board.htm")
    for ext in ("geojson", "csv"):
        await page.check(f"#editor [name=assetTypes][value={ext}]")
    await page.fill("#editor [name=exclude]", "draft.csv\nnotes.txt")
    await page.check("#editor [name=spa]")
    await expect(page.locator("#editor [name=shared]")).not_to_be_checked()
    await page.check("#editor [name=shared]")
    await page.click(".port-options summary")
    await page.fill("#editor [name=projectPort]", str(hub.port + 5))
    for width in (320, 375, 1280):
        await page.set_viewport_size(dict(width=width, height=720))
        assert await page.locator("#editor").evaluate("e=>e.scrollWidth<=e.clientWidth+1"), width
    await page.click("#editor [type=submit]")
    await expect(page.locator(".info strong", has_text="城市地图")).to_be_visible()
    item = next(i for i in hub.state["items"] if i["name"] == "城市地图")
    assert item["port"] == hub.port + 5 and item["config"]["assetTypes"] == ["csv", "geojson"]
    await page.reload()
    await page.get_by_role("button", name="城市地图 的操作").click()
    await click(page, "edit")
    await expect(page.locator("#editor [name=shared]")).to_be_checked()
    await expect(page.locator("#editor [name=startPage]")).to_have_value("board.htm")
    await expect(page.locator("#editor [name=assetTypes][value=geojson]")).to_be_checked()
    await expect(page.locator("#editor [name=exclude]")).to_have_value("draft.csv\nnotes.txt")
    await page.click("#editor [type=submit]")
    await expect(page.locator("dialog")).not_to_be_visible()
    await page.get_by_role("button", name="城市地图 的操作").click()
    await click(page, "visitor-share")
    await expect(page.locator(".visitor-files li")).to_have_count(4)
    await click(page, "close")
    await phone.reload()
    await open_page(phone, "城市地图", "Porto")
    await expect(phone.locator("p")).to_have_css("color", "rgb(12, 34, 56)")
    origin = f"http://{PHONE}:{item['port']}"
    for path in ("draft.csv", "notes.txt"):
        assert (await phone.request.get(origin + "/" + path)).status == 404
    await phone.goto(origin + "/user/123")
    await expect(phone.locator("p")).to_have_text("Porto")
    await phone.goto(f"http://{PHONE}:{hub.port}/")


async def main():
    with tempfile.TemporaryDirectory() as temp, patch.object(server, "addresses", return_value=[
        {"ip": PHONE, "label": "测试局域网", "rank": 0}
    ]):
        data = Path(temp)
        app = server.Hub(data=data, port=test_ports())
        app.state["nextPort"] = app.port + 1
        url = f"http://localhost:{app.port}/"
        test_file = data / "demo.html"
        test_file.write_text("<title>我的页面</title><p>独立文件</p>", encoding="utf-8")
        await app.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                computer = await browser.new_page(viewport={"width": 1366, "height": 880})
                phone = await browser.new_page(viewport={"width": 375, "height": 812}, is_mobile=True,
                                               has_touch=True, reduced_motion="reduce")
                errors = []
                for tab in (computer, phone):
                    tab.on("pageerror", lambda exc: errors.append(str(exc)))
                    tab.set_default_timeout(5500)
                await phone.add_init_script("Object.defineProperty(navigator, 'mediaDevices', {value: undefined})")
                await computer.goto(url)
                await computer.locator("#content").wait_for()
                count = len(app.state["items"])
                await click(computer, "add")
                await computer.click("#smart-manual summary")
                await click(computer, "new-static")
                await computer.fill('[name="path"]', str(test_file))
                await expect(computer.locator("#editor [name=shared]")).not_to_be_checked()
                await computer.check("#editor [name=shared]")
                await computer.locator("#editor [type=submit]").click()
                await expect(computer.locator(".project")).to_have_count(count + 1)
                await click(computer, "connect")
                await computer.click("[data-pair-mode=web]")
                await click(computer, "share")
                await computer.locator("#qr").wait_for()
                try:
                    import cv2
                    import numpy as np
                except ImportError:
                    pair_url = f"http://{PHONE}:{app.port}/#pair={app.invite['token']}"
                else:
                    qr = np.frombuffer(await computer.locator("#qr").screenshot(), dtype=np.uint8)
                    pair_url, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imdecode(qr, 0))
                    assert pair_url == f"http://{PHONE}:{app.port}/#pair={app.invite['token']}"
                await phone.goto(pair_url)
                await expect(phone.locator(".project")).to_have_count(count + 1)
                assert "#" not in phone.url
                await phone.reload()
                await expect(phone.locator(".project")).to_have_count(count + 1)
                await phone.locator("#search").fill("我的页面")
                await expect(phone.locator(".project")).to_have_count(1)
                await click(phone, "more")
                await click(phone, "edit")
                assert await phone.locator('[name="path"]').count() == 0
                await phone.fill('[name="name"]', "随身笔记")
                await phone.fill('[name="group"]', "测试")
                await phone.locator("#editor [type=submit]").click()
                await expect(phone.locator("dialog")).not_to_be_visible()
                await phone.locator("#search").fill("")
                await open_page(phone, "随身笔记", "独立文件")
                await phone.go_back()
                await phone.locator("#content").wait_for()
                await computer.reload()
                await expect(computer.locator(".info strong", has_text="随身笔记")).to_be_visible()
                await click(phone, "add")
                await click(phone, "new-link")
                await phone.fill('[name="url"]', "https://example.invalid/test")
                await phone.fill('[name="name"]', "测试链接")
                await phone.locator("#editor [type=submit]").click()
                await expect(phone.locator(".project")).to_have_count(count+2)
                await phone.get_by_role("button", name="测试链接 的操作").click()
                await click(phone, "remove")
                await click(phone, "yes-remove")
                await expect(phone.locator(".project")).to_have_count(count+1)
                await click(phone, "add")
                await click(phone, "import")
                await phone.set_input_files('input[type=file]', {
                    "name": "测试网页.html", "mimeType": "text/html",
                    "buffer": "<title>手机导入</title><p>文件内容</p>".encode()
                })
                await phone.locator("#import [type=submit]").click()
                await expect(phone.locator(".project")).to_have_count(count+2)
                await open_page(phone, "手机导入", "文件内容")
                await phone.go_back()
                await phone.get_by_role("button", name="手机导入 的操作").click()
                await click(phone, "remove")
                await click(phone, "yes-remove")
                await expect(phone.locator(".project")).to_have_count(count+1)
                assert not list((data / "imports").iterdir())
                for w, h in ((320,620), (375,812), (812,375), (768,1024), (1024,768), (1440,900)):
                    await phone.set_viewport_size(dict(width=w, height=h))
                    await phone.evaluate("document.documentElement.style.fontSize='20px'")
                    assert await phone.evaluate("document.body.scrollWidth<=innerWidth+1"), w
                await phone.evaluate("document.documentElement.style.fontSize=''")
                await phone.set_viewport_size(dict(width=375, height=812))
                await check_discovery_and_manifest(computer, data, app)
                await phone.reload()
                await expect(phone.locator(".project")).to_have_count(count + 1)
                await check_custom_site(computer, phone, data, app)
                await click(computer, "connect")
                await click(computer, "disable")
                await expect(computer.locator("#title")).to_contain_text("关闭所有手机访问")
                assert app.state["address"] and app.state["devices"]
                await computer.get_by_role("button", name="取消", exact=True).click()
                await expect(computer.locator("dialog")).not_to_be_visible()
                assert app.state["address"] and app.state["devices"]
                await click(computer, "connect")
                await click(computer, "revoke")
                await expect(computer.locator("dialog .explain")).to_contain_text("其他设备可能需要重新打开项目")
                await click(computer, "yes-revoke")
                await expect(computer.locator("button[data-do=revoke]")).to_have_count(0)
                await phone.reload()
                await expect(phone.locator("#pair-form")).to_be_visible()
                await browser.close()
                assert not errors, errors
                print("PASS browser pairing, persistence, CRUD, discovery, manifest, custom homepage/assets/exclusions/port, responsive widths, launch and revoke")
        finally:
            await app.close()


if __name__ == "__main__":
    asyncio.run(main())
