"""Exercise desktop guest-link controls and a visitor in separate, isolated Chromium sessions."""
import asyncio
from pathlib import Path
import sys
import tempfile
import zipfile
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server


async def click(page, action):
    await page.locator(f'[data-do="{action}"]:visible').first.click()


async def check_widths(page):
    for w, h in ((320, 630), (375, 710), (764, 650), (1280, 820)):
        await page.set_viewport_size({"width": w, "height": h})
        assert await page.evaluate("""() => {
            const modal=document.querySelector('dialog[open]');
            return document.body.scrollWidth<=innerWidth+1 &&
                modal && modal.scrollWidth<=modal.clientWidth+1;
        }"""), w


async def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[]):
        base = Path(tmp)
        site = base / "demo"
        site.mkdir()
        (site / "index.html").write_text(
            '<!doctype html><meta charset="utf-8"><title>小站</title>'
            '<link rel="stylesheet" href="style.css"><h1>仅分享这一页</h1>', "utf-8")
        (site / "style.css").write_bytes(b"h1{color:teal}")
        (site / "qitai.json").write_text("{}", "utf-8")
        (site / ".env").write_text("ONLY_A_TEST_FIXTURE=1", "utf-8")
        (site / "credentials.json").write_text("{}", "utf-8")
        app = server.Hub(data=base / "library", port=unused_port())
        for data in (
            dict(kind="static", path=str(site), name="我的示例 <demo>", shared=False),
            dict(kind="link", url="https://example.invalid/", name="外部站点"),
            dict(kind="service", url=f"http://127.0.0.1:{unused_port()}", name="本机服务",
                 script=str(ROOT / "tests/guest_backend.py"), runtime="python", trusted=True),
        ):
            app.lib.replace(app.lib.build(data, True))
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


