"""Desktop grants one project, paired handset issues a link, a guest uses it."""
import asyncio
import json
from pathlib import Path
import re
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

from share_smoke import check_widths, click, server
from test_visitors import FakeTunnel, OTHER


async def no_link(tab):
    await expect(tab.locator("#visitor-url, #visitor-qr, [data-do=visitor-copy]")).to_have_count(0)
    assert "/_qitai/#" not in await tab.locator("dialog").inner_html()


async def pending(tab, phase):
    await expect(tab.locator(".visitor-meta-wrap")).to_have_attribute("data-status", "pending")
    await expect(tab.locator("#visitor-pending")).to_have_attribute("data-phase", phase, timeout=10000)
    await expect(tab.locator("#visitor-waited")).to_contain_text(re.compile(r"\d"))
    await expect(tab.locator("#visitor-diagnostic")).to_be_visible()
    await expect(tab.locator(".visitor-meta")).to_contain_text("验证通过后开始计时")
    await expect(tab.locator("[data-do=visitor-revoke]")).to_be_visible()
    await no_link(tab)


async def revoke(tab):
    await click(tab, "visitor-revoke")
    await tab.locator("#visitor-change [type=submit]").click()
    await expect(tab.locator(".visitor-meta-wrap")).to_have_attribute("data-status", "revoked")
    await no_link(tab)


async def public_flow(pc, phone, app):
    # Keep each phase open until both independently polling views have observed it.
    start = asyncio.Event()
    retry = asyncio.Event()
    verify = asyncio.Event()
    ready = asyncio.Event()
    tunnels = []

    class ControlledTunnel(FakeTunnel):
        async def start(self):
            await asyncio.wait_for(start.wait(), 10)
            tunnels.append(self)
            return await super().start()

    async def probe(origin, challenge, on_verify):
        if not retry.is_set():
            return "dns"
        if not verify.is_set():
            return "gateway"
        on_verify()
        await ready.wait()
        return "ready"

    async def request_link():
        await click(phone, "close")
        await click(phone, "more")
        await click(phone, "visitor-share")
        form = phone.locator("#visitor-create")
        await expect(form.locator("[name=access]")).to_have_value("quick")
        await form.locator("[name=publicConfirmed]").check()
        await form.locator("[type=submit]").click()
        await pending(phone, "dns")

    with patch("visitors.QuickTunnel", ControlledTunnel), patch("visitors.probe", probe), \
            patch("visitors.RETRY_SECONDS", 0.1):
        form = phone.locator("#visitor-create")
        await form.locator("[name=publicConfirmed]").check()
        submit = form.locator("[type=submit]")
        async with phone.expect_response("**/api/visitor/phone-create") as created:
            await submit.click()
            await expect(submit).to_have_text("正在建立公网隧道…")
            await expect(phone.locator("#visitor-creating")).to_be_visible()
            await no_link(phone)
            start.set()
        response = await created.value
        assert response.ok
        first = (await response.json())["item"]
        assert first["status"] == "pending" and not first.get("url") and not first.get("origin")
        assert first["expires"] == 0 and first["duration"] == 900 and not first["count"]
        key = first["id"]
        await pending(phone, "dns")
        await check_widths(phone)
        await phone.set_viewport_size({"width": 360, "height": 740})
        await click(pc, "close")
        await click(pc, "settings")
        await pc.fill("#settings-search", "公网")
        await click(pc, "visitor-list")
        await expect(pc.locator(".visitor-list-head")).to_be_visible()
        await pc.locator(f'[data-do=visitor-detail][data-visitor="{key}"]').click()
        await pending(pc, "dns")
        retry.set()
        for tab in (phone, pc):
            await pending(tab, "retry")
            await expect(tab.locator("#visitor-diagnostic")).to_contain_text("重试")
        verify.set()
        for tab in (phone, pc):
            await pending(tab, "verify")
        ready.set()
        for tab in (phone, pc):
            await expect(tab.locator(".visitor-meta-wrap")).to_have_attribute("data-status", "active", timeout=10000)
            await expect(tab.locator("#visitor-ready")).to_contain_text("电脑已验证公网邀请页")
            help_box = tab.locator("#visitor-open-help")
            await help_box.locator("summary").click()
            await expect(help_box.locator("p").first).to_be_visible()
            await expect(help_box).to_contain_text("微信扫码")
            await expect(help_box).to_contain_text("聊天中点开原链接")
            await expect(help_box).to_contain_text("重新连接")
            await expect(help_box).to_contain_text("手机系统浏览器")
            await expect(help_box).to_contain_text("# 后的内容")
            await expect(help_box).to_contain_text("只查看邀请页不占名额")
            await help_box.locator("summary").click()
            await expect(tab.locator("#visitor-pending")).to_have_count(0)
            await expect(tab.locator("#visitor-qr")).to_be_visible()
            link = await tab.locator("#visitor-url").input_value()
            assert link.startswith("https://temporary-") and "/_qitai/#" in link
            assert link == app.visitors.public(app.visitors.shares[key])["url"]
            await click(tab, "visitor-copy")
            assert await tab.evaluate("window.copied") == link
            assert link not in await tab.evaluate("JSON.stringify([localStorage,sessionStorage])")
        await revoke(phone)
        assert not app.visitors.live and not tunnels[-1].running
        await click(pc, "visitor-detail")
        await expect(pc.locator(".visitor-meta-wrap")).to_have_attribute("data-status", "revoked")
        await no_link(pc)
        await click(pc, "close")

        # A new pending share can be cancelled without ever exposing the guest invitation.
        ready.clear()
        verify.clear()
        retry.clear()
        await request_link()
        await click(pc, "settings")
        await click(pc, "visitor-list")
        waiting = pc.locator("[data-do=visitor-detail]").filter(has_text="等待公网生效")
        await expect(waiting).to_have_count(1)
        await revoke(phone)
        await expect(waiting).to_have_count(0, timeout=10000)
        await expect(pc.locator(".visitor-list-head")).to_be_visible()
        assert not app.visitors.live and not tunnels[-1].running

        # A provider disconnect during verification must lead to a useful error, never a link.
        await request_link()
        tunnels[-1].running = False
        await expect(phone.locator(".visitor-meta-wrap")).to_have_attribute("data-status", "offline", timeout=10000)
        await expect(phone.locator(".visitor-meta-wrap")).to_contain_text("公网验证失败")
        await expect(phone.locator("#visitor-diagnostic")).to_be_visible()
        await expect(phone.locator("#visitor-diagnostic")).to_contain_text(re.compile(r"\S"))
        await expect(phone.locator("[data-do=visitor-share]")).to_be_visible()
        await no_link(phone)
        await revoke(phone)
        assert not app.visitors.live and len(tunnels) == 3


