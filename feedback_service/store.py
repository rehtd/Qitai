"""V2.7 single-site feedback and optional event storage. Python 3.10+."""
from collections import Counter
from contextlib import closing, contextmanager
from itertools import groupby
import datetime as dt
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
import unicodedata

DAY = 86400
FEEDBACK_DAYS = 90
EVENT_DAYS = 30
MAX_FEEDBACK = 5000
MAX_EVENTS = 100000

CATEGORIES = ("problem", "suggestion", "experience", "connection", "install", "rating")
STAGES = ("launch", "add", "pair", "open", "offline", "share", "update", "other")
RESULTS = ("ok", "help", "failed", "unknown")
PLATFORMS = ("windows", "android", "browser", "other")
STATES = ("new", "doing", "fixed", "closed")
FLOW = ("launch", "add", "pair", "open")
EVENTS = (*FLOW, "return", "pair_fail")
META = {"platform", "version", "os"}
FORM = META | {"category", "stage", "result", "rating", "text"}
ERROR = "请检查提交的字段和格式。"
MISSING = "未找到记录，请核对凭证或确认记录是否已过期。"
FULL = "服务暂时无法接收新记录，请稍后再试。"

# Conservative filter for text submitted by users and operators. This cannot
# replace a human review: never invite users to upload raw diagnostics.
PRIVATE = re.compile(
    r"(?i)://|www\.|(?:[a-z0-9-]+\.)+(?:com|org|net|cn|cc|io|me|dev|app|top|xyz|info|cloud|"
    r"site|online|ai|link|tech|co|us|uk|eu|hk|tw|jp|in|ru|de|fr|shop|live|fun|icu|invalid)(?![a-z0-9-])"
    r"|(?:[a-z0-9-]+\.)+[a-z]{2,63}[/#?]|(?:^|\s)//[a-z0-9]"
    r"|(?:https?|qitai|file|ftp|mailto|data|javascript):|[a-z0-9_.+-]+@[\w.-]+\."
    r"|(?:\d[ -]?){8}|(?:\d{1,3}\.){3}\d{1,3}|(?:[a-f0-9]{0,4}:){3,}[a-f0-9]{0,4}"
    r"|[a-z]:[/\\]|\\\\|/(?:users|home|root|var|etc|usr|tmp|storage|data|mnt|opt)/"
    r"|-----BEGIN|(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-|AKIA|LTAI)[\w-]{8,}"
    r"|(?:bearer\s+|(?:password|pwd|secret|authorization|token|api[_-]?key|cookie|密钥|配对码|验证码|密码)"
    r"""[\s"']*[:=]\s*\S)|(?:密钥|配对码|验证码|密码)(?:为|是|\s+)\s*[a-z0-9_-]{4,}|[a-z0-9_+/=-]{32,}"""
    r"|Mozilla/\d|User-Agent\s*:|Traceback \(most recent|(?:^|\n)\s*(?:at\s+[\w.]+\(|file\s+['\"]|\[(?:debug|info|warn|error)\])"
    r"|(?:^|\n)\s*\d{4}-\d\d-\d\d[ t]\d\d:\d\d"
)


class BadRequest(ValueError):
    def __init__(self, message=ERROR, status=400):
        self.message = message
        self.status = status
        super().__init__(message)


def require(ok, message=ERROR, status=400):
    if not ok:
        raise BadRequest(message, status)


def shape(data, required, optional=()):
    require(type(data) is dict and required <= data.keys() <= required.union(optional))


def checked_text(value, max_chars):
    require(type(value) is str and len(value) <= max_chars)
    value = value.replace("\r\n", "\n").strip()
    require(len(value) <= max_chars and all(c == "\n" or not unicodedata.category(c).startswith("C") for c in value))
    require(not PRIVATE.search(unicodedata.normalize("NFKC", value)), "请删除网址、联系方式、文件路径、日志或密钥后再提交。")
    return value


