"""Single-owner pilot quotas. No secrets, project identifiers or visitor data."""
from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3
import time


MAX_ACTIVE = 2
MAX_DAILY = 10
GRACE = 90
SETUP = 900


class QuotaExceeded(ValueError):
    """The active or rolling daily budget has been exhausted."""


class QuotaConflict(ValueError):
    """A lease identifier was reused or its heartbeat expired."""


class QuotaUnavailable(ValueError):
    """The durable state cannot safely be read or updated."""


class Quota:
    """A lease needs a fresh heartbeat AND a valid absolute expiry.

    Retain successful lease IDs even after the 24 h window closes to reject
    replays. At most ten rows a day can be inserted. BEGIN IMMEDIATE serializes
    the budget check and insert across processes, including SSH invocations.
    """

    def __init__(self, path: Path):
        self.path = Path(path).absolute()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            raise QuotaUnavailable("无法初始化分享配额目录。") from None
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS pilot_leases(
                id TEXT PRIMARY KEY, issued INTEGER NOT NULL,
                deadline INTEGER NOT NULL, active_until INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS by_time ON pilot_leases(issued)")
            db.execute("""CREATE TABLE IF NOT EXISTS pilot_clock(
                id INTEGER PRIMARY KEY, seen INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO pilot_clock VALUES(1, 0)")

    @contextmanager
    def _transaction(self):
        try:
            if self.path.is_symlink():
                raise QuotaUnavailable("配额数据库不能是符号链接。")
            with closing(sqlite3.connect(self.path, timeout=2, isolation_level=None)) as db:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.commit()
        except (OSError, sqlite3.Error):
            raise QuotaUnavailable("分享配额暂时不可用。") from None

    @staticmethod
    def _validate(owner, lease):
        if (owner != "pilot" or not isinstance(lease, str)
                or not re.fullmatch("[0-9a-f]{32}", lease)):
            raise ValueError("分享租约无效。")

    @staticmethod
    def _now(db):
        # An administrator must restore time after a backwards clock jump.
        now = int(time.time() * 1000)
        if now < db.execute("SELECT seen FROM pilot_clock WHERE id=1").fetchone()[0]:
            raise QuotaUnavailable("请检查授权服务系统时间。")
        db.execute("UPDATE pilot_clock SET seen=? WHERE id=1", (now,))
        return now

    def acquire(self, owner: str, lease: str, ttl: int, limit: int) -> None:
        self._validate(owner, lease)
        if type(ttl) is not int or not 60 <= ttl <= 7200:
            raise ValueError("内测分享时长为 1 至 120 分钟。")
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValueError("内测分享限 1 至 10 位访客。")
        with self._transaction() as db:
            now = self._now(db)
            if db.execute("SELECT 1 FROM pilot_leases WHERE id=?", (lease,)).fetchone():
                raise QuotaConflict("分享租约已使用。")
            recent = db.execute(
                "SELECT active_until FROM pilot_leases WHERE issued>?", (now - 86400000,)
            ).fetchall()
            if len(recent) >= MAX_DAILY:
                raise QuotaExceeded("内测期间每 24 小时最多创建 10 条分享。")
            if sum(until > now for (until,) in recent) >= MAX_ACTIVE:
                raise QuotaExceeded("内测期间最多同时开放 2 条分享，请先撤销旧链接。")
            db.execute("INSERT INTO pilot_leases VALUES(?,?,?,?)",
                       (lease, now, now + (SETUP + ttl) * 1000, now + GRACE * 1000))

    def renew(self, owner: str, lease: str) -> None:
        self._validate(owner, lease)
        with self._transaction() as db:
            now = self._now(db)
            changed = db.execute(
                """UPDATE pilot_leases SET active_until=min(deadline, ?)
                   WHERE id=? AND active_until>? AND deadline>?""",
                (now + GRACE * 1000, lease, now, now))
            if changed.rowcount != 1:
                raise QuotaConflict("分享租约已失效。")

    def release(self, owner: str, lease: str) -> None:
        self._validate(owner, lease)
        with self._transaction() as db:
            db.execute("UPDATE pilot_leases SET active_until=0 WHERE id=?", (lease,))
