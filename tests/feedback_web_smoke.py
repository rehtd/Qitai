"""Exercise the public feedback and desktop consent flows on loopback only."""
import asyncio
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feedback
import server
from feedback_service.server import FeedbackServer
from feedback_service.store import Store

PUBLIC = "https://feedback.rehtd.top/"


async def widths(page, selector):
    for width in (320, 390, 768, 1366):
        await page.set_viewport_size({"width": width, "height": 780})
        assert await page.locator(selector).evaluate("e=>e.scrollWidth<=e.clientWidth+1"), width


async def exercise_public(page, site, store, fragment):
    requests = []
    page.on("request", lambda r: requests.append(r))
    await page.add_init_script("""Object.defineProperty(navigator,'clipboard',{value:{
        writeText:async()=>{throw Error('disabled')}}
    })""")
    await page.goto(site + "/#" + fragment)
    assert "#" not in page.url
    await expect(page.locator("#diagnosis")).to_be_visible()
    await expect(page.locator("#include")).not_to_be_checked()
    await widths(page, "html")
    assert not any(r.method == "POST" for r in requests)
    await page.select_option("#stage", "pair")
    await page.fill("#message", "测试配对码 1234 5678")
    await page.click("#send")
    await expect(page.locator("#notice")).to_contain_text("请移除")
    assert not any(r.method == "POST" for r in requests)
    await page.fill("#message", "电脑找不到手机")
    await page.check("#include")
    await page.route("**/v1/feedback", lambda r: r.fulfill(status=503, body="private-token"), times=1)
    await page.click("#send")
    await expect(page.locator("#fallback")).to_be_visible()
    assert await page.input_value("#message") == "电脑找不到手机"
    assert "private-token" not in await page.inner_text("body")
    await page.click("#copy")
    await expect(page.locator("#manual")).to_be_visible()
    assert "电脑找不到手机" in await page.input_value("#manual")
    await page.click("#send")
    await expect(page.locator("#saved")).to_be_visible()
    receipt = await page.input_value("#secret")
    assert re.fullmatch(r"[\w-]{43}", receipt)
    await page.click("#copy-key")
    await expect(page.locator("#copy-status")).to_contain_text("手动")
    row = store.listing({})["items"][0]
    assert (row["category"], row["stage"], row["result"]) == ("connection", "pair", "failed")
    assert row["diagnostic"] == {"edition": "source", "access": "off", "hasProjects": True, "paired": False}
    reply = "请核对两端网络 <b>测试</b>"
    store.update(dict(id=row["id"], status="doing", reply=reply))
    await page.click("#follow")
    await expect(page.locator("#reply")).to_have_text(reply)
    assert not await page.locator("#reply b").count()
    await widths(page, "html")
    await page.click("#withdraw")
    await page.click("#cancel")
    assert store.listing({})["total"] == 1
    await page.click("#withdraw")
    await page.click("#erase")
    await expect(page.locator("#answer")).to_contain_text("已撤回")
    assert store.listing({})["total"] == 0
    await page.fill("#receipt", receipt)
    await page.click("#search")
    await expect(page.locator("#answer")).to_contain_text("无效")
    assert await page.evaluate("!localStorage.length && !sessionStorage.length")
    assert not any(receipt in r.url or "private" in r.url for r in requests)
    for r in requests:
        if r.method == "POST":
            assert not ({"cookie", "referer", "authorization"} & r.headers.keys())
    for k, category, result in (("rating", "rating", "unknown"), ("experience", "experience", "ok"),
                                ("suggestion", "suggestion", "unknown"), ("problem", "install", "help")):
        await page.goto("about:blank")
        await page.goto(site + "/#" + fragment)
        await page.click("#remove")
        await page.check(f"input[value='{k}']")
        if k == "rating":
            await page.check("input[value='5']")
        else:
            await page.fill("#message", "测试使用情况")
        if k == "problem":
            await page.select_option("#stage", "launch")
            await page.select_option("#result", "help")
        await page.click("#send")
        await expect(page.locator("#saved")).to_be_visible()
        row = store.listing({})["items"][0]
        assert not row["diagnostic"] and (row["category"], row["result"]) == (category, result)
        assert row["rating"] == (5 if k == "rating" else 0)
    assert store.stats({})["events"]["total"] == 0


async def collect_context(page, manager):
    await page.goto(manager + "/?open#settings")
    await expect(page.locator('[data-do="feedback-admin"]')).to_have_count(0)
    await page.click('[data-do="support"]')
    await page.click('#support-panel [data-do="feedback"]')
    link = page.locator("#open-feedback")
    await expect(link).to_have_attribute("href", PUBLIC)
    assert "noreferrer" in (await link.get_attribute("rel")).split()
    await page.check("#include-context")
    target = await link.get_attribute("href")
    assert target.startswith(PUBLIC + "#context=")
    assert all(x not in target for x in ("private", "secret", "localhost", "192.168", "http%3A"))
    await widths(page, "dialog")
    await page.uncheck("#include-context")
    await expect(link).to_have_attribute("href", PUBLIC)
    await page.evaluate("state.feedbackAdmin=true; settings()")
    await expect(page.locator('[data-do="feedback-admin"]')).to_be_visible()
    await page.evaluate("state.feedbackAdmin=false; settings()")
    return urlsplit(target).fragment


