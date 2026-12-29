"""Use synthetic issues and a disposable relay. No real user data or webhook required."""
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from aiohttp.test_utils import TestServer, TestClient

import relay
import server


class MessageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "data.sqlite3"

    def fixture(self):
        day = date.today().isoformat()
        meta = dict(date=day, created_at=datetime.now(timezone.utc).isoformat(), anchor="回归简报",
                    concept={"name": "课题", "essence": "例子"}, action={"experiment": "试一试"})
        card = dict(title="新闻", fact="例子", channel="enterprise", url="https://example.org/",
                    insight="观察", evidence=["never export"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
              CREATE TABLE strategy_issues(day,data,note);
              CREATE TABLE strategy_picks(day,item,position);
              CREATE TABLE intel_items(id,card_json);
              CREATE TABLE knowledge_cards(id,kind,deleted_at,source_key,original_json,favorite,updated_at);
              INSERT INTO knowledge_cards VALUES(3,'news',null,'news:foo','{"item_id":9}',0,'old');
            """)
            db.execute("INSERT INTO strategy_issues VALUES(?,?,?)", (day, json.dumps(meta), "never export"))
            db.execute("INSERT INTO strategy_picks VALUES(?,9,1)", (day,))
            db.execute("INSERT INTO intel_items VALUES(9,?)", (json.dumps(card),))

    async def test_adapter(self):
        self.fixture()
        hub = server.Hub(self.root)
        before = self.path.read_bytes()
        data = dict(kind="strategy", path=str(self.path), name="日报", writeFavorites=True)
        result = await hub.messages.handle("center/source", data, True)
        key = result["feeds"][0]["id"]
        self.assertEqual(1, result["feeds"][0]["added"])
        with self.assertRaises(ValueError):
            await hub.messages.handle("center/source", data, True)
        feed = await hub.inbox.list(local=False)
        self.assertEqual(1, feed["unread"])
        self.assertNotIn("never export", json.dumps(feed))
        item = feed["items"][0]
        await hub.inbox.update(item["id"], {"read": True, "saved": True})
        self.assertEqual(before, self.path.read_bytes())
        change = dict(id=item["id"], index=1, favorite=True)
        with self.assertRaises(ValueError):
            await hub.messages.handle("brief/mark", dict(change, index=5), False)
        await hub.messages.handle("brief/mark", change, False)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual((1,), db.execute("SELECT favorite FROM knowledge_cards").fetchone())
        hub = server.Hub(self.root)
        await hub.messages.start()
        try:
            result = await hub.messages.handle("center/refresh", {"id": key}, True)
            self.assertEqual(0, result["feeds"][0]["added"])
            state = await hub.inbox.list()
            self.assertEqual(1, state["total"])
            self.assertEqual(0, state["unread"])
            self.assertTrue(state["items"][0]["saved"])
            self.assertTrue(state["items"][0]["content"]["sections"][0]["items"][0]["favorite"])
            await hub.messages.handle("center/remove", {"id": key}, True)
            with self.assertRaises(ValueError):
                await hub.messages.handle("brief/mark", change, False)
        finally:
            await hub.messages.close()

    async def test_relay(self):
        keys = await relay.init(self.root)
        with self.assertRaises(FileExistsError):
            await relay.init(self.root)
        self.assertNotIn(keys["device"], (self.root / "relay.json").read_text())
        writer = {"X-Qitai": "1", "Authorization": "Bearer " + keys["writer"]}
        reader = {"X-Qitai": "1", "X-Device": keys["device"]}
        async with TestClient(TestServer(relay.application(self.root))) as client:
            async def post(action, headers, **data):
                return await client.post("/api/inbox/" + action, headers=headers, json=data)
            self.assertEqual(401, (await post("sync", writer)).status)
            self.assertEqual(401, (await post("push", reader)).status)
            self.assertEqual(404, (await post("token", reader)).status)
            self.assertEqual(403, (await post("sync", {**reader, "Origin": "https://example.org"})).status)
            payload = dict(title="Relay", content="Test", externalId="daily")
            sent = await (await post("push", writer, **payload)).json()
            self.assertFalse(sent["duplicate"])
            self.assertTrue((await (await post("push", writer, **payload)).json())["duplicate"])
            pending = await (await post("sync", reader)).json()
            self.assertEqual(sent["id"], pending["items"][0]["id"])
            self.assertEqual(200, (await post("update", reader, id=sent["id"], read=True)).status)
            self.assertEqual(0, (await (await post("sync", reader)).json())["unread"])
