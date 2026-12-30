"""Use a real Hub with an isolated data folder and two loopback interfaces."""
import asyncio
from datetime import datetime
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp import web
from test_hub import HubTests as _Fixture

import inbox_sources
from inbox import Inbox
from manifest import regular


def input_folder(test):
    """Use a visible folder for files a user intentionally selects for sharing."""
    # Windows TEMP can be inside hidden AppData. Leave the service data
    # in its original sandbox and keep production source validation intact.
    if all(regular(p, directory=True) for p in (test.base, *test.base.parents) if p.name):
        return test.base
    temp = tempfile.TemporaryDirectory(prefix="qitai-input-", dir=Path(__file__).resolve().parent)
    test.addCleanup(temp.cleanup)
    return Path(temp.name).resolve(strict=True)


class InboxTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = _Fixture.asyncSetUp
    new_hub = _Fixture.new_hub
    close_hub = _Fixture.close_hub
    api = _Fixture.api
    pair = _Fixture.pair
    add_static = _Fixture.add_static

    async def test_integration_dedup_and_state_restart(self):
        box = self.hub.inbox
        phone = await self.pair()
        await self.api("inbox/list", phone="", status=401)
        data = dict(format="brief.v1", title="早报", summary="热点", content={"stories": ["学习"]},
                    externalId="今日", created=1680000000)
        writes = await asyncio.gather(*(box.publish("paper", "阅读", data) for _ in range(6)))
        self.assertEqual(1, sum(not r["duplicate"] for r in writes))
        item = writes[0]["item"]
        key = {"id": item["id"]}
        self.assertEqual(item["externalId"], "今日")
        self.assertEqual((await self.api("inbox/list", {"query": "学习", "source": ""}, phone=phone))["unread"], 1)
        box.on_change = AsyncMock()
        saved = (await self.api("inbox/update", dict(key, read=True, saved=True, done=True), phone=phone))["item"]
        box.on_change.assert_awaited_once_with(saved, dict(read=True, saved=True, done=True))
        await box.update(item["id"], {"archived": True}, silent=True)
        box.on_change.assert_awaited_once()
        await box.replace_content(item["id"], {"stories": ["修订"]})
        self.assertEqual((await self.api("inbox/list"))["items"], [])
        self.assertEqual((await self.api("inbox/list", {"filter": "archived"}))["total"], 1)
        await self.hub.close()
        self.hub = self.new_hub()
        await self.hub.start()
        current = (await self.api("inbox/get", key, phone=phone))["item"]
        self.assertTrue(current["saved"] and current["archived"] and current["read"] and current["done"])
        self.assertEqual(current["content"], {"stories": ["修订"]})
        self.assertFalse(current["notify"])
        self.assertTrue((await self.hub.inbox.publish("paper", "阅读", data))["duplicate"])
        self.assertEqual((await self.api("inbox/sync", phone=phone))["items"], [current])
        later = int(time.time()) + 3600
        future = (await self.api("inbox/update", dict(key, snoozeUntil=later), phone=phone))["item"]
        self.assertEqual(future["notifyAt"], later)
        self.assertTrue(future["notify"])
        self.assertFalse(future["read"] or future["done"] or future["archived"])
        self.assertEqual((await self.api("inbox/read-all", {"source": "paper"}))["count"], 1)

    async def test_visibility_and_subscription(self):
        project = (await self.add_static())["id"]
        phone = await self.pair()
        for action in ("send", "token", "schedules", "schedule", "schedule-run", "schedule-toggle", "schedule-remove"):
            await self.api("inbox/" + action, phone=phone, status=403)
        item = (await self.api("inbox/send", {"project": project, "title": "项目"}))["item"]
        info = await self.api("inbox/settings", {"quietStart": "23:00", "quietEnd": "07:30", "quiet": True}, phone=phone)
        self.assertEqual(info["settings"]["quietEnd"], "07:30")
        self.assertNotIn("hasToken", str(info))
        await self.api("inbox/settings", {"quietStart": "23:99"}, status=400)
        key = dict(id=item["id"])
        sub = dict(source="project:" + project, subscribed=False)
        await self.api("inbox/subscribe", sub, phone=phone)
        self.assertFalse((await self.api("inbox/get", key, phone=phone))["item"]["notify"])
        self.assertTrue((await self.api("inbox/settings"))["settings"]["quiet"])
        self.hub.state["items"][0]["shared"] = False
        for action in ("list", "sync"):
            result = await self.api("inbox/" + action, phone=phone)
            self.assertEqual((result["items"], result["unread"]), ([], 0))
        await self.api("inbox/get", key, phone=phone, status=404)
        await self.api("inbox/update", dict(key, saved=True), phone=phone, status=404)
        await self.api("inbox/subscribe", sub, phone=phone, status=404)
        self.assertEqual((await self.api("inbox/read-all", phone=phone))["count"], 0)
        self.assertEqual((await self.api("inbox/list"))["unread"], 1)

    async def test_attachment_private_and_scoped(self):
        phone = await self.pair()
        page = input_folder(self) / "插图.png"
        page.write_bytes(b"local media")
        photo = dict(title="样例", format="image", attachments=[dict(path=str(page))])
        item = (await self.api("inbox/send", photo))["item"]
        other = (await self.api("inbox/send", {"title": "其他"}))["item"]
        serialized = json.dumps(item, ensure_ascii=False).replace("\\\\", "\\")
        self.assertNotIn(str(self.base), serialized)
        self.assertNotIn(str(page.parent), serialized)
        sha = hashlib.sha256(page.read_bytes()).hexdigest()
        self.assertEqual(item["attachments"][0]["sha256"], sha)
        page.unlink()
        data = dict(id=item["id"], sha256=sha)
        await self.api("inbox/file", dict(data, id=other["id"]), phone=phone, status=404)
        await self.api("inbox/file", dict(data, sha256="../db"), phone=phone, status=404)
        await self.api("inbox/file", data, phone="", status=401)
        headers = {"X-Qitai": "1", "X-Device": phone, "Range": "bytes=0-4"}
        async with self.browser.post(self.mobile + "/api/inbox/file", json=data, headers=headers) as res:
            self.assertEqual(res.status, 206)
            self.assertEqual(res.content_type, "image/png")
            self.assertEqual(await res.read(), b"local")
        await self.api("inbox/send", photo, status=400)

    async def test_project_credentials_and_revocation(self):
        phone = await self.pair()
        project = (await self.add_static())["id"]
        grant = dict(project=project)
        token = (await self.api("inbox/token", grant))["token"]

        async def push(data, expected, bearer=token, phone=False):
            url = (self.mobile if phone else self.pc) + "/api/inbox/push"
            headers = {"X-Qitai": "1", "Authorization": "Bearer " + bearer}
            async with self.browser.post(url, headers=headers, json=data) as res:
                self.assertEqual(res.status, expected, await res.text())
                if res.status == 200:
                    return await res.json()

        data = dict(title="事件", externalId="same", content="正文", read=True)
        await push(data, 403, phone=True)
        await push(data, 401, bearer="invalid")
        await push(dict(data, project="other"), 403)
        await push(dict(data, source="admin"), 403)
        await push(dict(data, attachments=[dict(path=str(self.base))]), 400)
        result = await push(data, 200)
        self.assertEqual(set(result), {"id", "duplicate"})
        self.assertFalse(result["duplicate"])
        self.assertTrue((await push(data, 200))["duplicate"])
        item = (await self.api("inbox/get", {"id": result["id"]}, phone=phone))["item"]
        self.assertFalse(item["read"])
        self.assertEqual(item["source"], "project:" + project)
        self.assertNotIn(token.encode(), self.hub.inbox.path.read_bytes())
        new = (await self.api("inbox/token", grant))["token"]
        await push(data, 401)
        self.hub.state["items"][0]["config"]["root"] += "_changed"
        await push(data, 401, new)
        newest = (await self.api("inbox/token", grant))["token"]
        self.assertEqual((await self.api("inbox/token", dict(grant, revoke=True)))["token"], "")
        await push(data, 401, newest)


