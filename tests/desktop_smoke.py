"""Drive the local manager on loopback. Never use the user's data or a physical phone."""
import asyncio
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import server


async def exercise(page, hub, root):
    errors = []
    page.set_default_timeout(6500)
    page.on('pageerror',lambda e:errors.append(str(e)))
    await page.goto(f"http://localhost:{hub.port}/")
    async def click(key):
        await page.locator(f'[data-do="{key}"]:visible').first.click()
    async def width():
        for w in (320, 390, 1360):
            await page.set_viewport_size({"width":w,"height":850})
            assert await page.locator('dialog').evaluate('d=>d.scrollWidth<=d.clientWidth+1'), w
    await page.evaluate("""() => {
      const t=new DataTransfer();
      t.items.add(new File(['<title>Example</title>'],'demo.html',{type:'text/html'}));
      document.body.dispatchEvent(new DragEvent('drop',{dataTransfer:t,bubbles:true,cancelable:true}));
    }""")
    assert await page.locator('#import input').evaluate("el=>el.files[0].name")=="demo.html"
    assert not hub.state["items"]
    await click("close")
    index = root/"static"/"index.html"
    index.parent.mkdir()
    index.write_text("<title>天际线</title>", "utf8")
    with patch.object(server.desktop,"pick_path",return_value=str(index.parent)) as picked:
        await click("add")
        await page.click("#smart-manual summary")
        await click("native-drop")
        await expect(page.locator("#smart-review")).to_be_visible()
        picked.assert_called_once_with("drop")
        await page.locator("#smart-review [name=name]").fill("手机预览")
        await page.click("#smart-review [type=submit]")
    await expect(page.locator('.project')).to_have_count(1)
    item = hub.state["items"][0]
    assert not item["shared"]
    await click('more')
    await click('visitor-share')
    await expect(page.locator('#visitor-create [type=submit]')).to_have_text("生成本机预览链接")
    await expect(page.locator('#visitor-network')).to_contain_text("仅这台电脑")
    await page.click('button[data-preset="1"]')
    for key,value in (("lifetime","900"),("limit","1"),("access",server.LOOP)):
        await expect(page.locator(f'#visitor-create [name={key}]')).to_have_value(value)
    await page.click('button[data-preset="2"]')
    await expect(page.locator('#visitor-create [name=limit]')).to_have_value("5")
    await expect(page.locator('#visitor-create [name=download]')).not_to_be_checked()
    await width()
    await click("close")
    assert not hub.visitors.live
    await click('connect')
    await click('share')
    await expect(page.locator("#qr")).to_be_visible()
    first = hub.invite["token"]
    await click("app-qr")
    await expect(page.locator('[data-do=app-qr]')).to_have_attribute("aria-pressed","true")
    await expect(page.locator('#key-check')).to_be_visible()
    await expect(page.locator('#apk-edition')).to_have_count(0)
    hub.mobile.universal.unlink()  # An existing app can pair without an APK.
    await click("web-qr")
    await click("app-qr")
    await expect(page.locator("#key-check")).to_be_visible()
    await expect(page.locator("#key-code")).to_have_text(hub.mobile.releases.identity_fingerprint())
    await width()
    await click("web-qr")
    await expect(page.locator('#key-check')).to_be_hidden()
    await expect(page.locator('[data-do=web-qr]')).to_have_attribute("aria-pressed","true")
    assert first==hub.invite["token"]
    async with page.expect_response("**/api/invite"):
        await click("invite")
    assert first!=hub.invite["token"]
    paired = await page.context.request.post(f"http://127.0.0.2:{hub.port}/api/pair",
            data={"code":hub.invite["code"]},headers={"X-Qitai":"1"})
    assert paired.ok
    await page.evaluate('refresh()')
    await click("close")
    await click("connect")
    await expect(page.locator('[data-do=add-device]')).to_be_visible()
    assert hub.invite is None
    await click("close")
    await click('health')
    await expect(page.locator('#health-checks')).to_be_visible()
    await expect(page.locator('#health-checks button:disabled')).to_have_count(0)
    await expect(page.locator('#health-checks > div').filter(has_text="存储空间")).to_be_visible()
    await expect(page.locator('#health-checks button').filter(has_text="配置备份")).to_be_enabled()
    await width()
    await click('history')
    await page.click('#snapshot')
    await expect(page.locator('[data-snapshot]')).to_have_count(2)
    version=await page.locator('[data-snapshot]').first.get_attribute('data-snapshot')
    await page.click('dialog header [aria-label=返回]')
    await expect(page.locator('#health-checks')).to_be_visible()
    await click('close')
    await click('more')
    await click('edit')
    await page.fill('#editor [name=name]',"改名后")
    await page.click('#editor [type=submit]')
    await expect(page.locator('.project')).to_contain_text("改名后")
    await click('settings')
    await page.click("#settings-advanced > summary")
    await click('history')
    await page.locator(f'[data-snapshot="{version}"]').click()
    await expect(page.locator('dialog')).to_contain_text("手机预览")
    await page.click('dialog header [aria-label=返回]')
    await expect(page.locator('#snapshot')).to_be_visible()
    await page.click('dialog header [aria-label=返回]')
    await expect(page.locator('#title')).to_have_text("设置")
    await page.click("#settings-advanced > summary")
    await click('history')
    await page.locator(f'[data-snapshot="{version}"]').click()
    await page.click('#restore')
    await expect(page.locator('.project')).to_contain_text("手机预览")
    assert hub.state["items"][0]["port"]==item["port"]
    assert len(hub.state["devices"])==1 and not errors, errors
    print("PASS drag, desktop access, invite reuse and replacement, device list, sharing presets, system checks, restore")


async def main():
    with tempfile.TemporaryDirectory() as work, patch.object(server, 'addresses',return_value=[
            dict(ip="127.0.0.2",label="测试回环",rank=0)]):
        root = Path(work)
        hub = server.Hub(data=root/".state",port=unused_port())
        hub.mobile.apk = root/"demo.apk"
        hub.mobile.apk.write_bytes(b"fixture")
        hub.mobile.universal = root/"universal.apk"
        hub.mobile.universal.write_bytes(b"universal")
        await hub.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await exercise(await browser.new_page(viewport={"width":1360,"height":850}),hub,root)
                finally:
                    await browser.close()
        finally:
            await hub.close()


if __name__=="__main__":
    asyncio.run(main())
