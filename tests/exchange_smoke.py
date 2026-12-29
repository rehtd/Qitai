"""Browser acceptance across two isolated libraries, a station and an unpaired phone."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
import zipfile

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from sharing.station import Station


async def widths(page):
    for width in (320, 390, 768, 1280):
        await page.set_viewport_size(dict(width=width, height=760))
        assert await page.evaluate("""()=>{
            const box=document.querySelector('dialog[open]');
            return document.body.scrollWidth<=innerWidth+1 && (!box||box.scrollWidth<=box.clientWidth+1)
        }"""), width


async def click(page, action):
    await page.locator(f'[data-x="{action}"]:visible').last.click()


async def submit(page):
    await page.locator('dialog form button[type=submit]').click()


async def fill(page, key, value):
    await page.locator(f'dialog [name="{key}"]').fill(value)


async def checked(page, key):
    await page.locator(f'dialog [name="{key}"]').check()


async def open_center(page, app):
    await page.goto(f"http://127.0.0.1:{app.port}/")
    await page.locator('[data-do=settings]:visible').first.click()
    await page.click("#settings-advanced > summary")
    await page.locator('dialog [data-do=shares]').click()
    await expect(page.locator(".x-home")).to_be_visible()
    await page.locator('.x-home [data-do=visitor-list]').click()
    await expect(page.locator('dialog .visitor-list-head')).to_be_visible()
    await page.locator('dialog header [data-do=shares]').click()
    await expect(page.locator('dialog')).not_to_be_visible()
    await expect(page.locator('.x-home')).to_be_visible()


async def send(owner, sid):
    await owner.locator('[name=target]').select_option(sid)
    await checked(owner, 'follow')
    await checked(owner, 'download')
    await checked(owner, 'confirm')
    await submit(owner)
    await expect(owner.locator('#x-url')).to_be_visible()
    # Loopback links would point to a visitor's own device, so never offer a QR code.
    await expect(owner.locator('#x-qr')).to_have_count(0)
    await expect(owner.locator('.x-warn')).to_contain_text('仅本机预览')
    return await owner.locator('#x-url').input_value()


async def close(page):
    await page.locator('dialog [data-do=close]').click()
    await expect(page.locator('dialog')).not_to_be_visible()


async def clipboard_test(browser, hub, source):
    """Use a deterministic clipboard at the browser API boundary, never the host's real one."""
    ctx = await browser.new_context(viewport=dict(width=1280, height=820))
    page = await ctx.new_page()
    page.set_default_timeout(7000)
    errors, requests = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('request', lambda req: requests.append((req.url, req.post_data or "")))
    await page.add_init_script("""
        window.fake={text:'',state:'denied',reads:0};
        Object.defineProperty(navigator,'clipboard',{value:{readText:async()=>{
          fake.reads++;if(fake.state==='denied')throw new DOMException('blocked');return fake.text;
        }}});
        Object.defineProperty(navigator,'permissions',{value:{query:async()=>({state:fake.state})}});
    """)
    async def focus(text, state='granted'):
        await page.evaluate("""([text,state])=>{
            fake.text=text;fake.state=state;window.dispatchEvent(new Event('focus'));
        }""", [text,state])
        await page.wait_for_timeout(420)
    async def quiet(text, state='granted'):
        await focus(text, state)
        assert not await page.locator('dialog').is_visible()
    try:
        await page.goto(f'http://127.0.0.1:{hub.port}/')
        await expect(page.locator('.toolbar [data-do=import-link]')).to_have_count(0)
        await quiet(source,'denied')
        assert await page.evaluate('fake.reads') == 0
        await page.locator('[data-do=settings]:visible').first.click()
        await page.click("#settings-advanced > summary")
        await page.locator('dialog [data-do=import-link]').click()
        await expect(page.locator('#x-source')).to_contain_text('粘贴')
        await close(page)
        for text in ['ordinary clipboard 537849', source.split('#')[0], source+'X', 'https://example.net/?url='+source,
                     source+' '+source.replace('127.0.0.1','10.23.23.21'), source.replace('127.0.0.1','8.8.8.8'),
                     'z'*4097+' '+source, source.replace('/s/','/api/'), source.replace('127.0.0.1','127.00.0.1')]:
            await quiet(text)
        await page.locator('#search').focus()
        await quiet(source)
        await page.locator('#search').blur()
        await focus('【栖台分享】\n'+source+'\n复制这段文字，打开栖台查看并导入保存。')
        await expect(page.locator('#title')).to_have_text('识别到栖台分享')
        await expect(page.locator('dialog')).to_contain_text(source.split('/s/')[0])
        assert source.split('#')[1] not in await page.locator('dialog').inner_text()
        assert not hub.sharing.reader.records
        await widths(page)
        await click(page,'cancel')
        await quiet(source)
        persisted = await page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        assert all(x not in persisted for x in [source.split('#')[1],'537849'])
        assert all(source.split('#')[1] not in body and '537849' not in body for _,body in requests)
        assert not any(u.startswith(source.split('/s/')[0]+'/') for u,_ in requests)
        await page.locator('[data-do=settings]:visible').first.click()
        await page.click("#settings-advanced > summary")
        await page.locator('[data-do=share-clipboard]').click()
        await page.locator('[name=automatic]').uncheck()
        await submit(page)
        count=await page.evaluate("fake.reads")
        await quiet(source.replace('127.0.0.1','10.23.23.21'))
        assert await page.evaluate("fake.reads")==count
        await page.evaluate("url=>fake.text=url",source)
        await page.locator('[data-do=settings]:visible').first.click()
        await page.click("#settings-advanced > summary")
        await page.locator('dialog [data-do=import-link]').click()
        await expect(page.locator('#title')).to_have_text('识别到栖台分享')
        await submit(page)
        await expect(page.locator('dialog button[value=import]')).to_be_visible()
        await widths(page)
        await page.locator('dialog button[value=import]').click()
        await expect(page.locator('dialog')).to_contain_text('本机副本 v1')
        await close(page)
        await expect(page.locator('.import-shelf .project')).to_have_count(1)
        await page.locator('[data-do=settings]:visible').first.click()
        await page.click("#settings-advanced > summary")
        await page.locator('dialog [data-do=import-link]').click()
        await submit(page)
        await expect(page.locator('[data-x=existing]')).to_be_visible()
        await expect(page.locator('[value=import]')).to_have_count(0)
        await click(page,'existing')
        await expect(page.locator('dialog')).to_contain_text('本机副本 v1')
        assert len(next(iter(hub.sharing.reader.records.values()))['copies'])==1
        assert not errors,errors
        print("PASS opt-out, permission denial, wrapped links, mixed links, focus, duplicate prompt, consent and first import",flush=True)
    finally:
        await ctx.close()