del _Fixture


class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = InboxTests.asyncSetUp
    new_hub = InboxTests.new_hub
    close_hub = InboxTests.close_hub
    api = InboxTests.api
    pair = InboxTests.pair
    add_static = InboxTests.add_static

    async def setup_schedule(self, **options):
        box = self.hub.inbox
        await box.close()  # Run a deterministic wall clock without polling.
        job = dict(name="周一报表", days=[1], times=["08:00", "13:30"])
        self.start = int(datetime(2026, 10, 5, 8).timestamp())  # Monday
        self.job = (await self.api("inbox/schedule", dict(job, **options)))["schedule"]
        self.key = dict(id=self.job["id"])
        return box

    async def current(self):
        return (await self.api("inbox/schedules"))["schedules"][0]

    async def test_repeat_catchup_pause_restart_and_removal(self):
        box = await self.setup_schedule(kind="message", message=dict(title="周报", content="内容"))
        await box.tick(self.start - 1)
        self.assertEqual((await self.current())["lastStatus"], "idle")
        await box.tick(self.start)
        self.assertEqual((await self.current())["lastStatus"], "ok")
        await Inbox(self.hub).tick(self.start + 60)
        self.assertEqual((await box.list())["total"], 1)
        await box.tick(self.start + 3600 * 6)
        await box.tick(self.start + 3600 * 30)
        self.assertEqual((await box.list())["total"], 2)
        await self.api("inbox/schedule-toggle", dict(self.key, enabled=False))
        next_week = self.start + 86400 * 7 + 3600 * 6
        await box.tick(next_week)
        self.assertEqual((await box.list())["total"], 2)
        await self.api("inbox/schedule-toggle", dict(self.key, enabled=True))
        await box.tick(next_week)
        self.assertEqual((await box.list())["total"], 3)
        await self.api("inbox/schedule-run", self.key)
        self.assertEqual((await box.list())["total"], 4)
        await self.api("inbox/schedule-remove", self.key)
        self.assertEqual((await self.api("inbox/schedules"))["schedules"], [])
        await self.api("inbox/schedule-run", self.key, status=404)

    async def test_file_source_failure_retries_then_recovers(self):
        path = input_folder(self) / "周报.json"
        path.write_text("{", encoding="utf8")
        box = await self.setup_schedule(kind="file", target=str(path))
        await box.tick(self.start)
        state = await self.current()
        self.assertEqual((state["lastStatus"], state["nextRetry"]), ("retry", self.start + 60))
        await Inbox(self.hub).tick(self.start + 60)
        self.assertEqual((await self.current())["attempts"], 2)
        await box.tick(self.start + 360)
        self.assertEqual((await self.current())["lastStatus"], "error")
        path.write_text('{"age":31}', encoding="utf-8-sig")
        await box.tick(self.start + 500)
        self.assertEqual((await box.list())["total"], 0)
        await box.tick(self.start + 3600 * 6)
        self.assertEqual((await box.list())["items"][0]["content"], dict(age=31))
        forbidden = dict(title="bad", content="data", attachments=[dict(path=str(path))])
        path.write_text(json.dumps(forbidden), encoding="utf8")
        await self.api("inbox/schedule-run", self.key, status=400)
        self.assertEqual((await box.list())["total"], 1)

    async def test_http_source_no_redirect_and_concurrent_cancel(self):
        wait, release = asyncio.Event(), asyncio.Event()
        requests = []

        async def report(request):
            requests.append(request.path)
            if request.path == "/redirect":
                raise web.HTTPFound("/content")
            if request.path == "/slow":
                wait.set()
                await release.wait()
            return web.json_response(dict(title="周报", externalId="01", content="on loopback"))

        app = web.Application()
        app.router.add_get("/{name}", report)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        url = f"http://localhost:{runner.addresses[0][1]}"
        box = await self.setup_schedule(kind="http", target=url + "/redirect")
        await self.api("inbox/schedule-run", self.key, status=400)
        self.assertEqual(requests, ["/redirect"])
        await self.api("inbox/schedule", dict(self.job, target=url + "/content"))
        await box.tick(self.start)
        await box.tick(self.start + 3600 * 6)
        self.assertEqual((await self.current())["lastStatus"], "duplicate")
        self.assertEqual((await box.list())["total"], 1)
        await self.api("inbox/schedule", dict(self.job, target=url + "/slow"))
        pending = asyncio.create_task(box.tick(self.start + 86400 * 7))
        try:
            await asyncio.wait_for(wait.wait(), timeout=5)
            await self.api("inbox/schedule-remove", self.key)
        finally:
            release.set()
            await pending
        self.assertEqual((await box.list())["total"], 1)
        self.assertEqual((await self.api("inbox/schedules"))["schedules"], [])

    async def test_validation_and_content_limits(self):
        for value in ("file:///tmp", "javascript:alert(1)", "https://user:pw@example.com",
                      "http://example.com", "http://169.254.169.254", "https://[::]"):
            with self.assertRaises(ValueError):
                inbox_sources.url(value, source=True)
        for value in ("https://example.com/data", "http://127.0.0.1:8080", "http://100.115.12.7",
                      "http://[::1]:8000", "http://192.168.31.100/api"):
            self.assertEqual(value, inbox_sources.url(value, source=True))
        invalid = [dict(title=""), dict(format="html", content=[]), dict(format="link", content="file:///"),
                   dict(attachments=[dict(name="../bad", type="pdf", url="https://example.org")]),
                   dict(actions=[dict(action="open_project", label="项目")]),
                   dict(actions=[dict(action="link", label="标题", url="data:text/html,hi")]),
                   dict(content="\ud800"), dict(actions=[None]), dict(read=1), dict(created="2026")]
        for variant in invalid:
            await self.api("inbox/send", dict({"title": "测试"}, **variant), status=400)
        await self.api("inbox/send", dict(title="大消息", content="a" * 100_000))
        await self.api("inbox/send", dict(title="超限", content="a" * 600_000), status=413)
        self.assertEqual((await self.api("inbox/list"))["total"], 1)

    async def test_python_sdk_idempotent_and_scoped(self):
        from sdk.qitai import Client, PushError
        project = (await self.add_static())["id"]
        token = (await self.api("inbox/token", dict(project=project)))["token"]
        client = Client(token=token, url=self.pc)
        for duplicate in (False, True):
            result = await asyncio.to_thread(client.send, "构建完成", "成功", externalId="release-42")
            self.assertEqual(result["duplicate"], duplicate)
        await self.api("inbox/token", dict(project=project, revoke=True))
        with self.assertRaises(PushError) as exc:
            await asyncio.to_thread(client.send, "已撤销")
        self.assertEqual(exc.exception.status, 401)
        for url in ("http://example.com", "https://password@server", "ftp://localhost", "http://localhost/?token=leak"):
            with self.assertRaises(ValueError):
                Client(token=token, url=url)
        client = Client(token=token, url="https://relay.example/v1")
        with patch("sdk.qitai.http.client.HTTPSConnection") as transport, patch("sdk.qitai.time.sleep"):
            response = transport.return_value.getresponse.return_value
            response.status = 302
            with self.assertRaises(PushError):
                client.send("no redirect")
            self.assertEqual(transport.call_count, 1)
            self.assertEqual(transport.return_value.request.call_args.args[1], "/v1/api/inbox/push")

    async def test_public_examples_and_bounded_sync(self):
        examples = Path(__file__).resolve().parents[1] / "examples" / "messages"
        for name in ("task.json", "chart.json", "brief.json"):
            msg = json.loads((examples / name).read_text(encoding="utf8"))
            result = await self.api("inbox/send", msg)
            self.assertEqual(result["item"]["format"], msg["format"])
        now = int(time.time())
        later = await self.api("inbox/send", dict(title="提醒", snoozeUntil=now + 120))
        box = self.hub.inbox
        for i in range(14):
            await box.publish("public", "资料", dict(title=str(i), content="好" * 100000))
        sync = await self.api("inbox/sync")
        self.assertEqual(sync["items"][0]["id"], later["item"]["id"])
        self.assertLess(len(json.dumps(sync)), 7 * 1024 * 1024)
        self.assertLess(sync["nextOffset"], sync["total"])
        rest = await self.api("inbox/sync", {"offset": sync["nextOffset"]})
        self.assertEqual(rest["nextOffset"], sync["total"])
