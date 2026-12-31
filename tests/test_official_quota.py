"""Isolated SQLite and loopback HTTP tests. No actual cloud or user credentials."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from unittest.mock import patch

from control.http_server import PilotServer, load_key
from official_quota import Quota, QuotaConflict, QuotaExceeded, QuotaUnavailable


def lease(number):
    return f"{number:032x}"


class Quotas(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.sqlite3"
        self.q = Quota(self.db)
        clock = patch("official_quota.time.time", return_value=1_800_000_000)
        self.now = clock.start()
        self.addCleanup(clock.stop)

    def test_bounds(self):
        for ttl, limit in ((59, 1), (7201, 1), (60.0, 1), (60, 11), (60, True), (60, 0), (60, "1")):
            with self.subTest(ttl=ttl, limit=limit), self.assertRaises(ValueError):
                self.q.acquire("pilot", lease(1), ttl, limit)
        for owner, key in (("other", lease(1)), ("pilot", []), ("pilot", "A" * 32),
                           ("pilot", "a" * 33), ("pilot", "b" * 31), ("pilot", None)):
            with self.subTest(owner=owner, key=key), self.assertRaises(ValueError):
                self.q.acquire(owner, key, 60, 1)
        self.assertIsNone(self.q.acquire("pilot", lease(1), 60, 1))
        self.assertIsNone(self.q.acquire("pilot", lease(2), 7200, 10))

    def test_release_and_replay(self):
        self.q.acquire("pilot", lease(1), 60, 1)
        with self.assertRaises(ValueError):
            self.q.release("other", lease(1))
        self.q.renew("pilot", lease(1))
        self.q.release("pilot", lease(1))
        self.q.release("pilot", lease(1))
        self.q.release("pilot", lease(2))
        with self.assertRaises(QuotaConflict):
            self.q.renew("pilot", lease(1))
        self.now.return_value += 86401
        with self.assertRaises(QuotaConflict):
            Quota(self.db).acquire("pilot", lease(1), 300, 2)

    def test_rolling_budget_across_restart(self):
        for i in range(10):
            self.q.acquire("pilot", lease(i), 60, 1)
            self.q.release("pilot", lease(i))
            self.now.return_value += 1
        self.now.return_value += 86400 - 11
        q = Quota(self.db)
        with self.assertRaises(QuotaExceeded):
            q.acquire("pilot", lease(11), 60, 1)
        self.now.return_value += 1
        q.acquire("pilot", lease(11), 60, 1)
        with self.assertRaises(QuotaExceeded):
            self.q.acquire("pilot", lease(12), 60, 1)

    def test_heartbeat_deadline(self):
        self.q.acquire("pilot", lease(1), 60, 1)
        self.q.acquire("pilot", lease(2), 60, 1)
        self.now.return_value += 89
        self.q.renew("pilot", lease(1))
        with self.assertRaises(QuotaExceeded):
            self.q.acquire("pilot", lease(3), 60, 1)
        self.now.return_value += 1
        with self.assertRaises(QuotaConflict):
            self.q.renew("pilot", lease(2))
        self.q.acquire("pilot", lease(3), 60, 1)
        self.q.renew("pilot", lease(1))

    def test_absolute_deadline_and_clock_rollback(self):
        self.q.acquire("pilot", lease(1), 60, 1)
        self.now.return_value -= 1
        with self.assertRaises(QuotaUnavailable):
            self.q.renew("pilot", lease(1))
        self.now.return_value += 1
        for _ in range(15):
            self.now.return_value += 60
            self.q.renew("pilot", lease(1))
        self.now.return_value += 60
        with self.assertRaises(QuotaConflict):
            self.q.renew("pilot", lease(1))

    def test_concurrent_connections(self):
        def allocate(number):
            try:
                Quota(self.db).acquire("pilot", lease(number), 300, 1)
                return 1
            except QuotaExceeded:
                return 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(allocate, range(12))), 2)

    def test_invalid_storage_is_unavailable(self):
        other = self.db.with_name("corrupt.sqlite3")
        other.write_bytes(b"invalid")
        with self.assertRaises(QuotaUnavailable):
            Quota(other)


class LoopbackAPI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.key_file = folder / "owner.key"
        self.key = secrets.token_hex(32)
        self.key_file.write_bytes((self.key + "\n").encode())
        self.key_file.chmod(0o600)
        self.srv = PilotServer(0, Quota(folder / "pilot.sqlite3"), self.key_file)
        self.addCleanup(self.srv.server_close)
        thread = threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.srv.shutdown)
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        self.create = {"lease": lease(1), "ttl": 60, "limit": 1}

    def call(self, action, status, data, headers=None, method="POST"):
        client = http.client.HTTPConnection(*self.srv.server_address, timeout=5)
        try:
            h = {"Content-Type": "application/json", "Authorization": "Bearer " + self.key}
            h.update(headers or {})
            body = data if isinstance(data, bytes) else json.dumps(data).encode()
            client.request(method, "/v1/" + action, body, headers=h)
            reply = client.getresponse()
            self.assertEqual(reply.status, status)
            self.assertEqual(reply.getheader("Cache-Control"), "no-store")
            self.assertEqual(json.loads(reply.read()), {"ok": status == 200})
        finally:
            client.close()

    def test_auth_and_message_shape(self):
        self.call("acquire", 401, self.create, {"Authorization": "Bearer " + secrets.token_hex(32)})
        self.call("acquire", 400, self.create, {"Origin": "https://guest.invalid"})
        self.call("acquire?debug=1", 404, self.create)
        self.call("acquire", 415, self.create, {"Content-Type": "text/plain"})
        self.call("acquire", 413, b" " * 513)
        self.call("acquire", 400, b'{"lease":1,"lease":2}')
        self.call("acquire", 400, b'[]')
        self.call("acquire", 400, dict(self.create, owner="other"))
        self.call("acquire", 400, dict(self.create, limit=True))
        self.call("acquire", 400, dict(self.create, url="http://example.invalid/"))
        self.call("acquire", 200, self.create)

    def test_key_and_switch(self):
        self.key_file.write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            load_key(self.key_file)
        self.call("acquire", 200, self.create)
        self.srv.disabled.touch()
        self.call("acquire", 503, dict(self.create, lease=lease(2)))
        self.call("renew", 503, {"lease": lease(1)})
        self.call("release", 200, {"lease": lease(1)})

    def test_quota_and_release(self):
        self.call("acquire", 200, self.create)
        self.call("acquire", 409, self.create)
        self.call("renew", 200, {"lease": lease(1)})
        self.call("acquire", 200, dict(self.create, lease=lease(2)))
        self.call("acquire", 429, dict(self.create, lease=lease(3)))
        self.call("release", 200, {"lease": lease(1)})
        self.call("renew", 409, {"lease": lease(1)})
        self.call("acquire", 200, dict(self.create, lease=lease(3)))

    def test_rate_limit(self):
        with patch("control.http_server.time.monotonic", return_value=1000):
            for _ in range(60):
                self.assertTrue(self.srv.permit())
            self.call("acquire", 429, self.create)
        with patch("control.http_server.time.monotonic", return_value=1060):
            self.assertTrue(self.srv.permit())


if __name__ == "__main__":
    unittest.main()