async def official_flow(tab, app, mobile, service):
    """Simulate the official control API locally. No external tunnel or credentials."""
    item = next(row for row in app.state["items"] if row["kind"] == ("service" if service else "static"))
    preview = dict(preview="sample", files=[], size=0, quick=True,
                   addresses=[dict(ip=OTHER, label="测试网络")], kind=item["kind"])
    if service:
        preview.update(target=item["config"]["target"], path="/", managed=False)
    link = "https://preview.example.invalid/_qitai/#" + "A" * 43
    created = []
    share = dict(id="d" * 24, name=item["name"], project=item["id"], mode="quick", provider="official",
                 fromPhone=mobile, verified=True, status="active", files=0, events=[], visits=0, count=0,
                 last=0, created=4102443900, expires=4102444800, url=link, size=0, kind=item["kind"],
                 download=False, target=preview.get("target"), path="/", managed=False)

    async def mock(route):
        action = route.request.url.rsplit("/", 1)[-1].removeprefix("phone-")
        if action == "preview":
            await route.fulfill(json=preview)
        elif action == "list":
            await route.fulfill(json=dict(items=[share]))
        elif action == "create":
            data = route.request.post_data_json
            created.append(data)
            share.update(singleUse=data.get("singleUse", False), protected=bool(data["password"]), limit=data["limit"])
            await route.fulfill(json=dict(item=share))
        elif action == "revoke":
            share.update(status="revoked", url="")
            await route.fulfill(json=dict(item=share))
        else:
            await route.abort()

    pattern = "**/api/visitor/" + ("phone-" if mobile else "") + "*"
    await tab.route(pattern, mock)
    form = tab.locator("#visitor-create")
    access = form.locator("[name=access]")
    confirm = form.locator("[name=publicConfirmed]")
    limit = form.locator("[name=limit]")
    lifetime = form.locator("[name=lifetime]")
    submit = form.locator("[type=submit]")

    async def open_form():
        await tab.get_by_role("button", name=item["name"] + " 的操作").click()
        await click(tab, "visitor-share")
        await expect(form).to_be_visible()

    try:
        await open_form()
        await expect(access.locator("[value=official]")).to_have_count(0)
        await click(tab, "close")
        preview["official"] = True
        if service:
            # A managed backend is never eligible, even with a stale positive flag.
            preview["managed"] = True
            await open_form()
            await expect(access.locator("[value=official],[value=quick]")).to_have_count(0)
            await click(tab, "close")
            preview["managed"] = False
        elif mobile:
            # A sole remaining public option must still require an explicit selection.
            addresses = preview["addresses"]
            preview.update(quick=False, addresses=[])
            await open_form()
            await expect(access).to_have_value("")
            await expect(submit).to_be_disabled()
            await access.select_option("official")
            await expect(submit).to_be_enabled()
            await expect(confirm).not_to_be_checked()
            await click(tab, "close")
            preview.update(quick=True, addresses=addresses)
        await open_form()
        await expect(access).to_have_value("quick" if mobile else "127.0.0.1")
        if mobile:
            await confirm.check()
        elif not service:
            await form.locator("[name=download]").check()
        await access.select_option("official")
        await expect(form.locator("#visitor-network")).to_contain_text("Cloudflare")
        if mobile:
            await check_widths(tab)
            await tab.set_viewport_size({"width": 360, "height": 740})
        await expect(confirm).not_to_be_checked()
        await expect(confirm).to_have_attribute("required", "")
        await expect(limit).to_have_value("1")
        await expect(limit).to_have_attribute("max", "10")
        await expect(lifetime).to_have_value("900")
        await expect(lifetime.locator("[value='86400']")).to_have_attribute("disabled", "")
        await submit.click()
        assert not created
        if service:
            await expect(form.locator("#service-gate")).to_be_visible()
            await expect(lifetime.locator("[value='3600']")).to_have_attribute("disabled", "")
            await confirm.check()
            await submit.click()
            assert not created
            await form.get_by_role("radio", name="独立密码").check()
            await expect(confirm).not_to_be_checked()
            await expect(form.locator("#service-mode-info")).to_contain_text("10 位访客")
        elif not mobile:
            await expect(form.locator("[name=download]")).to_be_disabled()
            await expect(form.locator("[name=download]")).not_to_be_checked()

        await access.select_option("quick")
        await expect(limit).to_have_attribute("max", "20" if mobile or service else "1000")
        await expect(lifetime.locator("[value='86400']")).not_to_have_attribute("disabled", "")
        if not mobile and not service:
            await expect(form.locator("[name=download]")).to_be_enabled()
        await confirm.check()
        await access.select_option("official")
        await expect(confirm).not_to_be_checked()
        if service:
            await form.get_by_role("radio", name="独立密码").check()
            await form.locator("[name=password]").fill("test-only-pw")
        await lifetime.select_option("custom")
        await form.locator("[name=deadline]").fill("2099-01-01T10:00")
        if service:
            await form.locator("[name=serviceConfirmed]").check()
        await confirm.check()
        await submit.click()
        await expect(tab.locator("#error")).to_contain_text("2 小时")
        assert not created
        await lifetime.select_option("7200")
        await limit.fill("11")
        assert not await limit.evaluate("el=>el.checkValidity()")
        await limit.fill("10")
        if service:
            if mobile:
                await form.get_by_role("radio", name="单人链接").check()
            await form.locator("[name=serviceConfirmed]").check()
        await confirm.check()
        await submit.click()
        await expect(tab.locator("#visitor-url")).to_have_value(link)
        assert len(created) == 1
        data = created[0]
        assert data["mode"] == "quick" and data["provider"] == "official"
        assert data["publicConfirmed"] and not data["download"] and not data["origin"]
        assert (data["ttl"], data["limit"]) == ((900, 1) if mobile and service else (7200, 10))
        if service:
            assert data["serviceConfirmed"] and data["singleUse"] == mobile
            assert data["password"] == ("" if mobile else "test-only-pw")
        await expect(tab.locator(".visitor-meta-wrap")).to_contain_text("栖台官方 HTTPS")
        await expect(tab.locator("[data-do=visitor-update],[data-do=visitor-rotate]")).to_have_count(0)
        await expect(tab.locator("#visitor-qr")).to_be_visible()
        await click(tab, "visitor-copy")
        assert await tab.evaluate("window.copied") == link
        assert link not in await tab.evaluate("JSON.stringify([localStorage,sessionStorage])")
        await click(tab, "visitor-list")
        await expect(tab.locator("[data-do=visitor-detail]")).to_contain_text("栖台官方 HTTPS")
        share.update(status="offline", url="")
        await click(tab, "visitor-detail")
        await expect(tab.locator("[data-do=visitor-resume]")).to_have_count(0)
        await expect(tab.locator("[data-do=visitor-share]")).to_be_visible()
        await no_link(tab)
        await revoke(tab)
        await click(tab, "close")
    finally:
        await tab.unroute(pattern, mock)


