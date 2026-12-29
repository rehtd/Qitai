"""Run python -B tests/offline_smoke.py with Playwright Chromium. All requests are mocked."""
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import async_playwright, expect


WEB = Path(__file__).resolve().parents[1] / "web"
SAMPLE = "a" * 16
COPY = {"id": SAMPLE, "name": "示例页面", "size": 3 * 1024**2, "updated": 1730380800000, "port": 21805}
STATE = {
    "version": "1.2.0",
    "local": False,
    "items": [
        {"id": key * 16, "name": name, "kind": kind, "format": fmt, "group": "测试",
         "desc": "示例", "shared": True, "icon": "box", "color": "teal", "scope": "single"}
        for key, name, kind, fmt in (
            ("a", COPY["name"], "static", "HTML"),
            ("b", "文档", "static", "PDF"),
            ("c", "服务", "service", ""),
            ("d", "网址", "link", ""),
        )
    ],
}


@asynccontextmanager
async def interrupted_poll(page):
    """Hold only the next state request, then cancel it when the concurrent work finishes."""
    pending, release = asyncio.Event(), asyncio.Event()

    async def interrupt(route):
        pending.set()
        await release.wait()
        await route.abort("aborted")

    await page.route("**/api/state", interrupt, times=1)
    poll = asyncio.create_task(page.evaluate("poll()"))
    try:
        await asyncio.wait_for(pending.wait(), 5)
        yield
    finally:
        release.set()
        await poll


async def manual_sync_race(page, native, update, calls, actions):
    """A cancelled state poll must not undo a successful native sync or trigger a second one."""
    before, count = len(calls), len(actions)
    await page.evaluate("""() => {
        window.sawDisconnect = false;
        new MutationObserver(() => {
            if (document.querySelector(".download-status")?.textContent.includes("电脑未连接"))
                window.sawDisconnect = true;
        }).observe(document.querySelector("#shell"), {childList: true, subtree: true});
    }""")
    async with interrupted_poll(page):
        await native("sync-copy", "sync")
        await update({**COPY, "busy": True})
        await expect(page.locator("progress")).to_be_visible()
        await update(COPY)
    assert not await page.evaluate("window.sawDisconnect"), "False disconnect during manual sync"
    await expect(page.locator(".download-status")).to_contain_text("电脑已连接")
    assert len(calls) == before + 1, calls  # Only the confirmation reaches the normal state handler.
    assert actions[count:] == [f"qitai://offline?op=sync&id={SAMPLE}"], actions

    # Cancellation can coincide with a stalled renderer or a second lost socket.
    # A valid reply arriving just beyond 2.5 s must not flash the offline screen.
    for delayed in (False, True):
        failures = []
        async def transient(route):
            failures.append(1)
            if delayed and len(failures) == 2:
                await asyncio.sleep(2.85)
                await route.fulfill(json=STATE)
            else:
                await route.abort("connectionreset")
        await page.route("**/api/state", transient, times=2)
        await page.evaluate("poll()")
        assert len(failures) == 2
        assert not await page.evaluate("window.sawDisconnect"), "False disconnect during interrupted recheck"
        await expect(page.locator(".download-status")).to_contain_text("电脑已连接")
        assert actions[count:] == [f"qitai://offline?op=sync&id={SAMPLE}"], actions
    assert len(calls) == before + 2, calls

    # A native navigation can additionally abort a request before the server sees it.
    # The first failed burst is inconclusive. Do not replay a successful native transfer.
    await page.route("**/api/state", lambda route: route.abort("aborted"), times=3)
    await page.evaluate("poll()")
    await expect(page.locator(".download-status")).to_contain_text("正在复查")
    await expect(page.locator('[data-do="open-copy"]')).to_be_visible()
    assert not await page.evaluate("window.sawDisconnect")
    await page.evaluate("poll()")
    await expect(page.locator(".download-status")).to_contain_text("电脑已连接")
    assert not await page.evaluate("window.sawDisconnect")
    assert actions[count:] == [f"qitai://offline?op=sync&id={SAMPLE}"], actions
    before += 1

    # A successful user refresh must also win over any older in-flight poll.
    async with interrupted_poll(page):
        await page.evaluate("refresh()")
    assert len(calls) == before + 3 and not await page.evaluate("window.sawDisconnect"), calls

    # A truncated 200 response must not replace the current project list with an empty object.
    await page.route("**/api/state", lambda route: route.fulfill(body='{'), times=1)
    await page.evaluate("poll()")
    assert len(calls) == before + 4 and not await page.evaluate("window.sawDisconnect"), calls
    assert await page.evaluate("state.items.length") == len(STATE["items"])