def meta(data):
    require(data["platform"] in PLATFORMS)
    for key, pattern in (("version", r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}"), ("os", r"[0-9]{1,3}")):
        require(type(data[key]) is str and (not data[key] or re.fullmatch(pattern, data[key])))


def check_form(data):
    shape(data, FORM, {"diagnostic"})
    meta(data)
    require(data["category"] in CATEGORIES and data["stage"] in STAGES and data["result"] in RESULTS)
    require(type(data["rating"]) is int and 0 <= data["rating"] <= 5)
    text = checked_text(data["text"], 1200)
    if data["category"] == "rating":
        require(data["rating"] > 0, "请先选择星级。")
    else:
        require(text, "请简短描述你遇到的问题或建议。")
    if "diagnostic" in data:
        d = data["diagnostic"]
        shape(d, {"edition", "access", "paired", "hasProjects"})
        require(d["edition"] in ("bundle", "source", "mobile", "web") and d["access"] in ("on", "off", "unknown"))
        require(type(d["paired"]) is bool and type(d["hasProjects"]) is bool)
    return text


def pairs(text):
    clean = "".join(c for c in text.casefold() if c.isalnum())[:180]
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def cluster(db, data, text, key):
    # Keep similarity estimates bounded. Compare only the last 250 reports
    # from the same stage/category. No raw text is exposed to other reporters.
    tokens = pairs(text)
    if not tokens:
        return key
    best, group = 0.60, key
    for row in db.execute("""SELECT text, topic FROM feedback WHERE category=? AND stage=?
                             ORDER BY created DESC, rowid DESC LIMIT 250""", (data["category"], data["stage"])):
        other = pairs(row["text"])
        score = 2 * len(tokens & other) / (len(tokens) + len(other))
        if score > best:
            group, best = row["topic"], score
            if score == 1:
                break
    return group


def day_of(timestamp):
    return (timestamp + 8 * 3600) // DAY


SCHEMA = """
CREATE TABLE IF NOT EXISTS feedback(
    id TEXT PRIMARY KEY, proof BLOB UNIQUE NOT NULL,
    category TEXT NOT NULL, stage TEXT NOT NULL, result TEXT NOT NULL,
    platform TEXT NOT NULL, version TEXT NOT NULL, os TEXT NOT NULL,
    rating INTEGER NOT NULL, text TEXT NOT NULL, diagnostic TEXT NOT NULL,
    created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'new',
    reply TEXT NOT NULL DEFAULT '', topic TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS feedback_created ON feedback(created);
CREATE INDEX IF NOT EXISTS feedback_topic ON feedback(topic);
CREATE INDEX IF NOT EXISTS feedback_stage ON feedback(category,stage,created);
CREATE TABLE IF NOT EXISTS events(
    client BLOB NOT NULL, day INTEGER NOT NULL, event TEXT NOT NULL,
    platform TEXT NOT NULL, version TEXT NOT NULL, os TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_day ON events(day);
CREATE INDEX IF NOT EXISTS events_client ON events(client);
CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, seed BLOB NOT NULL);
"""


class Store:
    def __init__(self, folder):
        folder = Path(folder).absolute()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = folder / "feedback.sqlite3"
        if folder != folder.resolve() or (self.path.exists() and not stat.S_ISREG(self.path.lstat().st_mode)):
            raise ValueError("Use a separate local data directory")
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)
            db.execute("INSERT OR IGNORE INTO settings VALUES(1, ?)", (secrets.token_bytes(32),))
            self._seed = db.execute("SELECT seed FROM settings WHERE id=1").fetchone()[0]
        self.prune()

    def _connect(self):
        if self.path.is_symlink():
            raise OSError("Unexpected database symlink")
        db = sqlite3.connect(self.path, isolation_level=None, timeout=3)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        return db

    @contextmanager
    def _write(self):
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            db.execute("DELETE FROM events WHERE day<=?", (day_of(now) - EVENT_DAYS,))
            db.execute("DELETE FROM feedback WHERE created<=?", (now - FEEDBACK_DAYS * DAY,))
            yield db, now
            db.commit()

    def prune(self):
        with self._write():
            pass

    def _client(self, client):
        require(type(client) is str and re.fullmatch("[0-9a-f]{32}", client))
        return hmac.digest(self._seed, client.encode("ascii"), "sha256")[:16]

    def submit(self, data):
        text = check_form(data)
        key, receipt = secrets.token_hex(8), secrets.token_urlsafe(32)
        digest = hashlib.sha256(receipt.encode("ascii")).digest()
        with self._write() as (db, now):
            require(db.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] < MAX_FEEDBACK, FULL, 503)
            db.execute("""INSERT INTO feedback(id,proof,category,stage,result,platform,version,os,
                          rating,text,diagnostic,created,topic) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (key, digest, data["category"], data["stage"], data["result"], data["platform"],
                        data["version"], data["os"], data["rating"], text,
                        json.dumps(data.get("diagnostic")), now, cluster(db, data, text, key)))
        return dict(id=key, receipt=receipt)

    def lookup(self, data, delete=False):
        shape(data, {"receipt"})
        raw = data["receipt"]
        require(type(raw) is str and re.fullmatch("[A-Za-z0-9_-]{43}", raw), MISSING, 404)
        digest = hashlib.sha256(raw.encode("ascii")).digest()
        with self._write() as (db, _):
            row = db.execute("SELECT id,status,reply,created FROM feedback WHERE proof=?", (digest,)).fetchone()
            require(row is not None, MISSING, 404)
            if delete:
                db.execute("DELETE FROM feedback WHERE proof=?", (digest,))
                return {}
            return dict(row)

    def record(self, data):
        shape(data, META | {"client", "event"})
        meta(data)
        require(data["event"] in EVENTS)
        digest = self._client(data["client"])
        with self._write() as (db, now):
            require(db.execute("SELECT COUNT(*) FROM events").fetchone()[0] < MAX_EVENTS, FULL, 503)
            db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",
                       (digest, day_of(now), data["event"], data["platform"], data["version"], data["os"]))
        return {}

    def forget(self, data):
        shape(data, {"client"})
        digest = self._client(data["client"])
        with self._write() as (db, _):
            db.execute("DELETE FROM events WHERE client=?", (digest,))
        return {}

    def update(self, data):
        shape(data, {"id", "status", "reply"})
        require(type(data["id"]) is str and re.fullmatch("[0-9a-f]{16}", data["id"]))
        require(data["status"] in STATES)
        reply = checked_text(data["reply"], 1200)
        with self._write() as (db, _):
            n = db.execute("UPDATE feedback SET status=?,reply=? WHERE id=?",
                           (data["status"], reply, data["id"])).rowcount
            require(n == 1, MISSING, 404)
        return {}

    def listing(self, data):
        shape(data, set(), {"status", "limit", "offset"})
        limit, offset = data.get("limit", 50), data.get("offset", 0)
        require(type(limit) is int and 1 <= limit <= 100)
        require(type(offset) is int and 0 <= offset <= 1000000)
        where, args = "", []
        if "status" in data:
            require(data["status"] in STATES)
            where, args = " WHERE f.status=?", [data["status"]]
        with self._write() as (db, _):
            total = db.execute("SELECT COUNT(*) FROM feedback f" + where, args).fetchone()[0]
            query = """SELECT id,category,stage,result,platform,version,os,rating,text,
                       diagnostic,created,status,reply,
                       (SELECT COUNT(*)-1 FROM feedback s WHERE s.topic=f.topic) AS similar
                       FROM feedback f""" + where + " ORDER BY created DESC,rowid DESC LIMIT ? OFFSET ?"
            items = [dict(r) for r in db.execute(query, args + [limit, offset])]
            for item in items:
                item["diagnostic"] = json.loads(item["diagnostic"])
        return dict(items=items, total=total)

    def stats(self, data):
        shape(data, set())
        with self._write() as (db, now):
            return aggregate(db, day_of(now))


def aggregate(db, today):
    """Thirty UTC+8 calendar days. Counts are clients, never inferred users."""
    first = today + 1 - EVENT_DAYS
    fb = {k: dict.fromkeys(keys, 0) for k, keys in (("byStatus", STATES), ("byCategory", CATEGORIES),
          ("byStage", STAGES), ("byResult", RESULTS), ("byPlatform", PLATFORMS))}
    days = {}
    for day in range(first, today + 1):
        date = (dt.date(1970, 1, 1) + dt.timedelta(days=day)).isoformat()
        days[day] = dict(day=date, feedback=0, events=0, clients=0, newClients=0)

    ratings = []
    topics = Counter()
    recent = {}
    for row in db.execute("""SELECT * FROM feedback WHERE created>=? ORDER BY created DESC,rowid DESC""",
                          (first * DAY - 8 * 3600,)):
        day = day_of(row["created"])
        if day > today:
            continue
        days[day]["feedback"] += 1
        for field in ("status", "category", "stage", "result", "platform"):
            fb["by" + field.title()][row[field]] += 1
        if row["rating"]:
            ratings.append(row["rating"])
        if row["text"]:
            topic = row["topic"]
            topics[topic] += 1
            recent.setdefault(topic, dict(id=row["id"], stage=row["stage"],
                                           category=row["category"], text=row["text"][:100]))
    fb.update(total=sum(fb["byStatus"].values()), rated=len(ratings),
              averageRating=round(sum(ratings) / len(ratings), 2) if ratings else 0,
              common=[dict(recent[group], count=n) for group, n in topics.most_common(5)])

    # A single client is held in memory at a time. Ordered milestones keep
    # funnel counts meaningful even if an earlier step is later repeated.
    flow = dict.fromkeys(FLOW, 0)
    retention = {"d1": dict(base=0, returned=0), "d7": dict(base=0, returned=0)}
    milestones = {p: dict.fromkeys(EVENTS, 0) for p in PLATFORMS}
    ev = dict(total=0, clients=0, byEvent=dict.fromkeys(EVENTS, 0), byPlatform=dict.fromkeys(PLATFORMS, 0),
              milestones=milestones)
    rows = db.execute("SELECT client,event,platform,day FROM events WHERE day<=? ORDER BY client,rowid", (today,))
    for _, client_rows in groupby(rows, lambda r: r["client"]):
        ev["clients"] += 1
        active, seen, per_platform = set(), set(), set()
        step, launched = 0, None
        for row in client_rows:
            event, platform, day = row["event"], row["platform"], row["day"]
            ev["total"] += 1
            days[day]["events"] += 1
            active.add(day)
            seen.add(event)
            per_platform.add((platform, event))
            if event == "launch" and launched is None:
                launched = day
            if step < len(FLOW) and event == FLOW[step]:
                flow[event] += 1
                step += 1
        for event in seen:
            ev["byEvent"][event] += 1
        for platform in {p for p, _ in per_platform}:
            ev["byPlatform"][platform] += 1
        for platform, event in per_platform:
            milestones[platform][event] += 1
        for day in active:
            days[day]["clients"] += 1
        days[min(active)]["newClients"] += 1
        if launched is not None:
            for gap in (1, 7):
                if launched + gap < today:
                    group = retention[f"d{gap}"]
                    group["base"] += 1
                    group["returned"] += int(launched + gap in active)
    for field, name in (("version", "byVersion"), ("os", "byOS")):
        ev[name] = {value or "unknown": number for value, number in db.execute(
            f"""SELECT {field},COUNT(DISTINCT client) AS n FROM events WHERE day<=?
                GROUP BY {field} ORDER BY n DESC,{field} LIMIT 10""", (today,))}
    return dict(days=EVENT_DAYS, feedback=fb, events=ev, trend=list(days.values()),
                funnel=[dict(stage=k, clients=v) for k, v in flow.items()], retention=retention)