async def consent(page, hub, store):
    assert await page.evaluate("localStorage.getItem('qitai.experience-v1')===null")
    await page.click('[data-do="stats"]')
    await widths(page, "dialog")
    assert store.stats({})["events"]["total"] == 0
    async with page.expect_response("**/api/experience/event"):
        await page.click('[data-do="stats-on"]')
    assert store.stats({})["events"]["byEvent"]["launch"] == 1
    first = await page.evaluate("JSON.parse(preferences.get('experience-v1')).client")
    example = hub.lib.path.parent / "example.html"
    example.write_text('<title>Sample</title><h1>Example</h1>', encoding="utf-8")
    hub.lib.replace(hub.lib.build(dict(kind="static", name="second", path=str(example), shared=False), True))
    async with page.expect_response("**/api/experience/event"):
        await page.evaluate("refresh()")
    hub.state["devices"].append(dict(id="private-device", digest="fake", name="secret-device",
                                     since=int(time.time()), expires=int(time.time())+3600))
    async with page.expect_response("**/api/experience/event"):
        await page.evaluate("refresh()")
    back = page.url
    await page.click("dialog [data-do=close]")
    await page.locator(".projects [data-do=open]").filter(has_text="second").first.click()
    await expect(page.locator("h1")).to_have_text("Example")
    await page.goto(back.split("#")[0] + "#settings")
    await page.click("[data-do=stats]")
    for _ in range(100):
        if store.stats({})["events"]["total"] == 4:
            break
        await asyncio.sleep(.05)
    assert await page.evaluate("JSON.parse(preferences.get('experience-v1')).sent.open !== undefined")
    assert store.stats({})["events"]["total"] == 4
    assert all(x["clients"] == 1 for x in store.stats({})["funnel"])
    for days, expected in [(1, "return"), (31, "launch")]:
        async with page.expect_response("**/api/experience/event") as response:
            await page.evaluate("""n=>{const s=JSON.parse(preferences.get('experience-v1'));
                s.born-=n;s.sent={};preferences.set('experience-v1',JSON.stringify(s));experience.record('launch')}""", days)
        event = (await response.value).request.post_data_json
        assert event["event"] == expected, (event["event"], expected)
        assert set(event) == {"client", "version", "platform", "event", "os"}
        assert (event["client"] == first) == (days == 1)
        assert await page.evaluate("kind=>JSON.parse(preferences.get('experience-v1')).sent[kind] !== undefined", expected)
    await page.route("**/api/experience/forget", lambda r: r.fulfill(status=503), times=1)
    await page.click('[data-do="stats-off"]')
    await expect(page.locator('[data-do="stats-off"]')).to_have_text("重试删除统计记录")
    assert not await page.evaluate("JSON.parse(preferences.get('experience-v1')).active")
    await page.click('[data-do="stats-off"]')
    await expect(page.locator('[data-do="stats-on"]')).to_be_visible()
    assert store.stats({})["events"]["total"] == 0
    await page.reload()
    await expect(page.locator("#content")).to_be_visible()
    assert store.stats({})["events"]["total"] == 0


async def unpaired(page, manager):
    await page.route("**/api/state", lambda r: r.fulfill(status=401))
    await page.goto(manager + "/")
    await expect(page.locator('.gate .feedback-link')).to_have_attribute("href", PUBLIC)
    await page.unroute("**/api/state")
    await page.route("**/api/state", lambda r: r.fulfill(status=503))
    await page.reload()
    await expect(page.locator('.loading .feedback-link')).to_have_attribute("href", PUBLIC)


async def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[]):
        root = Path(tmp)
        store = Store(root / "feedback")
        service = FeedbackServer(store, 0)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        site = f"http://127.0.0.1:{service.server_port}"
        hub = server.Hub(data=root / "data", port=unused_port())
        hub.lib.replace(hub.lib.build(dict(kind="link", name="private-project",
                                          url="https://example.com/private", shared=False), True))
        manager = f"http://localhost:{hub.port}"
        await hub.start()
        try:
            with patch.object(feedback, "SITE", site):
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch()
                    try:
                        context = await browser.new_context()
                        context.set_default_timeout(6000)
                        errors = []

                        async def local(route):
                            if urlsplit(route.request.url).hostname in ("127.0.0.1", "localhost"):
                                return await route.continue_()
                            errors.append("non-loopback request")
                            await route.abort()

                        await context.route("**/*", local)
                        context.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
                        pc = await context.new_page()
                        fragment = await collect_context(pc, manager)
                        await exercise_public(await context.new_page(), site, store, fragment)
                        await consent(pc, hub, store)
                        await unpaired(await context.new_page(), manager)
                        assert not errors, errors
                    finally:
                        await browser.close()
        finally:
            await hub.close()
            service.shutdown()
            service.server_close()
    print("PASS feedback, diagnostics, receipt/revoke, offline fallback, admin visibility, consent, rotation, deletion")


if __name__ == "__main__":
    asyncio.run(main())
