"""A single, local recording across author, guest and recipient. No production dependencies."""
import argparse
import asyncio
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

from browser_run import POINTER, Recording, SIZE, encode, server
from sharing.station import Station


async def story(rec, author, reader, station, project):
    page = rec.page
    author_url = f"http://127.0.0.1:{author.port}/"
    reader_url = f"http://127.0.0.1:{reader.port}/"

    async def click(key):
        await rec.click(f'dialog[open] [data-x="{key}"]:visible' if await page.locator("dialog[open]").count()
                        else f'[data-x="{key}"]:visible')

    async def submit():
        await rec.click('dialog[open] [type=submit]')

    rec.step("作者 · 打开独立项目库和分享中心")
    await page.goto(author_url)
    await rec.action("settings")
    await rec.click("#settings-advanced > summary")
    await rec.action("shares")
    await rec.click("[data-key=sites]")
    await click("bind")
    rec.step("用一次性绑定码连接独立分享站")
    await rec.fill('dialog [name="url"]', station.url)
    await page.locator('dialog [name="code"]').fill(station.store.invite("我的演示站"))
    await rec.click('[name="trust"]')
    await submit()
    sid = await page.locator('[data-x=station]').get_attribute("data-key")
    await rec.click("[data-key=sent]")
    rec.step("选择静态项目，填写作者和许可")
    await click("create")
    await expect(page.locator('[name=source]')).to_have_value("project")
    await page.locator('[name=project]').select_option(author.state["items"][0]["id"])
    await rec.fill('[name="author"]', "自然观察小组")
    await rec.fill('[name="license"]', "仅供学习和演示")
    await submit()
    rec.step("核对清单，选择托管、允许下载和后续更新")
    await page.locator('[name=target]').select_option(sid)
    await expect(page.locator('[name=download]')).to_be_checked()
    await rec.click('[name=follow]')
    await rec.click('[name=confirm]')
    await submit()
    url = await page.locator('#x-url').input_value()
    await rec.action("close")
    await rec.action("settings")
    await rec.click("#settings-advanced > summary")
    await rec.action("shares")
    rec.step("访客 · 从普通浏览器验证链接，无需配对")
    await page.goto(url)
    await rec.click("#login button")
    await expect(page.locator("#title")).to_have_text("城市观鸟手册")
    await asyncio.sleep(1)
    rec.step("切换到独立来源，在线体验网页")
    await rec.click("#actions .primary")
    await expect(page.get_by_text("白鹭观察记录")).to_be_visible()
    await asyncio.sleep(1)
    rec.step("接收者 · 模拟复制分享文案，打开另一套栖台自动识别")
    # Chromium's host clipboard may belong to a real user. Feed only our fixture.
    await page.add_init_script("""
      if(location.origin===%s){
        Object.defineProperty(navigator,'clipboard',{value:{readText:async()=>%s}});
        Object.defineProperty(navigator,'permissions',{value:{query:async()=>({state:'granted'})}});
      }"""%(json.dumps(reader_url.rstrip("/")),json.dumps("【栖台分享】\n"+url+"\n复制这段文字，打开栖台查看并导入保存。")))
    await page.goto(reader_url)
    await expect(page.locator('#title')).to_have_text("识别到栖台分享")
    assert not reader.sharing.reader.records
    rec.step("确认来源后才连接站点，核对清单并订阅")
    await submit()
    await rec.click("[name=subscribe]")
    await rec.fill("[name=remark]", "周末带到公园使用")
    rec.step("确认导入并保存到首页，未自动运行")
    await rec.click('dialog button[value=import]')
    await expect(page.locator("dialog")).to_contain_text("本机副本 v1")
    rec.step("打开导入的项目 · 收藏观察进度")
    await rec.action("close")
    await rec.action("home")
    async with page.expect_popup() as event:
        await rec.action("import-open")
    local = await event.value
    await expect(local.get_by_text("白鹭观察记录")).to_be_visible()
    await local.evaluate("localStorage.setItem('v1progress','bird-5')")
    await local.close()
    rec.step("作者 · 更新一个页面，保留已发布的地址")
    (project/"index.html").write_text(html(2),encoding="utf-8")
    (project/"later.txt").write_text("此文件是后来加入的，默认不勾选。","utf-8")
    await page.goto(author_url)
    await rec.action("settings")
    await rec.click("#settings-advanced > summary")
    await rec.action("shares")
    await click("manage")
    await click("update")
    await rec.fill('[name=note]',"新增苍鹭记录，保留上一版的观察卡片。")
    await submit()
    await expect(page.locator('.x-files input:checked')).to_have_count(2)
    rec.step("新文件默认不选 · 本次只上传一个变化文件")
    await rec.click('[name=confirm]')
    await submit()
    await expect(page.locator('#x-url')).to_be_visible()
    assert await page.locator('#x-url').input_value() == url
    await expect(page.locator('dialog')).to_contain_text("上传 1 个文件")
    await author.close()
    rec.step("关闭作者端 · 订阅消息到达接收者的消息中心")
    await reader.sharing.reader.poll()
    await page.goto(reader_url)
    await rec.action("inbox")
    await expect(page.locator('#content')).to_contain_text("有新版本")
    await asyncio.sleep(1)
    rec.step("保留本机改动 · 查看文件差异并另存")
    key = next(iter(reader.sharing.reader.records))
    old = reader.sharing.reader._dir(key, reader.sharing.reader.records[key]["current"])/"index.html"
    old.write_bytes(b"kept")
    await rec.action("settings")
    await rec.click("#settings-advanced > summary")
    await rec.action("shares")
    await rec.click('[data-key=received]')
    await click("record")
    await click("diff")
    await expect(page.locator("dialog")).to_contain_text("另存新副本")
    await rec.click('dialog details summary')
    await asyncio.sleep(1)
    await submit()
    await expect(page.locator("dialog")).to_contain_text("本机副本 v2")
    assert old.read_bytes() == b"kept"
    await station.close()
    rec.step("分享站也已关闭 · 从接收者的独立副本打开新版")
    # Navigate this tab to the real one-use URL so the screencast includes the new origin.
    await rec.action("close")
    await rec.action("home")
    await expect(page.locator(".import-shelf")).to_contain_text("城市观鸟手册")
    await expect(page.locator(".import-shelf")).to_contain_text("v2")
    async with page.expect_popup() as event:
        await rec.action("import-open")
    popup = await event.value
    await expect(popup.get_by_text("苍鹭观察记录")).to_be_visible()
    assert await popup.evaluate("localStorage.getItem('v1progress')") == "bird-5"
    await popup.evaluate("localStorage.setItem('progress','bird-7')")
    original_origin = await popup.evaluate("location.origin")
    await popup.close()
    await reader.sharing.reader.pool.close()
    reader.sharing.reader._records = None
    rec.step("重新读取项目库 · 验证独立本机地址和使用进度")
    target = await reader.sharing.reader.open(key, {})
    await page.goto(target["url"])
    await expect(page.get_by_text("苍鹭观察记录")).to_be_visible()
    assert await page.evaluate("location.origin") == original_origin
    assert await page.evaluate("localStorage.getItem('progress')") == "bird-7"
    await asyncio.sleep(1.5)


