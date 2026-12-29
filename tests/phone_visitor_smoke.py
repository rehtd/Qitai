"""Desktop grants one project, paired handset issues a link, a guest uses it."""
import asyncio
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

from share_smoke import check_widths, click, server
from test_visitors import FakeTunnel, OTHER


async def exercise(browser, app):
    pc = await browser.new_page()
    phone = await browser.new_page(viewport={"width": 360, "height": 740}, is_mobile=True, has_touch=True)
    friend = await browser.new_page(viewport={"width": 390, "height": 780}, is_mobile=True)
    errors = []
    for tab in (pc, phone, friend):
        tab.set_default_timeout(6500)
        tab.on("pageerror", lambda exc: errors.append(str(exc)))
    url = f"http://127.0.0.1:{app.port}"
    mobile = f"http://{OTHER}:{app.port}"
    async def api(base, action, **data):
        response = await pc.request.post(base + "/api/" + action, data=data,
                                         headers={"Origin": base, "X-Qitai": "1"})
        assert response.ok, action
        return await response.json()

    await api(url, "share", ip=OTHER)
    invite = await api(url, "invite")
    paired = await api(mobile, "pair", code=invite["token"])
    await phone.add_init_script("localStorage.setItem('qitai.device'," + json.dumps(paired["token"]) + ")")
    await phone.goto(mobile)
    await expect(phone.locator(".project")).to_have_count(1)
    await expect(phone.locator('[data-do=sort]')).to_have_count(0)
    await click(phone, "more")
    await click(phone, "pinItem")
    await expect(phone.locator(".feature")).to_have_count(1)
    await click(phone, "more")
    await expect(phone.locator('[data-do=promote]')).to_have_count(0)
    await click(phone, "pinItem")
    await expect(phone.locator(".feature")).to_have_count(0)
    await click(phone, "settings")
    await phone.fill("#settings-search", "公网")
    await click(phone, "visitor-list")
    await expect(phone.locator("dialog .empty")).to_contain_text("分享体验链接")
    await phone.locator("dialog [data-do=home]").click()
    await click(phone, "more")
    await click(phone, "visitor-share")
    await expect(phone.locator("#visitor-wait")).to_contain_text("授权手机")
    await expect(phone.locator('[data-do=visitor-share]')).to_have_text('重新检查')
    await click(phone, "visitor-back")
    await expect(phone.locator('[data-do=visitor-share]')).to_contain_text("分享体验链接")
    await click(phone, "close")
    await pc.goto(url)
    await click(pc, "more")
    await click(pc, "visitor-share")
    await click(pc, "visitor-permissions")
    pc.on("dialog", lambda d: d.accept())
    await pc.locator("#visitor-access select").select_option("public")
    async with pc.expect_response("**/api/visitor/authorize") as response:
        await click(pc, "visitor-grant")
    assert (await response.value).ok
    await click(phone, "more")
    await click(phone, "visitor-share")
    form = phone.locator("#visitor-create")
    access = form.locator("[name=access]")
    await expect(access).to_have_value("quick")
    await check_widths(phone)
    await phone.set_viewport_size({"width": 360, "height": 740})
    await expect(form.locator("[type=submit]")).to_have_text("生成体验链接")
    await expect(form.locator("[name=download],option[value=fixed]")).to_have_count(0)
    await form.locator("[name=publicConfirmed]").check()
    await form.locator("[type=submit]").click()
    await expect(phone.locator("#visitor-url")).to_be_visible()
    assert (await phone.locator("#visitor-url").input_value()).startswith("https://temporary-")
    await click(phone, "visitor-revoke")
    await phone.locator("#visitor-change [type=submit]").click()
    await expect(phone.locator("#visitor-url")).to_have_count(0)
    await click(phone, "close")
    await click(phone, "more")
    await click(phone, "visitor-share")
    await access.select_option(OTHER)
    await form.locator("[type=submit]").click()
    link = await phone.locator("#visitor-url").input_value()
    await click(phone, "visitor-copy")
    await friend.goto(link)
    await friend.get_by_role("button", name="打开项目").click()
    await expect(friend.locator("h1")).to_have_text("朋友你好")
    await click(phone, "close")
    await click(phone, "settings")
    await click(phone, "visitor-list")
    await click(phone, "visitor-detail")
    await click(phone, "visitor-revoke")
    await phone.locator("#visitor-change [type=submit]").click()
    await expect(phone.locator("#visitor-url")).to_have_count(0)
    assert not app.visitors.live and not errors, errors


async def main():
    with tempfile.TemporaryDirectory() as temp, patch.object(server, "addresses", return_value=[
            dict(ip=OTHER, label="测试网络")]), patch("visitors.cloudflared_available", return_value=True), \
            patch("visitors.QuickTunnel", FakeTunnel):
        root = Path(temp)
        site = root / "demo"
        site.mkdir()
        (site / "index.html").write_text('<meta charset="utf-8"><h1>朋友你好</h1>', "utf8")
        app = server.Hub(data=root / "library", port=unused_port())
        app.lib.replace(app.lib.build(dict(kind="static", path=str(site), name="演示项目", shared=True), True))
        await app.start()
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                try:
                    await exercise(browser, app)
                finally:
                    await browser.close()
        finally:
            await app.close()
    print("Mobile visitor permissions, public dialog, guest entrance and revoke passed")


if __name__ == "__main__":
    asyncio.run(main())
