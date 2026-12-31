"""Only synthetic reports, a disposable database and loopback requests."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch

from feedback_service import admin_rpc, server, store


DIAG = dict(edition="source", access="on", paired=True, hasProjects=False)
META = dict(platform="windows", version="2.7.0", os="11")
FORM = dict(META, category="connection", stage="pair", result="failed", rating=0, text="手机配对后一直等待连接，无法进入。")
CLIENT = secrets.token_hex(16)


def event(name, client=CLIENT, **args):
    return dict(META, event=name, client=client) | args


class FeedbackStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "private"
        self.db = store.Store(self.folder)
        clock = patch("feedback_service.store.time.time", return_value=1800000000)
        self.now = clock.start()
        self.addCleanup(clock.stop)

    def submit(self, **kwargs):
        result = self.db.submit({**FORM, **kwargs})
        self.assertRegex(result["id"], "^[0-9a-f]{16}$")
        self.assertRegex(result["receipt"], "^[A-Za-z0-9_-]{43}$")
        return result

    def test_lifecycle_and_similarity(self):
        first = self.submit(diagnostic=DIAG)
        self.submit(text="手机配对后一直等待连接，无法进入首页。")
        other = self.submit(text="删除旧地址后列表没有更新")
        self.db.update({"id": first["id"], "status": "doing", "reply": "谢谢，正在复核。"})
        db = store.Store(self.folder)
        status = db.lookup({"receipt": first["receipt"]})
        self.assertEqual(status, dict(id=first["id"], status="doing", reply="谢谢，正在复核。", created=1800000000))
        public = db.listing(dict(status="doing", limit=1, offset=0))
        self.assertEqual(public["total"], 1)
        self.assertEqual(public["items"][0]["similar"], 1)
        self.assertEqual(public["items"][0]["diagnostic"], DIAG)
        self.assertEqual(public["items"][0]["text"], FORM["text"])
        self.assertEqual(db.stats({})["feedback"]["common"][0]["count"], 2)
        self.assertEqual(db.listing({"offset": 1, "limit": 1})["total"], 3)
        self.assertEqual(db.listing({})["items"][0]["id"], other["id"])
        self.assertNotIn(first["receipt"], json.dumps(public))
        self.assertNotIn(first["receipt"].encode(), db.path.read_bytes())
        self.assertEqual(db.lookup(dict(receipt=first["receipt"]), delete=True), {})
        with self.assertRaises(store.BadRequest):
            db.lookup(dict(receipt=first["receipt"]))
        self.assertEqual(db.listing({})["items"][1]["similar"], 0)

    def test_shape_and_privacy_guards(self):
        for changes in (dict(category="unknown"), dict(text="  "), dict(text="a"*1201),
                        dict(log="unrecognized"), dict(result=None), dict(version="1.2"),
                        dict(os="Windows"), dict(rating=True), dict(platform=[]), dict(stage={}),
                        dict(category="rating", rating=0), dict(diagnostic=None),
                        dict(diagnostic={**DIAG, "email": "x"}), dict(diagnostic={**DIAG, "paired": 1})):
            with self.subTest(keys=list(changes)), self.assertRaises(store.BadRequest):
                self.submit(**changes)
        for msg in ("查看 https://example.invalid/", "abc@example.org", "abc@example.invalid",
                    "Qitai://config", "配对码：12345678", "配对码是135790", "查看example.site打开", "example.xyz/a", "test 127.0.0.1", "fd00:1:2:3::4",
                    "Authorization: Bearer xyz", "密码：secret", "目录 C:\\private\\file",
                    "/home/demo/file", "Traceback (most recent call last)", "[DEBUG] secret",
                    "User-Agent: test", "Mozilla/5.0", "test\u202e", "text\udfff", CLIENT):
            with self.subTest(msg=msg), self.assertRaises(store.BadRequest):
                self.submit(text=msg)
        self.assertEqual(self.db.listing({})["total"], 0)
        first = self.submit(category="rating", rating=4, text="")
        self.submit(category="rating", rating=5, text="很好用")
        self.assertEqual(self.db.stats({})["feedback"]["averageRating"], 4.5)
        for changes in (dict(id=1), dict(status="pending"), dict(reply="https://example.invalid/")):
            with self.assertRaises(store.BadRequest):
                self.db.update({"id": first["id"], "reply": "", "status": "new", **changes})
        for f in (dict(offset=-1), dict(status="other"), dict(limit=101), dict(limit=True)):
            with self.assertRaises(store.BadRequest):
                self.db.listing(f)
        for item in (event("unknown"), event("launch", ip="test"), event("launch", client="123"),
                     event("return", os="eleven"), event("pair", project="secret")):
            with self.assertRaises(store.BadRequest):
                self.db.record(item)

    def test_ordered_funnel_daily_clients_and_retention(self):
        other = secrets.token_hex(16)
        session = self.db
        for name in ("open", "launch", "launch", "add", "pair", "open"):
            session.record(event(name))
        for name in ("launch", "pair_fail", "pair", "open"):
            session.record(event(name, other, platform="android", version="", os="14"))
        self.now.return_value += store.DAY
        session.record(event("return"))
        self.assertEqual(session.stats({})["retention"]["d1"]["base"], 0)
        self.now.return_value += store.DAY * 6
        session.record(event("launch", other, platform="android"))
        self.now.return_value += store.DAY
        stats = session.stats({})
        ev = stats["events"]
        self.assertEqual(len(stats["trend"]), 30)
        self.assertEqual(ev["clients"], 2)
        self.assertEqual(ev["total"], 12)
        self.assertEqual(ev["byEvent"]["launch"], 2)
        self.assertEqual(ev["byVersion"]["unknown"], 1)
        self.assertEqual(ev["byOS"]["14"], 1)
        self.assertEqual(ev["milestones"]["android"]["pair"], 1)
        self.assertEqual(ev["milestones"]["android"]["add"], 0)
        self.assertEqual([r["clients"] for r in stats["funnel"]], [2, 1, 1, 1])
        self.assertEqual(stats["trend"][-9]["newClients"], 2)
        self.assertEqual(stats["trend"][-9]["events"], 10)
        self.assertEqual(stats["trend"][-8]["clients"], 1)
        self.assertEqual(stats["trend"][-8]["newClients"], 0)
        self.assertEqual(stats["retention"], dict(d1=dict(base=2, returned=1), d7=dict(base=2, returned=1)))
        self.assertNotIn(CLIENT.encode(), session.path.read_bytes())
        self.assertNotIn(CLIENT, json.dumps(stats))
        for _ in range(2):
            session.forget({"client": other})
        self.assertEqual(session.stats({})["events"]["total"], 7)
        self.assertEqual(session.stats({})["retention"]["d7"]["returned"], 0)

    def test_concurrent_submissions_cannot_exceed_capacity(self):
        def send(n):
            try:
                self.db.submit({**FORM, "text": f"测试反馈{n}"})
                return 200
            except store.BadRequest as ex:
                return ex.status

        with patch.object(store, "MAX_FEEDBACK", 3), ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(send, range(10)))
        self.assertEqual(results.count(200), 3)
        self.assertEqual(results.count(503), 7)
        self.assertEqual(self.db.listing({})["total"], 3)

    def test_retention_and_hard_caps(self):
        with patch.object(store, "MAX_EVENTS", 1), patch.object(store, "MAX_FEEDBACK", 1):
            report = self.submit()
            self.db.record(event("launch"))
            with self.assertRaises(store.BadRequest):
                self.submit()
            with self.assertRaises(store.BadRequest):
                self.db.record(event("return"))
            self.now.return_value += store.EVENT_DAYS * store.DAY
            self.db.prune()
            self.assertEqual(self.db.stats({})["events"]["clients"], 0)
            self.assertEqual(self.db.listing({})["total"], 1)
            self.db.record(event("open"))
            self.now.return_value += (store.FEEDBACK_DAYS - store.EVENT_DAYS) * store.DAY
            self.db.prune()
            self.assertEqual(self.db.listing({})["total"], 0)
            with self.assertRaises(store.BadRequest):
                self.db.lookup({"receipt": report["receipt"]})
            self.submit()


class FeedbackHTTP(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = store.Store(root / "db")
        self.key = secrets.token_hex(32).encode()
        self.key_path = root / "admin.key"
        self.key_path.write_bytes(self.key + b"\n")
        self.key_path.chmod(0o600)
        self.public = self.start(domain="feedback.example.org")
        self.admin = self.start(admin_key=server.load_key(self.key_path))
        self.auth = {"Authorization": b"Bearer " + self.key}
        self.viewer = "203.0.113.7"
        self.agent = "FeedbackFixtureAgent"

    def start(self, **options):
        app = server.FeedbackServer(self.db, 0, **options)
        self.addCleanup(app.server_close)
        thread = threading.Thread(target=app.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(app.shutdown)
        self.assertEqual(app.server_address[0], "127.0.0.1")
        return app

    def call(self, route, data=None, code=200, *, method="POST", admin=False, headers=None):
        s = self.admin if admin else self.public
        h = {"Host": s.host}
        if not admin:
            h.update({"X-Forwarded-Proto": "https", "CF-Connecting-IP": self.viewer, "User-Agent": self.agent})
        h.update(headers or {})
        raw = data if type(data) is bytes or data is None else json.dumps(data).encode()
        if data is not None:
            h.setdefault("Content-Type", "application/json")
        with contextlib.closing(http.client.HTTPConnection(*s.server_address, timeout=4)) as conn:
            conn.request(method, route, raw, headers=h)
            result = conn.getresponse()
            body = result.read()
            self.assertEqual(result.status, code, (route, body[:100]))
            self.assertNotIn("Set-Cookie", result.headers)
            self.assertIn("no-store", result.headers["Cache-Control"])
            if result.headers.get_content_type() == "application/json" and body:
                body = json.loads(body)
                self.assertEqual(body["ok"], code == 200)
            return body, result.headers

    def test_assets_and_separation(self):
        for path in server.ASSETS:
            body, headers = self.call(path, method="GET")
            self.assertGreater(len(body), 0)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.call("/health", method="GET")
        self.call("/health", method="GET", code=403, headers={"Host": "other.example.invalid"})
        self.call("/health", method="GET", code=403, headers={"X-Forwarded-Proto": "http"})
        for path in ("/../store.py", "/admin", "/app.js?x=1", "/feedback.sqlite3", "/admin.key"):
            self.call(path, method="GET", code=404)
        self.call("/v1/admin/list", {}, code=404)
        self.call("/v1/admin/list", {}, code=403, headers=self.auth)
        self.call("/v1/admin/list", {}, code=401, admin=True)
        self.call("/v1/admin/list", {}, code=401, admin=True,
                  headers={**self.auth, "Origin": self.public.origin})
        self.call("/v1/admin/list", {}, code=401, admin=True, headers={"Authorization": "Bearer wrong"})
        self.call("/v1/feedback", FORM, code=404, admin=True, headers=self.auth)
        self.call("/v1/feedback", FORM, code=403, headers={"Origin": "https://other.invalid"})
        self.call("/v1/feedback", FORM, code=403, headers={"Sec-Fetch-Site": "cross-site"})
        self.call("/v1/feedback", FORM, code=415, headers={"Content-Type": "text/plain"})
        self.call("/v1/feedback", FORM, code=400, headers={"Content-Encoding": "gzip"})
        self.call("/v1/feedback", b" " * (server.MAX_BODY + 1), code=413)
        self.call("/v1/feedback", b'{"category":"x","category":"y"}', code=400)
        self.call("/v1/feedback", b'[]', code=400)
        duplicate = b'{"category":"problem",' + json.dumps(FORM).encode()[1:]
        self.call("/v1/feedback", duplicate, code=400)
        self.assertEqual(self.db.listing({})["total"], 0)

    def test_receipt_and_admin_rpc(self):
        def rpc(action, **kwargs):
            packet = json.dumps(dict(action=action, data=kwargs)).encode()
            return admin_rpc.dispatch(packet, self.key_path, self.admin.server_port)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), contextlib.redirect_stdout(buf):
            result, h = self.call("/v1/feedback", FORM, headers={"Origin": self.public.origin})
            self.assertNotIn("Access-Control-Allow-Origin", h)
            self.assertEqual(set(result), {"ok", "id", "receipt"})
            key = {"receipt": result["receipt"]}
            self.call("/v1/status", {"receipt": secrets.token_urlsafe(32)}, code=404)
            self.call("/v1/status", {"id": result["id"]}, code=400)
            listed = rpc("list", limit=10)
            self.assertEqual(listed["total"], 1)
            self.assertNotIn("receipt", listed["items"][0])
            self.assertEqual(rpc("stats")["feedback"]["total"], 1)
            self.assertFalse(rpc("remove")["ok"])
            self.assertFalse(rpc("stats", extra="field")["ok"])
            self.assertTrue(rpc("update", id=result["id"], status="fixed", reply="更新后请重试")["ok"])
            record = self.call("/v1/status", key)[0]
            self.assertEqual(record["status"], "fixed")
            self.assertEqual(record["reply"], "更新后请重试")
            self.assertNotIn("text", record)
            self.call("/v1/delete", key)
            self.call("/v1/status", key, code=404)
            self.assertFalse(rpc("list")["items"])
        for value in (self.key, result["receipt"].encode(), self.viewer.encode(), self.agent.encode()):
            self.assertNotIn(value, buf.getvalue().encode())
            self.assertNotIn(value, self.db.path.read_bytes())

    def test_event_cors_and_retraction(self):
        h = {"Origin": "https://client.example.org"}
        policy = {**h, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
        for route in ("/v1/event", "/v1/forget"):
            _, hdr = self.call(route, method="OPTIONS", code=204, headers=policy)
            self.assertEqual(hdr["Access-Control-Allow-Origin"], "*")
            self.assertNotIn("Access-Control-Allow-Credentials", hdr)
        self.call("/v1/feedback", method="OPTIONS", code=403, headers=policy)
        self.call("/v1/event", event("open"), code=403, headers={**h, "Cookie": "extra=1"})
        _, hdr = self.call("/v1/event", event("open"), headers=h)
        self.assertEqual(hdr["Access-Control-Allow-Origin"], "*")
        self.assertEqual(self.db.stats({})["events"]["total"], 1)
        self.call("/v1/forget", dict(client=CLIENT), headers=h)
        self.assertEqual(self.db.stats({})["events"]["total"], 0)

    def test_throttling_and_anonymous_buckets(self):
        for _ in range(10):
            self.call("/v1/feedback", FORM)
        self.call("/v1/feedback", FORM, code=429)
        self.call("/v1/feedback", FORM, headers={"CF-Connecting-IP": "203.0.113.99"})
        self.assertNotIn(self.viewer, repr(self.public.budget.by_source))
        self.assertEqual(self.db.listing({})["total"], 11)


if __name__ == "__main__":
    unittest.main()
