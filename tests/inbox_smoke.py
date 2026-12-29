"""Exercise the deployed message reader in Chromium using a temporary, loopback-only hub."""
import asyncio
import base64
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import wave

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


async def seed(hub, root):
    started = int(time.time())
    for index in range(42):
        await hub.inbox.publish("history", "历史来源", dict(title=f"历史 {index:02d}", content="旧消息",
                                                         created=started - (43-index) * 86400))
    image = root / "thumbnail.png"
    image.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    audio = root / "silent.wav"
    with wave.open(str(audio), "wb") as dest:
        dest.setparams((1, 2, 8000, 0, "NONE", ""))
        dest.writeframes(bytes(1600))
    doc = root / "sample.pdf"
    doc.write_bytes(b"%PDF-1.4\n%%EOF")
    fixtures = [
        ("html", "图文测试", """<p id="shell" onclick="window.ran=1" data-do="quit">可信正文</p>
            <img src="https://fixture.invalid/image" onerror="window.ran=1">
            <script>window.ran=2</script><form action="/"><input autofocus></form>
            <video src="https://fixture.invalid/media"></video>
            <svg onload="window.ran=3"></svg><a href="javascript:window.ran=4">危险</a>
            <a href="https://fixture.invalid/page">来源</a>"""),
        ("markdown", "阅读测试", "# 消息标题\n**加粗**\n- 梨子\n- 桃子\n> 引文\n"
         "| A | B |\n| --- | --- |\n| 3 | 5 |\n```js\nconst x = '<script>';\n```"),
        ("json", "栏目测试", dict(schema="brief.v1", date="2026-01-01", canFavorite=True, sections=[
            dict(title="一个栏目", items=[
                dict(id=0, title="第一条", paragraphs=[dict(label="要点", text="第一行\n第二行")],
                     links=[dict(label="来源页", url="https://fixture.invalid/article")]),
                dict(title="无编号的条目", paragraphs=[]),
            ]), dict(title="第二栏目", items=[])])),
        ("table", "表格测试", dict(columns=["类型", "数值"], rows=[["<img>", 3], ["单元格" * 90, 4]])),
        ("chart", "折线测试", dict(labels=["一", "二", "三"], values=[-2, 1, 4], type="line")),
        ("task", "待办测试", "整理收件箱"),
        ("gallery", "附件测试", "附图与音频"),
        ("text", "纯文本测试", "<script>window.ran=5</script>"),
    ]
    for kind, title, content in fixtures:
        payload = dict(title=title, content=content, format=kind, summary="示例" * 60)
        if kind == "gallery":
            payload.update(attachments=[dict(path=str(path)) for path in (image, image, audio, doc)])
        if kind == "task":
            payload.update(actions=[dict(action="done", label="完成整理"),
                                    dict(action="snooze", label="稍后跟进")])
        await hub.inbox.publish("sample", "本地演示", payload)


