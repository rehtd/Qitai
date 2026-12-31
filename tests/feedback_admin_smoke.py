"""Exercise the release admin UI, loopback boundaries, notification privacy and deletion."""
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
from unittest.mock import patch

import aiohttp
from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import feedback
from feedback_service.server import FeedbackServer
from feedback_service.store import Store
from feedback_service.admin_rpc import dispatch


async def main():
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        store = Store(root / "store")
        key = root / "rpc.key"
        key.write_bytes(secrets.token_hex(32).encode())
        admin = FeedbackServer(store, 0, admin_key=key.read_bytes())
        stack.callback(admin.server_close)
        t = threading.Thread(target=admin.serve_forever, daemon=True)
        t.start()
        stack.callback(t.join)
        stack.callback(admin.shutdown)
        port = unused_port()
        hub = server.Hub(data=root / "client", port=port)
        origin = f"http://127.0.0.1:{port}"
        test = "127.0.0.2"
        other = f"http://{test}:{port}"
        async def mock_rpc(folder, cfg, op, data):
            raw = json.dumps({"action": op, "data": data}).encode()
            return await asyncio.to_thread(dispatch, raw, key, admin.server_port)
        try:
            hub.managers["127.0.0.1"] = await hub.manager("127.0.0.1")
            hub.managers[test] = await hub.manager(test)
            async with aiohttp.ClientSession(trust_env=False) as client:
                async with client.get(origin + "/feedback-admin/") as res:
                    assert res.status == 404
                token = "a" * 32
                for action in ("feedback/list", "experience/event", "experience/forget"):
                    data = {"client": token, "extra": "blocked"} if action.startswith("experience/") else {}
                    async with client.post(origin + "/api/" + action, json=data,
                                           headers={"X-Qitai": "1", "Origin": origin}) as res:
                        assert res.status in (400, 403)
                enabled = {"host": "127.0.0.1", "notify": True}
                stack.enter_context(patch.object(feedback, "_operator", return_value=enabled))
                stack.enter_context(patch.object(feedback, "rpc", mock_rpc))
                hub.feedback.folder.mkdir()
                async with client.get(other + "/feedback-admin/") as res:
                    assert res.status == 404
                async with client.post(other + "/api/feedback/list", json={},
                                       headers={"Origin": other, "X-Qitai": "1"}) as res:
                    assert res.status == 403
                for op, data in [("stats", {"host": "invalid"}), ("list", {"limit": True}),
                                 ("update", {"id": "bad", "status": "fixed", "reply": ""})]:
                    async with client.post(origin + "/api/feedback/" + op, json=data,
                                           headers={"Origin": origin, "X-Qitai": "1"}) as res:
                        assert res.status == 403
            item = store.submit(dict(text="首次测试 <b>原文</b>", platform="android", os="14", version="2.7.0",
                                     stage="pair", result="help", category="experience", rating=4))
            await hub.feedback.tick()
            await hub.feedback.tick()
            inbox = (await hub.inbox.list())["items"]
            assert len(inbox) == 1 and "原文" not in str(inbox) and item["receipt"] not in str(inbox)
            async with async_playwright() as p:
                b = await p.chromium.launch(headless=True)
                page = await b.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                await page.goto(origin + "/feedback-admin/")
                await expect(page.locator("#rows")).to_contain_text("首次测试 <b>原文</b>")
                await page.locator("summary").click()
                await expect(page.locator("#rows .meta")).to_contain_text("查找电脑或配对 · 需要帮助")
                await page.select_option(".actions select", "fixed")
                await page.fill("textarea", "请在更新后再试")
                await page.locator(".actions button").click()
                await expect(page.locator(".actions small")).to_have_text("已保存")
                reply = store.lookup({"receipt": item["receipt"]})
                assert reply["status"] == "fixed" and reply["reply"] == "请在更新后再试"
                await page.click('[data-tab="stats"]')
                await expect(page.locator("#trend tbody tr")).to_have_count(30)
                await expect(page.locator('#distributions meter[aria-label="需要帮助"]')).to_have_attribute("value", "1")
                await expect(page.locator('#distributions meter[aria-label="查找电脑或配对"]')).to_have_attribute("value", "1")
                for tab in ("stats", "list"):
                    await page.click('[data-tab="'+tab+'"]')
                    for w in (360, 1366):
                        await page.set_viewport_size({"width": w, "height": 820})
                        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                store.lookup({"receipt": item["receipt"]}, delete=True)
                await page.click("#refresh")
                await expect(page.locator("#rows")).to_contain_text("暂时没有反馈")
                assert not errors, errors
                await b.close()
        finally:
            await hub.close()
    print("PASS admin isolation, real RPC, privacy-safe inbox, reply, deletion, dashboard")


if __name__ == "__main__":
    asyncio.run(main())
