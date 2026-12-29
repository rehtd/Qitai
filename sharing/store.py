"""Persistent station. All mutations are transactions, publish commits are idempotent."""
from contextlib import contextmanager
import hashlib
import hmac
from pathlib import Path
import secrets
import sqlite3
import time

from .protocol import (HEX, MIB, decode, encoded, ident, number, ordinary, preview_type, read_json,
                       require, summary, text, token, token_hash, verify)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invites(digest TEXT PRIMARY KEY,expires INTEGER NOT NULL,label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owners(id TEXT PRIMARY KEY,label TEXT NOT NULL,secret TEXT NOT NULL UNIQUE,
    pin TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS works(id TEXT PRIMARY KEY,owner TEXT NOT NULL,secret TEXT NOT NULL,
    salt TEXT NOT NULL,password TEXT NOT NULL,expires INTEGER NOT NULL,slots INTEGER NOT NULL,
    download INTEGER NOT NULL,follow INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,
    generation INTEGER NOT NULL DEFAULT 1,current TEXT NOT NULL,version INTEGER NOT NULL,
    changed INTEGER NOT NULL,summary BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS by_owner ON works(owner, changed);
CREATE TABLE IF NOT EXISTS versions(work TEXT NOT NULL,hash TEXT NOT NULL,revision INTEGER NOT NULL,
    package BLOB NOT NULL,summary BLOB NOT NULL,PRIMARY KEY(work,hash),UNIQUE(work,revision));
CREATE TABLE IF NOT EXISTS visitors(work TEXT NOT NULL,secret TEXT NOT NULL,created INTEGER NOT NULL,
    PRIMARY KEY(work,secret));
CREATE TABLE IF NOT EXISTS pending(work TEXT PRIMARY KEY,owner TEXT NOT NULL,hash TEXT NOT NULL,
    package BLOB NOT NULL,options BLOB NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS objects(owner TEXT NOT NULL,hash TEXT NOT NULL,bytes INTEGER NOT NULL,
    stored INTEGER NOT NULL,PRIMARY KEY(owner,hash));
CREATE TABLE IF NOT EXISTS assets(work TEXT NOT NULL,owner TEXT NOT NULL,version TEXT NOT NULL,
    hash TEXT NOT NULL,bytes INTEGER NOT NULL,live INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(work,version,hash));
CREATE INDEX IF NOT EXISTS object_users ON assets(owner,hash);
CREATE TABLE IF NOT EXISTS daily(owner TEXT NOT NULL,day INTEGER NOT NULL,bytes INTEGER NOT NULL,
    PRIMARY KEY(owner,day));
CREATE TABLE IF NOT EXISTS reports(work TEXT NOT NULL,version TEXT NOT NULL,ts INTEGER NOT NULL,
    PRIMARY KEY(work, version));
CREATE TABLE IF NOT EXISTS events(work TEXT NOT NULL,ts INTEGER NOT NULL,event TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_work ON events(work,ts);
"""


def now():
    return int(time.time())


def _expires(ttl):
    number(ttl, 0, 365 * 86400)
    require(ttl == 0 or ttl >= 60, "有效期可选 1 分钟到 365 天，或长期有效。")
    return now() + ttl if ttl else 0


def _password(value, salt):
    return hashlib.pbkdf2_hmac("sha256", value.encode("utf8"), bytes.fromhex(salt), 600_000).hex()


def policy(data):
    require(isinstance(data, dict))
    raw = text(data.get("password", ""), 64)
    require(not raw or len(raw) >= 8, "访问密码至少需要 8 个字符。")
    salt = secrets.token_hex(16) if raw else ""
    _expires(data.get("ttl"))
    return dict(secret=ident(data.get("secret"), HEX), salt=salt,
                password=_password(raw, salt) if salt else "", ttl=data["ttl"],
                slots=number(data.get("slots", 0), 0, 10000),
                download=data.get("download") is True, follow=data.get("follow") is True)


def _event(db, work, event):
    db.execute("INSERT INTO events VALUES(?,?,?)", (work, now(), event))
    db.execute("DELETE FROM events WHERE work=? AND rowid NOT IN "
               "(SELECT rowid FROM events WHERE work=? ORDER BY rowid DESC LIMIT 40)", (work, work))


def _active(row):
    return bool(row and not row["revoked"] and (not row["expires"] or row["expires"] > now()))


def _flags(row):
    return dict(expires=row["expires"], slots=row["slots"], password=bool(row["salt"]),
                download=bool(row["download"]), follow=bool(row["follow"]))


class StationStore:
    def __init__(self, root, *, quota=8192*MIB, traffic=16384*MIB, total=32768*MIB, daily=65536*MIB):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.quota = number(quota, 1, 1 << 48)
        self.traffic = number(traffic, 1, 1 << 48)
        self.daily = number(daily, 1, 1 << 48)
        self.total = number(total, 1, 1 << 48)
        self.path = self.root / "station.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def invite(self, name, seconds=900):
        code = token()
        with self.db(True) as db:
            db.execute("DELETE FROM invites WHERE expires<=?", (now(),))
            db.execute("INSERT INTO invites VALUES(?,?,?)",
                       (token_hash(code), now()+number(seconds, 60, 86400), text(name, 80, True)))
        return code

    def bind(self, code, pin):
        require(len(decode(pin, 256)) == 91, "发布身份无效。")
        secret, owner = token(), secrets.token_hex(12)
        with self.db(True) as db:
            key = token_hash(code)
            row = db.execute("SELECT label FROM invites WHERE digest=? AND expires>?", (key, now())).fetchone()
            require(row, "绑定码错误、过期或已使用，请申请新的绑定码。")
            db.execute("DELETE FROM invites WHERE digest=?", (key,))
            db.execute("INSERT INTO owners(id,label,secret,pin) VALUES(?,?,?,?)",
                       (owner, row["label"], token_hash(secret), pin))
            return dict(owner=owner, label=row["label"], token=secret)

    def disable(self, owner):
        with self.db(True) as db:
            require(db.execute("UPDATE owners SET active=0 WHERE id=?", (ident(owner),)).rowcount == 1)
            db.execute("UPDATE works SET revoked=1,generation=generation+1 WHERE owner=?", (owner,))
            db.execute("DELETE FROM visitors WHERE work IN (SELECT id FROM works WHERE owner=?)", (owner,))
            db.execute("UPDATE pending SET expires=0 WHERE owner=?", (owner,))

    def owner(self, value):
        with self.db() as db:
            row = db.execute("SELECT id FROM owners WHERE secret=? AND active=1", (token_hash(value),)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _pin(db, owner):
        row = db.execute("SELECT pin FROM owners WHERE id=? AND active=1", (owner,)).fetchone()
        require(row, "该发布身份不可用。")
        return row[0]

    def blob(self, owner, sha):
        return self.root / "objects" / ident(owner) / ident(sha, HEX)

    def _present(self, owner, sha, size):
        try:
            info = self.blob(owner, sha).lstat()
            return ordinary(info) and info.st_size == size
        except FileNotFoundError:
            return False

    def _usage(self, db, owner):
        stored = db.execute("SELECT COALESCE(SUM(bytes),0) FROM objects WHERE owner=?", (owner,)).fetchone()[0]
        out = db.execute("SELECT bytes FROM daily WHERE owner=? AND day=?", (owner, now()//86400)).fetchone()
        return dict(storage=stored, quota=self.quota, outbound=out[0] if out else 0, dailyLimit=self.traffic)

    def _capacity(self, db, owner):
        # Reserve both committed and pending objects. Reusing a digest never
        # reveals whether a different author has the same file.
        row = db.execute("""SELECT COALESCE(SUM(bytes),0),
                COALESCE(SUM(CASE WHEN owner=? THEN bytes ELSE 0 END),0),COUNT(*)
                FROM (SELECT owner,hash,MAX(bytes) AS bytes FROM (
                SELECT owner,hash,bytes FROM assets UNION ALL SELECT owner,hash,bytes FROM objects)
                GROUP BY owner,hash)""", (owner,)).fetchone()
        require(row[0] <= self.total and row[1] <= self.quota and row[2] <= 500000,
                "分享站空间或文件数已达上限，请清理旧副本或联系站点管理员。")

    def begin(self, owner, data):
        work = ident(data.get("work"))
        package = data.get("package")
        with self.db() as db:
            pin = self._pin(db, owner)
        info, sha = verify(package, work, pin)
        opts = policy(data.get("policy")) if info["revision"] == 1 else {}
        with self.db(True) as db:
            self._pin(db, owner)
            row = db.execute("SELECT * FROM works WHERE id=?", (work,)).fetchone()
            if row:
                require(row["owner"] == owner and not row["revoked"], "该链接已撤销或不属于当前发布身份。")
                if row["current"] == sha:
                    return dict(hash=sha, missing=[], committed=True)
                require(_active(row), "分享已过期，请先延期。")
                require(row["follow"] and row["version"]+1 == info["revision"]
                        and read_json(row["summary"])["kind"] == info["kind"],
                        "请刷新分享状态，只能向跟随版本的链接发布同类内容。")
                require(row["version"] < 200, "该链接已保留 200 版，请新建分享。")
            else:
                require(info["revision"] == 1, "分享已删除或版本不符。")
                require(db.execute("SELECT COUNT(*) FROM works WHERE owner=?", (owner,)).fetchone()[0] < 200,
                        "单个发布身份最多保留 200 条链接。")
            if info["kind"] == "files" and not (row["download"] if row else opts["download"]):
                require(any(preview_type(r["path"]) for r in info["files"]),
                        "这些文件不支持预览，请开放下载或改用可预览的格式。")
            pending = db.execute("SELECT * FROM pending WHERE work=?", (work,)).fetchone()
            if pending:
                require(pending["owner"] == owner)
                db.execute("DELETE FROM assets WHERE work=? AND live=0", (work,))
            else:
                require(db.execute("SELECT COUNT(*) FROM pending WHERE owner=?", (owner,)).fetchone()[0] < 12,
                        "待发布版本过多，请完成已有任务或稍后重试。")
            db.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?,?,?,?)",
                       (work, owner, sha, encoded(package), encoded(opts), now()+86400))
            files = {r["sha256"]: r["size"] for r in info["files"]}
            db.executemany("INSERT INTO assets(work,owner,version,hash,bytes) VALUES(?,?,?,?,?)",
                           ((work, owner, sha, key, size) for key, size in files.items()))
            self._capacity(db, owner)
            stored = {r[0] for r in db.execute(
                "SELECT hash FROM objects WHERE owner=? AND hash IN (SELECT hash FROM assets WHERE work=? AND version=?)",
                (owner, work, sha))}
            missing = [key for key, size in files.items()
                       if key not in stored or not self._present(owner, key, size)]
            return dict(hash=sha, missing=missing, committed=False)

    def abort(self, owner, work, version):
        # Never discard a newer upload or a release which won the commit race.
        with self.db(True) as db:
            self._pin(db, owner)
            active = db.execute("SELECT owner FROM works WHERE id=?", (work,)).fetchone()
            if active:
                require(active[0] == owner)
            db.execute("DELETE FROM pending WHERE owner=? AND work=? AND hash=?", (owner, work, version))
            db.execute("DELETE FROM assets WHERE owner=? AND work=? AND version=? AND live=0",
                       (owner, work, version))
            return {"published": bool(active)}

    def expected(self, owner, work, version, key):
        with self.db() as db:
            self._pin(db, owner)
            return self._expected(db, owner, work, version, key)

    @staticmethod
    def _expected(db, owner, work, version, key):
        row = db.execute("""SELECT a.bytes FROM assets a JOIN pending p ON
            p.work=a.work AND p.hash=a.version WHERE p.expires>?
            AND a.owner=? AND a.work=? AND a.version=? AND a.hash=? AND a.live=0""",
            (now(), owner, work, version, key)).fetchone()
        require(row, "发布任务已变更，请重新核对清单。")
        return row[0]

    def put(self, owner, work, version, key, tmp, actual):
        with self.db(True) as db:
            self._pin(db, owner)
            size = self._expected(db, owner, work, version, key)
            require(actual == key and tmp.stat().st_size == size, "文件内容校验失败。")
            path = self.blob(owner, key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.replace(path)
            db.execute("INSERT OR REPLACE INTO objects VALUES(?,?,?,?)", (owner, key, size, now()))

    def commit(self, owner, work, version):
        with self.db(True) as db:
            pin = self._pin(db, owner)
            last = db.execute("SELECT * FROM works WHERE id=? AND owner=?", (work, owner)).fetchone()
            if last and last["current"] == version and not last["revoked"]:
                return dict(hash=version, revision=last["version"])
            p = db.execute("SELECT * FROM pending WHERE work=? AND owner=? AND hash=? AND expires>?",
                           (work, owner, version, now())).fetchone()
            require(p, "没有待提交的版本，请重新发布。")
            pkg = read_json(p["package"])
            info, sha = verify(pkg, work, pin)
            require(sha == version)
            rows = db.execute("""SELECT a.hash,a.bytes,o.bytes FROM assets a LEFT JOIN objects o ON
                o.owner=a.owner AND a.hash=o.hash WHERE a.work=? AND a.version=?""", (work, version)).fetchall()
            require(len(rows) == len({r["sha256"] for r in info["files"]})
                    and all(r[1] == r[2] and self._present(owner, r[0], r[1]) for r in rows),
                    "尚有文件没有上传完成，当前版本未改变。")
            short = encoded(summary(info))
            if last:
                require(_active(last) and last["follow"] and last["version"]+1 == info["revision"],
                        "链接已撤销或版本冲突。")
                db.execute("UPDATE works SET current=?,version=version+1,changed=?,summary=? WHERE id=?",
                           (version, now(), short, work))
            else:
                require(info["revision"] == 1)
                require(db.execute("SELECT COUNT(*) FROM works WHERE owner=?", (owner,)).fetchone()[0] < 200,
                        "单个发布身份最多保留 200 条链接。")
                opt = read_json(p["options"])
                db.execute("""INSERT INTO works(id,owner,secret,salt,password,expires,slots,
                    download,follow,current,version,changed,summary) VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (work, owner, opt["secret"], opt["salt"], opt["password"], _expires(opt["ttl"]),
                     opt["slots"], opt["download"], opt["follow"], version, now(), short))
            db.execute("INSERT INTO versions VALUES(?,?,?,?,?)",
                       (work, version, info["revision"], p["package"], short))
            db.execute("UPDATE assets SET live=1 WHERE work=? AND version=?", (work, version))
            db.execute("DELETE FROM pending WHERE work=?", (work,))
            _event(db, work, "发布版本 " + str(info["revision"]))
            return dict(hash=version, revision=info["revision"])

    def listing(self, owner):
        with self.db() as db:
            self._pin(db, owner)
            rows = db.execute("""SELECT w.*,
                (SELECT COUNT(*) FROM visitors v WHERE v.work=w.id) AS visits
                FROM works w WHERE w.owner=? ORDER BY changed DESC, rowid DESC""", (owner,))
            items = [dict(**read_json(r["summary"]), **_flags(r), visitors=r["visits"], changed=r["changed"],
                          hash=r["current"], secretHash=r["secret"], state="revoked" if r["revoked"] else "active" if _active(r) else "expired")
                     for r in rows]
            return dict(items=items, usage=self._usage(db, owner))

    def history(self, owner, work):
        with self.db() as db:
            require(db.execute("SELECT 1 FROM works WHERE id=? AND owner=?", (work, owner)).fetchone())
            releases = [read_json(r[0]) for r in db.execute(
                "SELECT summary FROM versions WHERE work=? ORDER BY revision DESC", (work,))]
            events = [dict(r) for r in db.execute(
                "SELECT ts,event FROM events WHERE work=? ORDER BY rowid DESC", (work,))]
            return dict(releases=releases, events=events)

    def report(self, work, version, bearer):
        # One flag per release, no free-form text, device name or contact details.
        with self.db(True) as db:
            row = self._access(db, work, token_hash(bearer))
            require(_active(row) and row["current"] == version)
            if db.execute("INSERT OR IGNORE INTO reports VALUES(?,?,?)", (work, version, now())).rowcount:
                _event(db, work, "访客请求管理员复核")

    def manage(self, owner, work, data, *, admin=False):
        action = data.get("action")
        with self.db(True) as db:
            if not admin or action != "delete":
                self._pin(db, owner)
            row = db.execute("SELECT * FROM works WHERE id=? AND owner=?", (work, owner)).fetchone()
            require(row, "找不到分享。")
            if action == "delete":
                require(data.get("confirm") is True, "请确认删除托管副本。")
                db.execute("""UPDATE objects SET stored=? WHERE owner=? AND hash IN
                           (SELECT hash FROM assets WHERE work=? AND owner=?)""", (now(), owner, work, owner))
                for table in ("pending", "versions", "visitors", "assets", "events", "reports"):
                    db.execute(f"DELETE FROM {table} WHERE work=?", (work,))
                db.execute("DELETE FROM works WHERE id=?", (work,))
            elif action == "renew":
                require(not row["revoked"], "已撤销的链接不能延期。")
                db.execute("UPDATE works SET expires=? WHERE id=?", (_expires(data.get("ttl")), work))
                _event(db, work, "修改有效期")
            elif action in ("rotate", "revoke"):
                if action == "rotate":
                    require(not row["revoked"], "已撤销的分享不能换链。")
                    db.execute("UPDATE works SET secret=?,generation=generation+1 WHERE id=?",
                               (ident(data.get("secret"), HEX), work))
                    _event(db, work, "更换链接")
                else:
                    db.execute("UPDATE works SET revoked=1,generation=generation+1 WHERE id=?", (work,))
                    db.execute("DELETE FROM pending WHERE work=?", (work,))
                    db.execute("DELETE FROM assets WHERE work=? AND live=0", (work,))
                    _event(db, work, "撤销链接")
                db.execute("DELETE FROM visitors WHERE work=?", (work,))
            else:
                raise ValueError("不支持的管理操作。")
        if action == "delete":
            self.clean()
        return {}

    def clean(self, force=False):
        with self.db(True) as db:
            db.execute("DELETE FROM invites WHERE expires<=?", (now(),))
            db.execute("DELETE FROM assets WHERE live=0 AND work IN (SELECT work FROM pending WHERE expires<=?)",
                       (now(),))
            db.execute("DELETE FROM pending WHERE expires<=?", (now(),))
            db.execute("DELETE FROM daily WHERE day<?", (now()//86400 - 7,))
            # Pending uploads and historical versions share objects, just like current versions.
            # A failed OS unlink (e.g. Windows open handle) is retried by the next sweep.
            rows = db.execute("""SELECT b.owner,b.hash FROM objects b WHERE b.stored<=?
                AND NOT EXISTS(SELECT 1 FROM assets a WHERE a.owner=b.owner AND a.hash=b.hash)""",
                (now() if force else now()-3600,)).fetchall()
            for owner, sha in rows:
                try:
                    self.blob(owner, sha).unlink(missing_ok=True)
                except OSError:
                    continue
                db.execute("DELETE FROM objects WHERE owner=? AND hash=?", (owner, sha))

    @staticmethod
    def _access(db, work, key):
        return db.execute("""SELECT w.* FROM works w JOIN visitors v ON v.work=w.id
            WHERE w.id=? AND v.secret=?""", (work, key)).fetchone()

    def claim(self, work, secret, password, previous):
        with self.db() as db:
            row = db.execute("SELECT * FROM works WHERE id=?", (work,)).fetchone()
        require(_active(row) and hmac.compare_digest(row["secret"], token_hash(secret)),
                "链接无效、已过期或已撤销。")
        if previous:
            with self.db() as db:
                if _active(self._access(db, work, token_hash(previous))):
                    return previous
        if row["salt"]:
            require(hmac.compare_digest(row["password"], _password(text(password, 64), row["salt"])),
                    "此分享需要正确的访问密码。")
        bearer = token()
        with self.db(True) as db:
            fresh = db.execute("SELECT * FROM works WHERE id=?", (work,)).fetchone()
            require(_active(fresh) and fresh["secret"] == row["secret"] and
                    fresh["generation"] == row["generation"], "链接已失效。")
            count = db.execute("SELECT COUNT(*) FROM visitors WHERE work=?", (work,)).fetchone()[0]
            require(count < (fresh["slots"] or 10000), "访客名额已满，请联系分享者。")
            db.execute("INSERT INTO visitors VALUES(?,?,?)", (work, token_hash(bearer), now()))
            _event(db, work, "新访客进入")
        return bearer

    def access(self, work, bearer, known=None):
        with self.db() as db:
            row = self._access(db, work, token_hash(bearer))
            if not _active(row):
                return None
            value = dict(hash=row["current"], revision=row["version"], policy=_flags(row))
            if known != row["current"]:
                version = db.execute("SELECT package FROM versions WHERE work=? AND hash=?",
                                     (work, row["current"])).fetchone()
                value["package"] = read_json(version[0])
            return value, row["owner"], row["generation"]

    def valid(self, work, generation):
        with self.db() as db:
            return _active(db.execute("SELECT expires,revoked FROM works WHERE id=? AND generation=?",
                                      (work, generation)).fetchone())

    def charge(self, owner, count):
        if not count:
            return True
        day = now()//86400
        with self.db(True) as db:
            used = db.execute("SELECT bytes FROM daily WHERE owner=? AND day=?", (owner, day)).fetchone()
            total = count + (used[0] if used else 0)
            station = db.execute("SELECT COALESCE(SUM(bytes), 0) FROM daily WHERE day=?", (day,)).fetchone()[0]
            if total > self.traffic or station+count > self.daily:
                return False
            db.execute("INSERT OR REPLACE INTO daily VALUES(?,?,?)", (owner, day, total))
            return True
