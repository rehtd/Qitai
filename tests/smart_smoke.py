"""Smart desktop intake with a disposable loopback library. Requires Playwright Chromium."""
import asyncio
from pathlib import Path
import sys
import tempfile

from aiohttp import web
from aiohttp.test_utils import TestServer, unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


async def exercise(page, app, root):
    board = root / "dashboard"
    board.mkdir()
    (board / "index.html").write_text("<title>旅行看板</title><link rel=stylesheet href=style.css>", "utf8")
    (board / "style.css").write_text("body{color:teal}", "utf8")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(7000)
    await page.goto(f"http://localhost:{app.port}/")
    await page.locator('[data-do="add"]:visible').first.click()
    await expect(page.locator("#smart-source")).to_be_visible()
    for width in (320, 700, 1320):
        await page.set_viewport_size({"width": width, "height": 820})
        assert await page.locator("#dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    await page.fill('#smart-source [name=value]', str(board / "index.html"))
    await page.click('#smart-source [type=submit]')
    await expect(page.locator("[data-smart-row]")).to_have_count(2)
    await page.locator("[data-smart-row]").first.click()
    await expect(page.locator('#smart-review [name=group]')).to_have_value("数据分析")
    await expect(page.locator('#smart-review [name=shared]')).not_to_be_checked()
    await page.check('#smart-review [name=shared]')
    await page.fill('#smart-review [name=name]', "保留自定义名")
    await page.click('#smart-review [type=submit]')
    await expect(page.locator(".project")).to_have_count(1)
    project = app.state["items"][0]
    assert project["config"]["scope"] == "folder" and project["shared"]
    await page.evaluate("""() => {
        const transfer = new DataTransfer();
        transfer.setData('text/plain', 'https://example.invalid/demo');
        document.querySelector('#shell').dispatchEvent(new DragEvent('drop',
            {bubbles:true, cancelable:true, dataTransfer:transfer}));
    }""")
    await expect(page.locator('#smart-review [name=name]')).to_have_value('example.invalid')
    await page.click('dialog header [data-do=close]')

    script = root / "service" / "main.py"
    script.parent.mkdir()
    script.write_text("from fastapi import FastAPI\napp = FastAPI()", "utf8")
    await page.evaluate("value => window.QitaiSmart.open(value)", str(script))
    await expect(page.locator("#smart-env")).to_contain_text("环境预检")
    await expect(page.locator("#editor [name=runtime]")).to_have_value("fastapi")
    await expect(page.locator("#editor [name=trusted]")).not_to_be_checked()
    await page.click("#editor [type=submit]")
    await expect(page.locator("#editor")).to_be_visible()
    assert len(app.state["items"]) == 1 and not app.processes.children
    await page.click('dialog header [data-do=close]')

    for name in ("Notes", "Gallery"):
        folder = root / name
        folder.mkdir()
        (folder / "index.html").write_text(f"<title>{name}</title>", "utf8")
    await page.locator('[data-do="add"]:visible').first.click()
    await page.click("#smart-scan")
    await expect(page.locator("#smart-results .smart-item")).to_have_count(3)
    await expect(page.locator("input[name=chosen]")).to_have_count(2)
    await page.locator(".smart-item [data-smart-row]").filter(has_text="Notes").click()
    await expect(page.locator("#smart-review")).to_be_visible()
    await page.click("dialog header [aria-label=返回]")
    await expect(page.locator("#smart-results .smart-item")).to_have_count(3)
    async with page.expect_response("**/api/smart/watch") as response:
        await page.check("input[name=watch]")
    assert (await response.value).status == 200 and app.state["watchRoots"]
    await page.reload()
    await expect(page.locator('aside [data-smart-count]')).to_have_text('3 个待确认', timeout=9000)
    await page.click('aside [data-do=smart-scan]')
    await page.locator('#dialog [data-do=roots]').click()
    await expect(page.locator("#roots")).to_be_visible()
    await page.click("dialog header [aria-label=返回]")
    await expect(page.locator("#smart-results .smart-item")).to_have_count(3)
    await page.locator("[data-smart-ignore]").first.click()
    await expect(page.locator("#smart-results .smart-item")).to_have_count(2)
    await page.click("#smart-reset")
    await expect(page.locator("#smart-results .smart-item")).to_have_count(3)
    await page.click("#smart-all")
    await expect(page.locator("#smart-batch")).to_contain_text("2 项")
    await page.click("#smart-all")
    await expect(page.locator("#smart-batch")).to_be_disabled()
    await page.click("#smart-all")
    await page.click("#smart-batch")
    await expect(page.locator(".project")).to_have_count(3)
    assert all(not it["shared"] and it["kind"] == "static" for it in app.state["items"][1:])

    moved = board.rename(root / "new place")
    await page.evaluate("refresh()")
    await page.get_by_role("button", name="保留自定义名 的操作").click()
    await page.click('dialog [data-do=repair]')
    await page.locator("#smart-matches [data-match]").first.click()
    await expect(page.locator('#smart-repair [name=value]')).to_have_value(str(moved))
    await page.check('#smart-repair [name=confirm]')
    await page.click('#smart-repair [type=submit]')
    await expect(page.locator("#smart-repair")).to_be_visible()
    assert app.lib.find(project["id"])["config"]["root"] == str(board)
    await page.check('#smart-repair [name=resumeSharing]')
    await page.click('#smart-repair [type=submit]')
    await expect(page.locator("dialog")).not_to_be_visible()
    updated = app.lib.find(project["id"])
    assert updated["shared"] and updated["config"]["root"] == str(moved)
    assert updated["port"] == project["port"] and updated["name"] == project["name"]
    assert not errors, errors


async def port_only(page, app):
    """Connect an independent service, check the exact port, open, and remove."""
    requests = []

    async def index(request):
        requests.append(request.path)
        return web.Response(text="Independent display", content_type="text/plain")

    demo = web.Application()
    demo.router.add_get("/", index)
    owner = f"http://127.0.0.1:{app.port}/"
    await page.goto(owner)
    await expect(page.locator("aside [data-do=shares]")).to_have_count(0)
    await page.locator('[data-do=add]:visible').first.click()
    await expect(page.locator('#smart-manual [data-do=new-service]')).not_to_be_visible()
    await page.fill('#smart-source [name=value]', '65536')
    await page.click('#smart-source [type=submit]')
    await expect(page.locator('#error')).to_contain_text('65535')
    await expect(page.locator("#smart-fix")).to_be_visible()
    await expect(page.locator("#smart-switch")).to_be_hidden()
    await page.click("#smart-change")
    await expect(page.locator('#smart-source [name=value]')).to_be_focused()
    await page.locator("#smart-template").select_option("auto")
    await page.fill('#smart-source [name=value]', "7001:80")
    await page.click('#smart-source [type=submit]')
    await expect(page.locator("#smart-switch")).to_contain_text("Docker")
    await page.click("#smart-switch")
    await expect(page.locator("#smart-template")).to_have_value("docker")
    await expect(page.locator("#smart-source [name=value]")).to_have_value("7001:80")
    await expect(page.locator("#smart-source [data-smart-pick=file]")).to_be_disabled()
    await expect(page.locator("#smart-source [data-smart-pick=folder]")).to_be_hidden()
    await expect(page.locator("#smart-source")).to_contain_text("电脑端口或映射")
    async with TestServer(demo, host="127.0.0.1") as service:
        port = str(service.port)
        await page.fill('#smart-source [name=value]', '127.0.0.1:'+port+'->80/tcp')
        await expect(page.locator('#entry-tip')).to_contain_text('8080:80')
        await page.click('#smart-source [type=submit]')
        form = page.locator('#smart-review')
        await expect(form).to_contain_text("Docker")
        await expect(form).to_contain_text("127.0.0.1:"+port)
        await expect(form).to_contain_text('整个端口')
        await expect(form.locator('[name=shared]')).not_to_be_checked()
        await expect(form.locator('[name=script],[name=trusted],[name=runtime]')).to_have_count(0)
        for w in (320, 700, 1240):
            await page.set_viewport_size(dict(width=w, height=730))
            assert await page.locator("#dialog").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        await page.click('#check-port')
        await expect(page.locator('#port-state')).to_contain_text('端口有响应')
        await form.locator('[name=name]').fill("端口展示")
        await form.locator('[type=submit]').click()
        await expect(page.locator(".project")).to_have_count(4)
        assert not requests and not app.processes.children
        row = next(r for r in app.state["items"] if r["name"] == "端口展示")
        assert not row["shared"] and set(row["config"]) == {"target", "url"}
        await page.get_by_role("button", name="打开 端口展示", exact=True).click()
        await expect(page.locator("body")).to_contain_text("Independent display")
        await page.goto(owner)
        await page.get_by_role("button", name="端口展示 的操作").click()
        await page.click('dialog [data-do=visitor-share]')
        await expect(page.locator('#title')).to_have_text('临时体验')
        await expect(page.locator('#visitor-create')).to_contain_text('全部接口')
        await expect(page.locator('#visitor-create [name=serviceConfirmed]')).not_to_be_checked()
        await page.click('dialog header [data-do=close]')
        await page.get_by_role("button", name="端口展示 的操作").click()
        await page.click('dialog [data-do=remove]')
        await page.click('dialog [data-do=yes-remove]')
        await expect(page.locator(".project")).to_have_count(3)
        response = await page.request.get(str(service.make_url("/")))
        assert await response.text() == "Independent display" and not app.processes.children
    await page.evaluate("port=>window.QitaiSmart.open(port)", port)
    await page.click('#check-port')
    await expect(page.locator('#port-state')).to_contain_text('端口无响应')
    await page.locator('#smart-review [name=name]').fill("未启动的服务")
    await page.locator('#smart-review [type=submit]').click()
    await page.get_by_role("button", name="打开 未启动的服务", exact=True).click()
    await expect(page.locator("#ops-failed")).to_contain_text("没有响应")
    await expect(page.locator("#ops-next")).to_contain_text("映射到电脑")
    await page.locator('#service-ops [data-ops=inspect]').click()
    await expect(page.locator('#service-ops [data-ops=edit]')).to_be_visible()
    assert not app.processes.children


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        root = folder / "测试空间"
        root.mkdir()
        app = server.Hub(data=folder / "data", base=root, port=unused_port())
        await app.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    page = await browser.new_page(viewport={"width": 1320, "height": 820})
                    await exercise(page, app, root)
                    await port_only(page, app)
                    print("PASS port-only entry, no HTTP during check, permission scope, open, detach, offline")
                finally:
                    await browser.close()
        finally:
            await app.close()
    print("PASS smart intake, dependency scope, service consent, drop URL, watch, ignore, batch, confirmed shared relocation")


if __name__ == "__main__":
    asyncio.run(main())