async def exercise(browser, app):
    url = f"http://127.0.0.1:{app.port}/"
    errors = []
    owner = await browser.new_page(viewport={"width": 1280, "height": 820})
    visitor = await browser.new_page(viewport={"width": 375, "height": 812}, is_mobile=True)
    for tab in (owner, visitor):
        tab.set_default_timeout(5500)
        tab.on("pageerror", lambda exc: errors.append(str(exc)))

    # Exercise owner controls without ever opening a tunnel or binding a LAN address.
    captured = []
    now = 4102444800
    project = app.state["items"][0]["id"]
    guest_url = "https://example.invalid/_qitai/#" + "ab" * 32
    row = dict(id="b" * 16, project=project, name="我的示例 <demo>", mode="quick",
               ip="127.0.0.1", port=19190, url=guest_url, origin="https://example.invalid",
               created=now-600, expires=now, last=0, count=0, visits=0, limit=0, download=False,
               protected=False, status="active", events=[], files=1, size=42)

    async def mocked(route):
        action = route.request.url.rsplit("/", 1)[-1]
        data = route.request.post_data_json
        if action == "preview":
            reply = dict(preview="temporary", files=[dict(path="untrusted <i>name</i>.txt", size=42)],
                         size=42, quick=True, addresses=[dict(ip="127.0.0.1", label="电脑"),
                                                        dict(ip="100.70.60.50", label="Tailscale")])
        elif action == "list":
            reply = dict(items=[row])
        else:
            captured.append((action, data))
            if action == "create" and data["mode"] == "fixed":
                await route.fulfill(status=400, json={"error": "模拟域名不可用"})
                return
            if action in ("resume", "rotate"):
                row.update(status="active", url=guest_url)
            reply = dict(item=row)
        await route.fulfill(json=reply)

    await owner.route("**/api/visitor/*", mocked)
    await owner.goto(url)
    await owner.get_by_role("button", name="我的示例 <demo> 的操作").click()
    await click(owner, "visitor-share")
    form = owner.locator("#visitor-create")
    await expect(form).to_be_visible()
    await form.locator("summary").click()
    await expect(form.locator(".visitor-files li")).to_contain_text("<i>name</i>")
    await expect(form.locator(".visitor-files i")).to_have_count(0)
    await check_widths(owner)
    await form.locator("[name=lifetime]").select_option("0")
    await form.locator("[name=access]").select_option("quick")
    await expect(form.locator("[name=lifetime]")).to_have_value("3600")
    await expect(form.locator("[name=lifetime] option[value='0']")).to_have_attribute("disabled", "")
    await expect(form.locator("[name=lifetime] option[value='604800']")).to_have_attribute("disabled", "")
    await form.locator("[type=submit]").click()
    assert not captured
    public = form.locator("[name=publicConfirmed]")
    await public.check()
    await form.locator("[name=access]").select_option("fixed")
    await expect(public).not_to_be_checked()
    await public.check()
    await form.locator("[name=origin]").fill("https://demo.example.invalid")
    await expect(public).not_to_be_checked()
    await public.check()
    await form.locator("[type=submit]").click()
    await expect(owner.locator("#error")).to_contain_text("模拟域名不可用")
    assert captured[-1][1]["publicConfirmed"] and captured[-1][1]["origin"] == "https://demo.example.invalid"
    await form.locator("[name=access]").select_option("quick")
    await public.check()
    await form.locator("[type=submit]").click()
    await expect(owner.locator("#visitor-url")).to_have_value(guest_url)
    await expect(owner.locator("#visitor-qr")).to_be_visible()
    assert await owner.locator("#visitor-qr").evaluate("canvas=>canvas.width>0 && canvas.height===canvas.width")
    assert captured[-1][1]["mode"] == "quick" and captured[-1][1]["publicConfirmed"]
    assert not captured[-1][1]["origin"]
    try:
        import cv2
        import numpy as np
    except ImportError:
        pass
    else:
        png = await owner.locator("#visitor-qr").screenshot()
        raster = cv2.imdecode(np.frombuffer(png, dtype=np.uint8), 0)
        assert cv2.QRCodeDetector().detectAndDecode(raster)[0] == guest_url
    await check_widths(owner)
    await click(owner, "visitor-rotate")
    before = len(captured)
    await owner.locator("#visitor-change [type=submit]").click()
    assert len(captured) == before
    await owner.locator("[name=publicConfirmed]").check()
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(owner.locator("#visitor-url")).to_be_visible()
    assert captured[-1] == ("rotate", {"id": row["id"], "publicConfirmed": True})
    row.update(status="offline", url="")
    await click(owner, "visitor-detail")
    await click(owner, "visitor-resume")
    await expect(owner.locator("[name=publicConfirmed]")).not_to_be_checked()
    await owner.locator("[name=publicConfirmed]").check()
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(owner.locator("#visitor-url")).to_be_visible()
    assert captured[-1] == ("resume", {"id": row["id"], "publicConfirmed": True})
    row.update(mode="fixed", status="active", expires=0)
    await click(owner, "visitor-detail")
    await expect(owner.locator(".visitor-qr")).to_contain_text("127.0.0.1:19190")
    await click(owner, "visitor-revoke")
    await expect(owner.locator("#visitor-change")).to_contain_text("移除该域名的外部转发")
    row.update(status="expired", expires=100, url="")
    await click(owner, "visitor-return")
    await expect(owner.locator("#visitor-url")).to_have_count(0)
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("已过期")
    await owner.unroute("**/api/visitor/*", mocked)
    await click(owner, "close")
    await owner.get_by_role("button", name="外部站点 的操作").click()
    await expect(owner.locator('[data-do="visitor-share"]')).to_have_count(0)
    await click(owner, "close")
    await owner.get_by_role("button", name="我的示例 <demo> 的操作").click()
    await click(owner, "visitor-share")
    await expect(form).to_be_visible()
    await form.locator("summary").click()
    await expect(form.locator(".visitor-files li span")).to_have_text(["index.html", "style.css"])
    await expect(form.locator("[name=access]")).to_have_value("127.0.0.1")
    await form.locator("[name=lifetime]").select_option("custom")
    await form.locator("[name=deadline]").fill("2001-01-01T10:00")
    await form.locator("[type=submit]").click()
    await expect(owner.locator("#error")).to_contain_text("1 分钟")
    await form.locator("[name=lifetime]").select_option("900")
    password = "sample-code"
    await form.locator("[name=password]").fill(password)
    await form.locator("[name=limit]").fill("1")
    await form.locator("[name=download]").check()
    await form.locator("[type=submit]").click()
    link = owner.locator("#visitor-url")
    await expect(link).to_be_visible()
    access_url = await link.input_value()
    assert urlsplit(access_url).hostname == "127.0.0.1" and urlsplit(access_url).port != app.port
    assert urlsplit(access_url).fragment and password not in access_url
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("仅限这台电脑")
    await owner.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=url)
    await click(owner, "visitor-copy")
    await expect(owner.locator("#toast")).to_contain_text("已复制")
    assert await owner.evaluate("navigator.clipboard.readText()") == access_url
    assert not app.state["devices"] and not app.state["address"]
    await visitor.goto(access_url)
    gate = visitor.locator("#gate")
    await expect(gate).to_be_visible()
    await expect(visitor.locator("body")).not_to_contain_text("外部站点")
    assert "#" not in visitor.url
    await gate.locator("[name=password]").fill("wrong-test")
    await gate.get_by_role("button", name="打开项目").click()
    await expect(visitor.locator("#error")).to_be_visible()
    await gate.locator("[name=password]").fill(password)
    async with visitor.expect_download() as event:
        await gate.get_by_role("button", name="下载 ZIP").click()
    outgoing = await event.value
    with zipfile.ZipFile(await outgoing.path()) as archive:
        assert sorted(archive.namelist()) == ["index.html", "style.css"]
    await visitor.goto("about:blank")
    await visitor.goto(access_url)
    await gate.locator("[name=password]").fill(password)
    await gate.get_by_role("button", name="打开项目").click()
    await expect(visitor.locator("h1")).to_have_text("仅分享这一页")
    await expect(visitor.locator("h1")).to_have_css("color", "rgb(0, 128, 128)")
    assert urlsplit(visitor.url).path == "/"

    # A new browser consumes a separate seat. It must not displace the first visitor.
    second = await browser.new_page()
    second.set_default_timeout(5000)
    await second.goto(access_url)
    await second.locator("#gate [name=password]").fill(password)
    await second.get_by_role("button", name="打开项目").click()
    await expect(second.locator("#error")).to_be_visible()
    await visitor.reload()
    await expect(visitor.locator("h1")).to_have_text("仅分享这一页")

    await click(owner, "close")
    await click(owner, "settings")
    await click(owner, "visitor-list")
    await expect(owner.locator('[data-do="visitor-detail"]')).to_have_count(1)
    await click(owner, "visitor-detail")
    await expect(owner.locator(".visitor-meta")).to_contain_text("1 / 1 位访客")
    await owner.locator(".visitor-meta-wrap summary").click()
    await expect(owner.locator(".visitor-events")).to_contain_text("新访客")
    await click(owner, "visitor-update")
    await owner.locator("[name=lifetime]").select_option("0")
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(owner.locator(".visitor-meta")).to_contain_text("长期有效")
    await click(owner, "visitor-rotate")
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(link).to_be_visible()
    replacement = await link.input_value()
    assert replacement != access_url
    result = await visitor.request.get(visitor.url)
    assert result.status in (401, 403, 404, 410) or "仅分享这一页" not in await result.text()
    # Opening the new URL from the old invitation changes only the hash.
    await second.goto(replacement)
    await second.wait_for_url(replacement.split("#")[0])
    await second.locator("#gate [name=password]").fill(password)
    await second.get_by_role("button", name="打开项目").click()
    await expect(second.locator("h1")).to_have_text("仅分享这一页")
    await click(owner, "visitor-revoke")
    await click(owner, "visitor-return")
    await expect(link).to_have_value(replacement)
    await click(owner, "visitor-revoke")
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(link).to_have_count(0)
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("已撤销")
    await expect(owner.locator('[data-do="visitor-share"]')).to_have_count(1)
    # A service share needs explicit consent and a strong password. The browser
    # reaches a real, disposable backend on a new port via HTTP and WebSocket.
    await click(owner, "close")
    await owner.goto(url)
    await owner.get_by_role("button", name="本机服务 的操作").click()
    await click(owner, "visitor-share")
    await expect(form).to_be_visible()
    await expect(form.locator("[name=access] option")).to_have_count(1)
    await expect(form.locator("[name=download]")).to_have_count(0)
    await expect(form.locator("[name=password]")).to_have_attribute("required", "")
    await expect(form).to_contain_text("全部接口")
    await check_widths(owner)
    await form.locator("[name=path]").fill("/demo/")
    await form.locator("[name=password]").fill("test-visitor")
    await form.locator("[type=submit]").click()
    await expect(form).to_be_visible()
    assert not app.processes.children
    await form.locator("[name=serviceConfirmed]").check()
    await form.locator("[type=submit]").click()
    await expect(link).to_be_visible()
    service_url = await link.input_value()
    await visitor.goto(service_url)
    await expect(gate).to_be_visible()
    await expect(gate.locator("#download")).not_to_be_visible()
    await gate.locator("[name=password]").fill("test-visitor")
    await gate.get_by_role("button", name="打开项目").click()
    await expect(visitor.locator("#api")).to_have_text("接口就绪")
    await expect(visitor.locator("#ws")).to_have_text("消息就绪")
    assert urlsplit(visitor.url).path == "/demo/"
    service_id = next(it["id"] for it in app.state["items"] if it["kind"] == "service")
    await app.visitors.pause(service_id)
    await click(owner, "visitor-detail")
    await click(owner, "visitor-resume")
    await expect(owner.locator("[name=serviceConfirmed]")).not_to_be_checked()
    await owner.locator("[name=serviceConfirmed]").check()
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(link).to_be_visible()
    assert await link.input_value() != service_url
    await click(owner, "visitor-revoke")
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("已撤销")
    assert app.processes.owned(service_id)
    await public_service(owner, app)
    assert not errors, errors
    assert not app.state["address"] and not app.state["devices"]
    assert all(not row["shared"] for row in app.state["items"] if row["kind"] == "static")
    print("PASS guest links, public consent, QR, clipboard, password, ZIP, visitor limit, renewal, rotation, revocation, HTTP, WebSocket, resumption")