async def exercise(browser, hub):
    page = await browser.new_page(viewport={"width": 1360, "height": 850})
    page.set_default_timeout(6000)
    errors, remote = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    async def block(route):
        remote.append(route.request.url)
        await route.abort()

    await page.route("https://fixture.invalid/**", block)
    await page.goto(f"http://localhost:{hub.port}/")
    box = page.locator(".in-box")
    dialog = page.locator("dialog[open]")

    def op(key):
        return page.locator(f'[data-ib="{key}"]')

    async def close():
        await dialog.locator('[data-do="close"]').click()
        await expect(dialog).to_have_count(0)

    async def widths():
        for width in (320, 390, 768, 1360):
            await page.set_viewport_size({"width": width, "height": 800})
            sizes = await page.evaluate("""() => [document.documentElement, ...document.querySelectorAll('dialog[open]')]
                     .filter(el => el.scrollWidth > el.clientWidth+1)
                     .map(el => [el.tagName, el.clientWidth, el.scrollWidth])""")
            assert not sizes, (width, sizes)

    async def open_item(text):
        await box.locator(".in-open").filter(has_text=text).first.click()
        await expect(dialog.locator(".in-detail>h1")).to_have_text(text)

    async def select_tab(key):
        await page.locator(f'[data-ib=tab][data-key={key}]').click()
        await expect(page.locator(f'[data-ib=tab][data-key={key}]')).to_have_attribute("aria-pressed", "true")

    await page.locator('button[data-do="inbox"]:visible').first.click()
    await expect(box.locator(".in-row")).to_have_count(40)
    await widths()
    await op("next").click()
    await expect(box).to_contain_text("历史 00")
    await op("prev").click()
    await expect(box).to_contain_text("图文测试")
    await page.fill("#search", "图文测试")
    await expect(box.locator(".in-row")).to_have_count(1)
    await open_item("图文测试")
    await expect(dialog.locator(".in-body")).to_contain_text("可信正文")
    await expect(dialog.locator(".in-body :is(script,svg[onload],form,input,video,img,[onclick],[data-do],#shell)")).to_have_count(0)
    assert not await page.evaluate("!!window.ran")
    assert not remote, remote
    await expect(dialog.locator(".in-body [data-url^='javascript:']")).to_have_count(0)
    await op("night").click()
    await op("font-up").click()
    await expect(dialog.locator(".in-body")).to_have_attribute("data-size", "1")
    await widths()
    await op("save").click()
    await expect(op("save")).to_have_attribute("aria-pressed", "true")
    await close()
    await page.fill("#search", "")
    await select_tab("saved")
    await expect(box.locator(".in-row")).to_have_count(1)
    await open_item("图文测试")
    await op("archive").click()
    await expect(dialog).to_have_count(0)
    await select_tab("archived")
    await expect(box).to_contain_text("图文测试")
    await open_item("图文测试")
    await op("archive").click()
    await expect(op("archive")).to_contain_text("归档")
    await close()
    await select_tab("all")
    await page.select_option("#in-source", "sample")
    await expect(box.locator(".in-row")).to_have_count(8)

    await open_item("阅读测试")
    await expect(dialog.locator(".in-body h1")).to_have_text("消息标题")
    await expect(dialog.locator(".in-body li")).to_have_count(2)
    await expect(dialog.locator(".in-body td")).to_have_count(2)
    await expect(dialog.locator(".in-body code")).to_contain_text("const x = '<script>';")
    await op("copy").click()
    await expect(dialog.locator("#toast")).to_contain_text("复制")
    await widths()
    await close()
    await open_item("栏目测试")
    await expect(dialog.locator(".in-brief .in-lines")).to_contain_text("第一行\n第二行")
    await dialog.locator(".in-toc summary").click()
    await op("jump").last.click()
    await op("toc").last.click()
    await expect(op("jump").first).to_be_visible()
    await expect(op("favorite")).to_have_count(1)
    await expect(op("favorite")).to_have_attribute("data-index", "0")
    await expect(dialog.locator("[data-ib=link]")).to_have_attribute("data-url", "https://fixture.invalid/article")
    await widths()
    await close()
    await open_item("表格测试")
    await expect(dialog.locator("td")).to_have_count(4)
    await expect(dialog.locator(".in-body img")).to_have_count(0)
    await widths()
    await close()
    await open_item("折线测试")
    await expect(dialog.locator(".in-chart svg circle")).to_have_count(3)
    await widths()
    await close()
    await open_item("纯文本测试")
    await expect(dialog.locator(".in-lines")).to_contain_text("<script>")
    await close()


    await open_item("附件测试")
    await expect(dialog.locator(".in-file img")).to_have_count(2)
    await expect(dialog.locator(".in-file audio")).to_have_count(1)
    await expect(dialog.locator(".in-file button[data-ib=file]")).to_contain_text("sample.pdf")
    await page.wait_for_function("document.querySelector('.in-file audio')?.readyState >= 1")
    await op("zoom").first.click()
    await op("after").click()
    await expect(dialog.locator(".in-gallery")).to_contain_text("2 / 2")
    await page.keyboard.press("Escape")
    await expect(dialog.locator(".in-gallery")).to_have_count(0)
    await widths()
    await close()
    await open_item("待办测试")
    await expect(op("done")).to_contain_text("完成整理")
    await op("done").click()
    await expect(op("done")).to_have_attribute("aria-pressed", "true")
    await op("later").click()
    await op("snooze").first.click()
    await expect(dialog).to_have_count(0)
    await select_tab("unread")
    await expect(box).to_contain_text("提醒于")
    await open_item("待办测试")
    await op("later").click()
    await expect(op("later")).to_contain_text("稍后跟进")
    await close()

    await op("ask-read").click()
    await op("read-all").click()
    await expect(box.locator(".in-row")).to_have_count(0)
    await op("settings").click()
    await dialog.locator("#in-quiet").check()
    await dialog.locator("#in-start").fill("21:30")
    sub = dialog.locator('[data-ib=subscribe][data-source="sample"]')
    await sub.click()
    await expect(sub).to_have_attribute("aria-checked", "false")
    await widths()
    await op("prefs").click()
    await expect(dialog).to_have_count(0)
    await op("settings").click()
    await expect(dialog.locator("#in-start")).to_have_value("21:30")
    await expect(dialog.locator("#in-quiet")).to_be_checked()
    await expect(sub).to_have_attribute("aria-checked", "false")
    await close()
    await page.reload()
    await page.locator('button[data-do="inbox"]:visible').first.click()
    await select_tab("saved")
    await open_item("图文测试")
    await expect(dialog.locator(".in-body")).to_have_attribute("data-size", "1")
    for _ in range(2):
        await op("font-up").click()
    await expect(op("font-up")).to_be_disabled()
    for _ in range(4):
        await op("font-down").click()
    await expect(op("font-down")).to_be_disabled()
    await expect(op("font-up")).to_be_enabled()
    await close()

    # Exercise the actual desktop flow without touching any saved projects or credentials.
    await page.evaluate("""() => api('save', {kind:'link',url:'https://fixture.invalid/',
                                           name:'示例项目', shared:true})""")
    await page.reload()
    await page.locator('button[data-do="inbox"]:visible').first.click()
    manage = box.locator('[data-do="inbox-admin"]')

    def command(key):
        return dialog.locator(f'[data-manage="{key}"]')

    async def submit():
        await dialog.locator("#im-form .primary").click()

    # A newly sent message must be visible even from a filtered view.
    await select_tab("saved")
    await page.select_option("#in-source", "sample")
    await manage.click()
    await command("send").click()
    await expect(dialog.locator('#im-audience')).to_contain_text('所有已配对设备')
    await dialog.locator('[name=project]').select_option(label='示例项目')
    await expect(dialog.locator('#im-audience')).to_contain_text('自动显示')
    await expect(dialog.locator('[name=open]')).to_have_count(0)
    await page.fill('dialog [name=title]', "手动推送")
    await page.select_option('dialog [name=format]', "table")
    await page.fill('dialog [name=body]', '[{"项目":"演示","数量":6}]')
    await widths()
    await submit()
    await expect(box).to_contain_text("手动推送")
    await expect(page.locator('[data-ib=tab][data-key=all]')).to_have_attribute("aria-pressed", "true")
    await expect(page.locator('#in-source')).to_have_value('')
    await open_item("手动推送")
    await expect(dialog.locator('[data-do=open]')).to_have_count(1)
    await expect(dialog.locator("tbody td")).to_have_count(2)
    await close()
    await manage.click()
    await command("plan").first.click()
    await page.fill('dialog [name=name]', "临时计划")
    await page.fill('dialog [name=title]', "计划推送")
    await page.fill('dialog [name=body]', "测试计划")
    await page.fill('dialog [name=times]', "08:05, 15:35")
    await widths()
    await submit()
    await expect(dialog).to_contain_text("08:05 / 15:35")
    await close()

    # A stale project binding must not silently turn into an all-device broadcast.
    async def stale_source(route):
        response = await route.fetch()
        data = await response.json()
        data["schedules"][0]["project"] = "missing-project"
        await route.fulfill(response=response, json=data)

    await page.route("**/api/inbox/schedules", stale_source)
    await manage.click()
    await command("plan").last.click()
    await expect(dialog.locator('#im-audience')).to_contain_text('原项目已移除')
    assert not await dialog.locator('[name=project]').evaluate('(el)=>el.checkValidity()')
    await submit()
    await expect(dialog.locator('#im-form')).to_be_visible()
    await dialog.locator('[name=project]').select_option(label='示例项目')
    assert await dialog.locator('[name=project]').evaluate('(el)=>el.checkValidity()')
    await close()
    await page.unroute("**/api/inbox/schedules", stale_source)
    await manage.click()
    await command("run").click()
    await expect(dialog).to_contain_text("已发送")
    await command("toggle").click()
    await expect(command("toggle")).to_contain_text("启用")
    page.on("dialog", lambda confirm: confirm.accept())
    await command("remove").click()
    await expect(command("toggle")).to_have_count(0)
    await close()
    await op("refresh").click()
    await expect(box).to_contain_text("计划推送")
    await manage.click()
    await command("tokens").click()
    await command("issue").click()
    token = await dialog.locator("#im-token").input_value()
    assert len(token) == 43
    headers = {"X-Qitai": "1", "Authorization": "Bearer " + token}
    payload = dict(title="项目通知", content="测试主动推送")
    response = await page.request.post(f"http://localhost:{hub.port}/api/inbox/push", data=payload, headers=headers)
    assert response.status == 200
    await dialog.locator('[data-do="inbox-admin"]').first.click()
    await command("tokens").click()
    await command("revoke").click()
    await expect(command("tokens")).to_be_visible()
    response = await page.request.post(f"http://localhost:{hub.port}/api/inbox/push", data=payload, headers=headers)
    assert response.status == 401
    await close()
    await op("refresh").click()
    await expect(box).to_contain_text("项目通知")
    assert not errors, errors
    assert not remote, remote
    print("PASS message list, pagination, filters, search, archive, settings, actions, privacy, "
          "safe HTML, Markdown, digest, chart, table, attachments, 320-1360px layouts, admin, schedule, issue and revoke")


async def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[]), \
            patch("distribution.tail_status", return_value=dict(ip="", status="missing", candidate=[])):
        root = Path(tmp)
        hub = server.Hub(data=root / "hub", port=unused_port())
        await hub.start()
        try:
            await seed(hub, root)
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