async def test(browser, root, make_hub, station):
    errors = []
    owner, reader = [await browser.new_page(viewport=dict(width=1280, height=820)) for _ in range(2)]
    guest = await browser.new_page(viewport=dict(width=360, height=780), is_mobile=True)
    for page in (owner, reader, guest):
        page.set_default_timeout(9000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
    project = root/"atlas"
    project.mkdir()
    (project/"index.html").write_text('<!doctype html><meta charset=utf-8><h1>地图</h1><script src="main.js"></script>', "utf-8")
    js = project/"main.js"
    js.write_text('document.title="图鉴一";', "utf-8")
    (project/".env").write_text("HIDDEN=1")
    (project/"private.json").write_text("{}")
    a = await make_hub("author", project=project)
    b = await make_hub("reader")
    await open_center(owner, a)
    await open_center(reader, b)
    await widths(owner)
    await expect(owner.locator('[data-x=create]')).to_contain_text("分享项目副本")
    await expect(owner.locator('.x-intro')).to_contain_text("临时体验")
    # The receive dialog identifies browser-only guest links locally.
    await click(reader, "receive")
    await fill(reader, 'url', 'https://example.invalid/_qitai/#example')
    await expect(reader.locator('#x-source')).to_contain_text('请在浏览器打开')
    await submit(reader)
    await expect(reader.locator('#error')).to_contain_text('请在浏览器打开')
    assert not b.sharing.reader.records
    await close(reader)
    await click(reader, 'create')
    await expect(reader.locator('[name=source] option[value=project]')).to_have_count(0)
    clear=reader.locator('[data-x=clear]')
    await expect(clear).to_be_disabled()
    await expect(clear).to_be_hidden()
    await reader.locator('#x-files').set_input_files(dict(name='demo.txt', mimeType='text/plain', buffer=b'demo'))
    await expect(clear).to_be_enabled()
    await clear.click()
    await expect(clear).to_be_hidden()
    await expect(reader.locator('#x-chosen')).to_contain_text("拖到这里")
    await close(reader)
    # No private addresses or bound stations. Preview is still possible.
    await click(owner, 'create')
    await owner.locator('[name=project]').select_option(a.state["items"][0]["id"])
    await fill(owner, "author", "隔离测试")
    await submit(owner)
    await expect(owner.locator('#x-where')).to_contain_text('没有可用的发布位置')
    await expect(owner.locator('#x-review [type=submit]')).to_be_disabled()
    await expect(owner.locator('[data-x=preview]')).to_be_enabled()
    await close(owner)
    await owner.locator('[data-key=sites]').click()
    await click(owner, "bind")
    await fill(owner, "url", station.url)
    await fill(owner, "code", station.store.invite("独立分享站"))
    await checked(owner, "trust")
    await submit(owner)
    await expect(owner.locator('[data-x=station]')).to_be_visible()
    sid = await owner.locator('[data-x=station]').get_attribute('data-key')

    # Ordinary multi-file transfer. The browser-selected hidden file never leaves the computer.
    await click(owner, "create")
    await owner.locator('#x-files').set_input_files([
        dict(name='说明.txt', mimeType='text/plain', buffer='这是说明'.encode()),
        dict(name='更多.html', mimeType='text/html', buffer=b'<script>throw 1</script>'),
        dict(name='.env', mimeType='text/plain', buffer=b'EXAMPLE=1'),
        dict(name='排除.txt', mimeType='text/plain', buffer=b'excluded')])
    await fill(owner, "title", "阅读材料")
    await fill(owner, "author", "独立作者")
    await widths(owner)
    await submit(owner)
    await expect(owner.locator('.x-files .check')).to_have_count(3)
    await owner.locator('#x-filter').fill('排除')
    await expect(owner.locator('.x-files .check:visible')).to_have_count(1)
    await click(owner, 'none')
    await owner.locator('#x-filter').fill('')
    await expect(owner.locator('#x-total')).to_contain_text('已选 2 项')
    await fill(owner, "password", "test-passphrase")
    await widths(owner)
    url = await send(owner, sid)
    await guest.goto(url)
    await expect(guest.locator('#login')).to_be_visible()
    assert "#" not in guest.url
    await guest.locator('#password').fill('incorrect')
    await guest.locator('#login button').click()
    await expect(guest.locator('#notice')).to_contain_text('密码')
    await guest.locator('#password').fill("test-passphrase")
    await guest.locator('#login button').click()
    await expect(guest.locator('#title')).to_have_text("阅读材料")
    await expect(guest.locator('#list li')).to_have_count(2)
    await guest.get_by_text('预览', exact=True).click()
    await expect(guest.locator('#media pre')).to_have_text('这是说明')
    await guest.locator('#close').click()
    async with guest.expect_download() as event:
        await guest.get_by_text("打包下载 ZIP").click()
    dl = await event.value
    with zipfile.ZipFile(await dl.path()) as package:
        assert package.testzip() is None and set(package.namelist()) == {"说明.txt", "更多.html"}
    assert await guest.evaluate('document.body.scrollWidth<=innerWidth')
    guest.once('dialog', lambda d: asyncio.create_task(d.accept()))
    await guest.locator('#report').click()
    await expect(guest.locator('#report')).to_have_text('已提交复核')
    await click(owner, 'manage')
    await click(owner, 'history')
    await expect(owner.locator('dialog')).to_contain_text('管理员复核')
    await click(owner, 'back')
    await click(owner, 'renew')
    await owner.locator('dialog [name=ttl]').select_option('0')
    await submit(owner)
    await expect(owner.locator('.x-detail')).to_contain_text('长期有效')
    owner.on('dialog', lambda d: asyncio.create_task(d.accept()))
    await click(owner, 'rotate')
    updated = await owner.locator('#x-url').input_value()
    assert updated != url
    await guest.reload()
    await expect(guest.locator('#help')).to_be_visible()
    await click(owner, 'manage')
    await click(owner, 'revoke')
    await expect(owner.locator('.x-tag').first).to_contain_text('已撤销')
    await click(owner, 'manage')
    await click(owner, 'delete')
    await expect(owner.locator('[data-x=manage]')).to_have_count(0)
    print("PASS selected upload, private names, password, preview, ZIP, report, lifetime, rotation, revocation and deletion", flush=True)

    # Publish a web version, opt into updates and save it without executing its entry.
    await owner.locator('[data-do=home]:visible').first.click()
    await owner.locator('[data-do=more]:visible').first.click()
    await owner.locator('#copy-tools summary').click()
    await owner.locator('[data-do=publish-snapshot]').click()
    await fill(owner, 'author', '开源测试')
    await submit(owner)
    await expect(owner.locator('.x-files .check')).to_have_count(2)
    async with owner.expect_popup() as event:
        await click(owner, 'preview')
    preview = await event.value
    await expect(preview).to_have_title('图鉴一')
    assert await preview.evaluate("location.origin") not in (station.url, await owner.evaluate("location.origin"))
    await preview.close()
    assert not a.sharing.author.works
    weburl = await send(owner, sid)
    await clipboard_test(browser, await make_hub('clipboard'), weburl)
    assert not a.sharing.author.previews.by_key
    await click(reader, "receive")
    await fill(reader, 'url', weburl)
    await submit(reader)
    await expect(reader.locator('#x-remember')).to_contain_text("收藏只保存链接")
    await checked(reader, 'subscribe')
    await fill(reader, 'remark', '我的收藏')
    await reader.get_by_role('button', name='收藏链接', exact=True).click()
    await expect(reader.locator('dialog')).to_contain_text('我的收藏')
    await expect(reader.locator('#toast')).to_contain_text('尚未下载副本')
    await click(reader, 'subscribe')
    await expect(reader.locator('#toast')).to_contain_text('已取消订阅')
    await click(reader, 'subscribe')
    await expect(reader.locator('#toast')).to_contain_text('已订阅新版提醒')
    await click(reader, 'diff')
    await widths(reader)
    await submit(reader)
    await expect(reader.locator('dialog')).to_contain_text('本机副本 v1')
    assert not b.sharing.reader.pool.by_key
    await click(owner, 'manage')
    await click(owner, 'update')
    js.write_text('document.title="图鉴二";', "utf-8")
    (project/'new.txt').write_text('not automatically included')
    await fill(owner, 'note', '数据更新')
    await submit(owner)
    await expect(owner.locator('.x-files .check')).to_have_count(3)
    await expect(owner.locator('.x-files input:checked')).to_have_count(2)
    await checked(owner, 'confirm')
    await submit(owner)
    await expect(owner.locator('#x-url')).to_be_visible()
    assert await owner.locator('#x-url').input_value() == weburl
    await expect(owner.locator('dialog')).to_contain_text('上传 1 个文件')
    await owner.close()
    await a.close()
    await guest.goto(weburl)
    await guest.locator('#login button').click()
    await expect(guest.locator('#kind')).to_contain_text('v2')
    await guest.get_by_text('在线体验').click()
    await expect(guest).to_have_title('图鉴二')
    assert await guest.evaluate("location.origin") != station.url
    print("PASS newly added files excluded, incremental publication, author offline, isolated script execution", flush=True)

    await b.sharing.reader.poll()
    await b.sharing.reader.poll()
    assert (await b.inbox.list())['total'] == 1
    key, rec = next(iter(b.sharing.reader.records.items()))
    edited = b.sharing.reader._dir(key, rec['current'])/'main.js'
    edited.write_bytes(b"local edits")
    await click(reader, 'diff')
    await expect(reader.locator('dialog')).to_contain_text('另存新副本')
    await expect(reader.locator('.x-paths').first).to_contain_text('main.js')
    await submit(reader)
    await expect(reader.locator('dialog')).to_contain_text('本机副本 v2')
    await expect(reader.locator('#toast')).to_contain_text('下载 1 个文件')
    assert edited.read_bytes() == b'local edits'
    await station.close()
    await reader.reload()
    await expect(reader.locator('.import-shelf')).to_contain_text('图鉴')
    await widths(reader)
    await reader.locator('#search').fill("开源测试")
    await expect(reader.locator('.import-shelf .project')).to_have_count(1)
    await reader.locator('#search').fill("不会匹配此项目")
    await expect(reader.locator('.import-shelf .project')).to_have_count(0)
    await reader.locator('#search').fill("")
    async with reader.expect_popup() as event:
        await reader.locator('[data-do=import-open]').click()
    home_copy = await event.value
    await expect(home_copy).to_have_title('图鉴二')
    await home_copy.close()
    await reader.locator('[data-do=import-detail]').click()
    await expect(reader.locator('dialog')).to_contain_text('本机副本 v2')
    await close(reader)
    await reader.locator('[data-do=settings]:visible').first.click()
    await reader.click("#settings-advanced > summary")
    await reader.locator('dialog [data-do=shares]').click()
    await reader.locator('[data-key=received]').click()
    await click(reader, 'record')
    async with reader.expect_popup() as event:
        await click(reader, "offline")
    local = await event.value
    await expect(local).to_have_title('图鉴二')
    await local.close()
    assert not errors, errors
    print("PASS subscription deduplication, local changes retained, verified offline browser copy and responsive layouts")


async def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[]):
        root = Path(tmp).resolve()
        station = await Station(root/"station", port=0).start()
        hubs = []

        async def make_hub(name, project=None):
            hub = server.Hub(root/name, port=unused_port())
            if project:
                hub.lib.replace(hub.lib.build(dict(kind="static", path=str(project), name="图鉴", shared=False), True))
            await hub.start()
            hubs.append(hub)
            return hub

        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await test(browser, root, make_hub, station)
                finally:
                    await browser.close()
        finally:
            for hub in hubs:
                if hub.client and not hub.client.closed:
                    await hub.close()
            await station.close()


if __name__ == "__main__":
    asyncio.run(main())