def html(version):
    return """<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>
        <title>城市观鸟手册</title><link rel=stylesheet href="style.css">
        <main><small>自然观察小组　/　城市观鸟手册　v%d</small>
        <h1>白鹭观察记录</h1><p>浅滩 · 07:20　沿着水面缓慢行走，停下时收拢颈部。</p>%s</main>""" % (
            version,'<h1>苍鹭观察记录</h1><p>河口 · 09:30　浅灰色的翅膀舒展开，飞向芦苇丛。</p>' if version>1 else '')


async def record(out, root):
    project = root/"project"
    project.mkdir()
    (project/"index.html").write_text(html(1),"utf-8")
    (project/"style.css").write_text("body{background:#eef4ed;font:19px/1.8 sans-serif;color:#1b433a}"
            "main{margin:10vh auto;background:white;border-radius:24px;max-width:760px;padding:48px}"
            "small{color:#056450}h1{font-size:29px;border-top:1px solid #dae7e1;padding-top:28px}","utf-8")
    author = server.Hub(root/"author",port=unused_port())
    author.lib.replace(author.lib.build(dict(name="城市观鸟手册",kind="static",path=str(project),shared=False),True))
    station = await Station(root/"station",port=0).start()
    await author.start()
    reader = server.Hub(root/"reader",port=unused_port())
    await reader.start()
    errors = []

    async def safe(route):
        parsed=urlsplit(route.request.url)
        origins = {runtime.origin for runtime in reader.sharing.reader.pool.by_key.values()
                   if runtime.runner and runtime.runner.addresses[0][0] == "127.0.0.1"}
        if parsed.scheme=="http" and (parsed.hostname=="127.0.0.1" or "http://"+parsed.netloc in origins):
            await route.continue_()
        else:
            errors.append("非回环访问")
            await route.abort()

    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch()
            ctx=await browser.new_context(viewport=SIZE,locale="zh-CN",record_video_dir=root/"film",
                    record_video_size=SIZE,service_workers="block")
            await ctx.route("**/*",safe)
            await ctx.add_init_script(POINTER)
            page=await ctx.new_page()
            page.set_default_timeout(9000)
            page.on('pageerror',lambda exc:errors.append(type(exc).__name__))
            rec=Recording(page)
            raw=Path(await page.video.path())
            try:
                await story(rec,author,reader,station,project)
                assert not errors, errors
            finally:
                await ctx.close()
                await browser.close()
                (out/"steps.json").write_text(json.dumps(rec.steps,ensure_ascii=False,indent=2),"utf-8")
                if raw.is_file():
                    duration=encode(raw,out/"sharing-desktop.mp4")
        assert duration>rec.steps[-1]["t"]
        print(f"PASS 分享中心双端录屏，共 {len(rec.steps)} 步，{duration:.1f} 秒")
    finally:
        if not author.client.closed:
            await author.close()
        await reader.close()
        await station.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    if any(out.iterdir()):
        raise SystemExit("请选择空的录屏目录。")
    with tempfile.TemporaryDirectory() as tmp, patch.object(server,"addresses",return_value=[]):
        asyncio.run(record(out, Path(tmp).resolve()))