async def check(browser, supported, *, cold=False):
    errors, actions, calls = [], [], []
    page = await browser.new_page(viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True)
    page.set_default_timeout(5000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    cdp = await page.context.new_cdp_session(page)
    await cdp.send("Page.enable")
    cdp.on("Page.frameRequestedNavigation", lambda msg: actions.append(msg["url"])
           if msg["url"].startswith("qitai:") else None)
    env = {"token": "demo", "version": 3}
    if supported:
        env.update(offline=True, downloads=[COPY] if cold else [])
        if not cold:
            env.update(unified=True, directTransfer=True, shareImport=True)
    await page.add_init_script("window.QitaiAndroid=" + json.dumps(env))
    if cold:
        # Drive the polling races explicitly. The warm-start branch covers the real timer.
        await page.add_init_script("""(() => {
            const interval = window.setInterval;
            window.setInterval = (fn, ...args) => fn.name === "poll" ? 0 : interval(fn, ...args);
        })()""")
    mode = "offline" if cold else "online"
    first_call = asyncio.Event()

    async def route(request):
        path = request.request.url.split("/", 3)[-1] or "index.html"
        if path == "api/state":
            calls.append(path)
            if cold:
                await first_call.wait()
            if mode == "offline":
                await request.abort()
            elif mode == "pair":
                await request.fulfill(status=401)
            else:
                await request.fulfill(json=STATE)
        elif path.startswith("api/"):
            calls.append(path)
            await request.abort()
        elif path in ("style.css", "index.html", "app.js", "icon.svg", "vendor/qr.js",
                      "manifest.webmanifest", "apple.png"):
            await request.fulfill(path=WEB / path)
        else:
            await request.abort()

    async def click(action):
        await page.locator(f'[data-do="{action}"]:visible').first.click()

    async def native(action, op):
        count = len(actions)
        await click(action)
        await expect(page.locator("dialog")).not_to_be_visible()
        assert actions[count:] == [f"qitai://offline?op={op}&id={SAMPLE}"], actions

    async def update(*rows):
        await page.evaluate("rows => window.qitaiDownloadsChanged(rows)", list(rows))

    await page.route("**/*", route)
    await page.goto("http://qitai.test/")
    if cold:
        await expect(page.locator(".download-status")).to_contain_text("正在连接电脑")
        assert await page.evaluate("Boolean(window.qitaiReady && document.querySelector('#shell button'))")
        await native("open-copy", "open")
        first_call.set()
        await expect(page.locator(".download-status")).to_contain_text("电脑未连接")
        await expect(page.locator('[data-do="add"]')).to_have_count(0)
        await click("download-menu")
        await expect(page.locator('[data-do="sync-copy"]')).to_have_count(0)
        await click("close")
        mode = "pair"
        await click("recheck")
        await expect(page.locator(".download-status")).to_contain_text("重新配对")
        await native("open-copy", "open")
        mode = "online"
        await page.evaluate("window.dispatchEvent(new Event('online'))")
        await expect(page.locator(".download-status")).to_contain_text("电脑已连接")
        await click("home")

    await expect(page.locator(".project")).to_have_count(4)
    if supported and not cold:
        for width in (320, 375, 420, 768):
            await page.set_viewport_size({"width": width, "height": 812})
            assert await page.evaluate("document.body.scrollWidth <= innerWidth + 1")
            if width < 760:
                for key in ("add", "direct", "import-link"):
                    await expect(page.locator(f".toolbar [data-do={key}] > span")).to_be_visible()
        await page.set_viewport_size({"width": 375, "height": 812})
        await click("sort")
        await page.click('dialog [data-sort="name"]')
        await expect(page.locator(".projects .open strong")).to_have_count(4)
        await click("sort")
        await page.click('dialog [data-sort="default"]')
        await click("grid")
        await expect(page.locator(".projects.grid")).to_be_visible()
        await click("list")
        await expect(page.locator(".projects.list")).to_be_visible()
        await click("groups")
        await page.locator("dialog [data-do=group]").click()
        await expect(page.locator(".section-head h1")).to_contain_text("测试")
        await click("home")
        await click("more")
        await expect(page.locator("[data-do=download-share]")).to_contain_text("分享项目副本")
        await click("close")
    for project in STATE["items"][1:]:
        await page.get_by_role("button", name=project["name"] + " 的操作").click()
        await expect(page.locator('[data-do="download"]')).to_have_count(0)
        await click("close")
    await click("more")
    if not supported:
        await expect(page.locator('[data-do="download"],[data-do="downloads"]')).to_have_count(0)
        await click("close")
    elif cold:
        await click("download-menu")
        await native("sync-copy", "sync")
        await click("downloads")
        await click("download-menu")
        await manual_sync_race(page, native, update, calls, actions)
        # A sustained loss must still go offline, and a revoked authorization fails fast.
        await click("download-menu")
        await native("sync-copy", "sync")
        mode = "offline"
        await page.evaluate("poll()")
        await expect(page.locator(".download-status")).to_contain_text("正在复查")
        await page.evaluate("poll()")
        await expect(page.locator(".download-status")).to_contain_text("电脑未连接")
        mode = "online"
        await page.evaluate("poll()")
        await click("download-menu")
        await native("sync-copy", "sync")
        mode = "pair"
        before = len(calls)
        await page.evaluate("poll()")
        await expect(page.locator(".download-status")).to_contain_text("重新配对")
        assert len(calls) == before + 1, calls  # 401 must not be retried.
        mode = "online"
        await page.evaluate("poll()")
        await update({**COPY, "busy": True, "received": 512, "total": 1024})
        await expect(page.locator("progress")).to_have_attribute("value", "512")
        await click("download-menu")
        await update({**COPY, "busy": True, "received": 768, "total": 1024})
        await expect(page.locator("progress")).to_have_attribute("value", "768")
        await expect(page.locator("[data-copy] b")).to_contain_text("768 B")
        await native("cancel-copy", "cancel")
        await update({**COPY, "error": "<文件出错>"})
        await expect(page.locator(".download-shelf .bad")).to_have_text("<文件出错>")
        await native("open-copy", "open")
        for w in [320, 375, 760, 820, 1200]:
            await page.set_viewport_size({"width": w, "height": 740})
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), w
        await click("download-menu")
        await click("remove-copy")
        await expect(page.locator("dialog")).to_contain_text("电脑上的项目和网页的本地记录会保留")
        await native("yes-remove-copy", "remove")
        await update()
        await expect(page.locator(".empty")).to_be_visible()
    else:
        await native("download", "download")
        progress = {"id": SAMPLE, "name": COPY["name"], "busy": True, "received": 512, "total": 1024}
        await update(progress)
        await click("downloads")
        await expect(page.locator(".download-shelf")).to_contain_text("下载中")
        await expect(page.locator('[data-do="open-copy"]')).to_have_count(0)
        await update({**progress, "busy": False, "error": "网络中断"})
        await click("download-menu")
        await native("download", "download")
        await update(COPY)
        await expect(page.locator(".download-shelf")).to_contain_text("3 MiB")
        await page.fill("#search", "找不到")
        await expect(page.locator(".empty")).to_contain_text("没有匹配的项目")
        await click("reset")
        await native("open-copy", "open")
        mode = "offline"
        await page.evaluate("poll()")
        await expect(page.locator(".download-status")).to_contain_text("电脑未连接")
        mode = "online"
        await expect(page.locator(".download-status")).to_contain_text("电脑已连接", timeout=7500)
    if supported and cold:
        # An incomplete open result must never reach location.assign(undefined).
        await click("home")
        requests = []
        async def opening(route):
            requests.append(route.request.post_data_json["id"])
            if len(requests) == 1:
                return await route.fulfill(body='{')
            if len(requests) == 2:
                return await route.fulfill(json={"url": "http://qitai.test/#ok"})
            await route.fulfill(json={})
        await page.route("**/api/open", opening)
        await page.locator('.projects [data-do="open"]').first.click()
        await page.wait_for_url("**/#ok")
        assert requests == [SAMPLE, SAMPLE]
        await page.locator('.projects [data-do="open"]').first.click()
        await expect(page.locator("#toast")).to_contain_text("有效的项目地址")
        assert len(requests)==4 and page.url.endswith('/#ok')
        # Never replay a service startup or trust a non-HTTP redirect.
        await page.route("**/api/open", lambda q:q.fulfill(json={"url":"javascript:alert(1)"}), times=1)
        error = await page.evaluate("projectUrl(state.items[2]).then(()=>false,e=>e.message)")
        assert "有效的项目地址" in error and len(requests)==4
        # A signed copy makes opening independent of an unresponsive PC.
        # Also delay the second ticket after a truncated first response. Both
        # attempts must share a deadline, with no late navigation or double-open.
        await update(COPY)
        for retry in (False, True):
            sent, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
            count, before = len(actions), []
            async def stalled(route):
                before.append(route.request.post_data_json["id"])
                if len(before)==1 and retry:
                    await asyncio.sleep(1.6)
                    await route.fulfill(body="{")
                    return
                sent.set()
                await release.wait()
                try:
                    await route.fulfill(json={"url":"http://qitai.test/#late"})
                finally:
                    finished.set()
            await page.route("**/api/open", stalled, times=2 if retry else 1)
            try:
                await page.locator('.projects [data-do="open"]').first.click()
                await asyncio.wait_for(sent.wait(), 4)
                await page.wait_for_function("!loading", timeout=5300 if not retry else 3350)
                await expect(page.locator("#toast")).to_contain_text("正在使用手机副本")
            finally:
                release.set()
            await asyncio.wait_for(finished.wait(), 3)
            await page.wait_for_timeout(150)
            assert actions[count:] == [f"qitai://offline?op=open&id={SAMPLE}"], actions
            assert before==[SAMPLE]*(2 if retry else 1) and page.url.endswith("/#ok")
        print("PASS stale online ticket, bounded offline fallback and single navigation")
        await update()
    assert calls and set(calls) == {"api/state"}, calls
    if supported and cold:
        await page.evaluate("""() => {
          Object.assign(android,{addressSwitch:true,diagnostics:true});
          applyState({...state,alternate:{address:'100.64.0.8:8787',tail:true}},true);
          settings();
        }""")
        await expect(page.locator('#settings-summary')).to_contain_text("已连接至")
        await expect(page.locator('dialog [data-do=switch-address]')).to_contain_text("Tailscale")
        await page.evaluate("localLibrary('offline')")
        await expect(page.locator('#settings-summary')).to_contain_text("未连接电脑")
        await page.click("dialog [data-do=switch-address]")
        assert actions[-1]=="qitai://diagnose?address=100.64.0.8%3A8787", actions
        await page.evaluate("poll()")
        await expect(page.locator('#settings-summary')).to_contain_text("已连接至")
        await page.evaluate("""() => {
          Object.assign(android,{routing:true,routeMode:'auto',routeTail:false});
          settings();
        }""")
        choice=page.locator('dialog [data-do=route-settings]')
        await expect(choice).to_contain_text("局域网优先")
        await choice.click()
        assert actions[-1]=='qitai://routes?op=settings', actions
        await page.evaluate("qitaiRouteStatus('tail',true)")
        await expect(choice).to_contain_text("远程优先")
        await page.evaluate("""async()=>{
          navigate('pin'); filter='栖台'; settings();
          const snapshot=qitaiCaptureRoute();
          navigate('home');
          await restoreRoute(snapshot);
        }""")
        await expect(page.locator('#settings-summary')).to_contain_text("远程")
        assert await page.evaluate("[page,filter]")==['pin','栖台']
        await page.evaluate("localLibrary('offline')")
        await expect(choice).to_contain_text("正在重连")
    if not supported:
        await page.evaluate("applyState({...state,personalApk:true},true)")
        await click("personal-upgrade")
        ticket = "/android/update/" + "a"*43 + "/Qitai.apk"
        await page.route("**/api/mobile/personal-update", lambda r:r.fulfill(json={"path":ticket}))
        await click("download-personal")
        for _ in range(100):
            if actions and actions[-1].startswith("qitai://browser?"):
                break
            await page.wait_for_timeout(30)
        assert actions, await page.locator("dialog").inner_text()
        assert actions[-1].startswith("qitai://browser?url=http%3A%2F%2Fqitai.test%2Fandroid%2Fupdate%2F")
        assert "demo" not in actions[-1]
    assert not errors, errors
    await page.close()


async def main():
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            await check(browser, supported=False)
            await check(browser, supported=True)
            await check(browser, supported=True, cold=True)
            print("PASS Android offline shelf, cold start, reconnect, manual sync during aborted poll, "
                  "stale poll, truncated state, 401, native actions, legacy client")
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