async def public_service(owner, app):
    """Mock the visitor API on loopback. No Cloudflare connection or system clipboard."""
    port = unused_port()
    item = app.lib.build(dict(kind="service", name="独立展示端口", url=f"http://127.0.0.1:{port}"), True)
    app.lib.replace(item)
    preview = dict(files=[], size=0, preview="preview", kind="service", target=port, path="/",
                   addresses=[dict(ip="100.70.60.50", label="Tailscale")], managed=False,
                   quick=True, quickReason="请检查监听地址 <i>仅示例</i>")
    row = dict(id="c" * 16, project=item["id"], name=item["name"], kind="service", mode="quick",
               ip="127.0.0.1", target=port, path="/", managed=False, created=4102443900, expires=4102444800,
               last=0, count=0, visits=0, limit=1, download=False, events=[], files=0, size=0)
    captured = []

    async def mock(route):
        op = route.request.url.rsplit("/", 1)[-1]
        if op == "preview":
            await route.fulfill(json=preview)
        elif op == "list":
            await route.fulfill(json={"items": [row]})
        else:
            data = route.request.post_data_json
            captured.append((op, data))
            if op == "create":
                row.update(protected=bool(data["password"]), singleUse=data["singleUse"], limit=data["limit"])
            if op == "revoke":
                row.update(status="revoked", url="")
            else:
                row.update(status="active", url=f"https://demo.invalid/_qitai/#demo{len(captured)}")
            await route.fulfill(json=dict(item=row))

    await owner.route("**/api/visitor/*", mock)
    await owner.goto(f"http://127.0.0.1:{app.port}/")
    await owner.evaluate("""() => Object.defineProperty(navigator, 'clipboard',
        {value: {writeText: async s => {window.copied = s}}})""")
    form = owner.locator("#visitor-create")
    access = form.locator("[name=access]")
    password = form.locator("[name=password]")
    limit = form.locator("[name=limit]")
    lifetime = form.locator("[name=lifetime]")
    single = form.get_by_role("radio", name="单人链接")
    protected = form.get_by_role("radio", name="独立密码")
    public = form.locator("[name=publicConfirmed]")
    service = form.locator("[name=serviceConfirmed]")
    submit = form.locator("[type=submit]")
    url = owner.locator("#visitor-url")

    async def open_form():
        await owner.get_by_role("button", name="独立展示端口 的操作").click()
        await click(owner, "visitor-share")
        await expect(access).to_have_value("127.0.0.1")
        await expect(password).to_have_attribute("required", "")
        await expect(access.locator("[value=fixed]")).to_have_count(0)
        await expect(form.locator("[name=download]")).to_have_count(0)
        await expect(form.locator("#service-gate")).to_be_hidden()

    await open_form()
    await expect(access.locator("[value=quick]")).to_have_attribute("disabled", "")
    await expect(form.locator("#service-quick-reason")).to_contain_text(preview["quickReason"])
    await expect(form.locator("#service-quick-reason i")).to_have_count(0)
    await click(owner, "close")
    preview["quickReason"] = ""
    preview["quick"] = False
    await open_form()
    await expect(access.locator("[value=quick]")).to_have_attribute("disabled", "")
    await expect(form.locator("#service-quick-reason")).to_contain_text("cloudflared")
    await click(owner, "close")
    preview["quick"] = True
    await open_form()
    await access.select_option("100.70.60.50")
    await service.check()
    await password.fill("example-only")
    await access.select_option("quick")
    await expect(single).to_be_checked()
    await expect(password).to_be_disabled()
    await expect(password).to_have_value("")
    await expect(limit).to_be_disabled()
    await expect(limit).to_have_value("1")
    await expect(lifetime).to_have_value("900")
    await expect(lifetime.locator("[value='3600']")).to_have_attribute("disabled", "")
    await expect(lifetime.locator("[value='0']")).to_have_attribute("disabled", "")
    await expect(service).not_to_be_checked()
    await expect(public).not_to_be_checked()
    await expect(form).to_contain_text(f"端口 {port} 的全部接口")
    await check_widths(owner)
    await public.check()
    await submit.click()
    assert not captured
    await service.check()
    await form.locator("[name=path]").fill("/demo/")
    await expect(public).not_to_be_checked()
    await expect(service).not_to_be_checked()
    await lifetime.select_option("custom")
    await form.locator("[name=deadline]").fill("2099-01-01T10:00")
    await public.check()
    await service.check()
    await submit.click()
    await expect(owner.locator("#error")).to_contain_text("15 分钟")
    assert not captured
    await lifetime.select_option("900")
    await service.check()
    await public.check()
    await submit.click()
    await expect(url).to_be_visible()
    assert captured == [("create", dict(id=item["id"], preview="preview", mode="quick", ip="127.0.0.1",
                                        origin="", path="/demo/", singleUse=True, limit=1, ttl=900,
                                        password="", publicConfirmed=True, serviceConfirmed=True, download=False))]
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("单人链接")
    await expect(owner.locator("[data-do=visitor-update]")).to_have_count(0)
    for action in ("rotate", "resume"):
        before = len(captured)
        if action == "resume":
            row.update(status="offline", url="")
            await click(owner, "visitor-detail")
        await click(owner, "visitor-" + action)
        edit = owner.locator("#visitor-change")
        await expect(edit.locator("[name=serviceConfirmed]")).not_to_be_checked()
        await expect(edit.locator("[name=publicConfirmed]")).not_to_be_checked()
        await edit.locator("[name=serviceConfirmed]").check()
        await edit.locator("[type=submit]").click()
        assert len(captured) == before
        await edit.locator("[name=publicConfirmed]").check()
        await edit.locator("[type=submit]").click()
        await expect(url).to_be_visible()
        assert captured[-1] == (action, dict(id=row["id"], publicConfirmed=True, serviceConfirmed=True))
    await click(owner, "visitor-revoke")
    await owner.locator("#visitor-change [type=submit]").click()
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("已撤销")
    await expect(url).to_have_count(0)
    await click(owner, "close")

    await open_form()
    await access.select_option("quick")
    await service.check()
    await public.check()
    await protected.check()
    await expect(public).not_to_be_checked()
    await expect(service).not_to_be_checked()
    await expect(lifetime.locator("[value='86400']")).not_to_have_attribute("disabled", "")
    await expect(lifetime.locator("[value='604800']")).to_have_attribute("disabled", "")
    await expect(limit).to_have_value("1")
    await expect(limit).to_have_attribute("required", "")
    await expect(limit).to_have_attribute("max", "20")
    await check_widths(owner)
    await access.select_option("127.0.0.1")
    await expect(limit).to_have_value("")
    await expect(limit).to_have_attribute("max", "1000")
    await expect(public).not_to_be_visible()
    await access.select_option("quick")
    await expect(single).to_be_checked()
    await protected.check()
    await lifetime.select_option("86400")
    await limit.fill("21")
    await password.fill("short")
    assert not await form.evaluate("el=>el.checkValidity()")
    await form.get_by_role("button", name="随机生成").click()
    generated = await password.input_value()
    assert len(generated) == 20
    await form.get_by_role("button", name="显示密码").click()
    await expect(password).to_have_attribute("type", "text")
    await form.get_by_role("button", name="隐藏密码").click()
    await expect(password).to_have_attribute("type", "password")
    await form.get_by_role("button", name="复制密码").click()
    assert await owner.evaluate("window.copied") == generated
    before = len(captured)
    await service.check()
    await public.check()
    await submit.click()
    assert len(captured) == before
    await limit.fill("20")
    await service.check()
    await public.check()
    await submit.click()
    await expect(url).to_be_visible()
    payload = captured[-1][1]
    assert payload["mode"] == "quick" and payload["singleUse"] is False and payload["password"] == generated
    assert payload["limit"] == 20 and payload["ttl"] == 86400
    await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("独立密码")
    assert generated not in await url.input_value()
    assert generated not in await owner.evaluate("JSON.stringify([localStorage,sessionStorage])")
    await owner.unroute("**/api/visitor/*", mock)
    print("PASS public port controls, limits, independent credentials, consent, rotation, resume, revoke and layout")


if __name__ == "__main__":
    asyncio.run(main())