async def exercise(browser, app):
    pc = await browser.new_page()
    phone = await browser.new_page(viewport={"width": 360, "height": 740}, is_mobile=True, has_touch=True)
    friend = await browser.new_page(viewport={"width": 390, "height": 780}, is_mobile=True)
    errors = []

    async def loopback_only(route):
        if urlsplit(route.request.url).hostname in ("127.0.0.1", OTHER):
            await route.continue_()
        else:
            errors.append("Browser attempted a non-loopback request")
            await route.abort()

    for tab in (pc, phone, friend):
        await tab.route("**/*", loopback_only)
        await tab.add_init_script("""Object.defineProperty(navigator, 'clipboard',
            {value: {writeText: async text => {window.copied = text}}});""")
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
    await public_flow(pc, phone, app)
    await click(phone, "close")
    await click(phone, "more")
    await click(phone, "visitor-share")
    await access.select_option(OTHER)
    await form.locator("[type=submit]").click()
    link = await phone.locator("#visitor-url").input_value()
    await click(phone, "visitor-copy")
    assert await phone.evaluate("window.copied") == link
    await expect(phone.locator("#visitor-ready, #visitor-open-help")).to_have_count(0)
    # Reusing a cleaned address must give an actionable error, never a guest session.
    site = next(iter(app.visitors.live.values()))
    clean_url = link.split("#", 1)[0]
    await friend.goto(clean_url)
    await expect(friend.locator("#error")).to_contain_text("复制链接")
    await expect(friend.locator("#error")).to_contain_text("# 后的内容")
    await expect(friend.locator("#gate")).to_be_hidden()
    assert site.row["count"] == site.row["visits"] == 0
    await friend.goto(link)
    await expect(friend.locator("#gate")).to_be_visible()
    assert friend.url == clean_url
    assert site.row["count"] == site.row["visits"] == 0
    await friend.get_by_role("button", name="打开项目").click()
    await expect(friend.locator("h1")).to_have_text("朋友你好")
    assert site.row["count"] == site.row["visits"] == 1
    await click(phone, "close")
    await click(phone, "settings")
    await click(phone, "visitor-list")
    await click(phone, "visitor-detail")
    await revoke(phone)
    assert not app.visitors.live and not errors, errors

    service = dict(kind="service", name="演示端口", url=f"http://127.0.0.1:{unused_port()}", shared=True)
    app.lib.replace(app.lib.build(service, True))
    for tab in (pc, phone):
        await tab.reload()
        await expect(tab.locator(".project")).to_have_count(2)
        for backend in (False, True):
            await official_flow(tab, app, tab is phone, backend)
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
    print("PASS phone permissions, pending DNS/HTTPS, desktop and phone copy, failure, revoke, private guest and official HTTPS controls")


if __name__ == "__main__":
    asyncio.run(main())
