"""The local-first message inbox. One account, multiple paired clients, per-project feeds."""
import asyncio
from contextlib import closing, contextmanager
import hashlib
import json
import logging
import re
import secrets
import sqlite3
import time

import aiohttp
from aiohttp import web

import inbox_sources as sources
from manifest import regular

FORMATS = ("text", "html", "markdown", "json", "task", "table", "chart", "code",
           "image", "gallery", "audio", "video", "pdf", "link", "brief", "brief.v1")
STATUS = ("read", "saved", "archived", "done", "snoozeUntil")
DEFAULTS = dict(quiet=False, quietStart="22:00", quietEnd="08:00", hidePreview=True)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS feeds (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, project TEXT NOT NULL, subscribed INTEGER NOT NULL DEFAULT 1,
  digest TEXT UNIQUE, binding TEXT
);
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES feeds(id), external_id TEXT NOT NULL,
  created INTEGER NOT NULL, updated INTEGER NOT NULL, payload TEXT NOT NULL,
  read INTEGER NOT NULL, saved INTEGER NOT NULL, archived INTEGER NOT NULL, done INTEGER NOT NULL,
  snoozeUntil INTEGER NOT NULL, UNIQUE(source,external_id)
);
CREATE INDEX IF NOT EXISTS recent ON items(created DESC);
CREATE INDEX IF NOT EXISTS changes ON items(updated DESC);
CREATE TABLE IF NOT EXISTS schedules (id TEXT PRIMARY KEY, revision TEXT NOT NULL, slot TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS preferences (id INTEGER PRIMARY KEY, payload TEXT NOT NULL);
"""
_QUERY = """SELECT items.*, feeds.project AS project, feeds.name AS source_name, feeds.subscribed
            FROM items JOIN feeds ON items.source=feeds.id WHERE visible(feeds.project)"""


def _stamp(value, minimum=0):
    if type(value) is not int or value < minimum or value > 4102444800:
        raise ValueError("请使用 2100 年以前的 Unix 秒时间戳。")
    return value


def _flag(value):
    if type(value) is not bool:
        raise ValueError("状态必须是布尔值。")
    return value


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("记录编号无效。")
    return value


def _message(payload, project):
    if not isinstance(payload, dict):
        raise ValueError("请提供 JSON 消息对象。")
    kind = payload.get("format", "text")
    if kind not in FORMATS:
        raise ValueError("不支持该消息格式。")
    content = payload.get("content", "")
    if kind == "link":
        content = sources.url(content)
    elif kind in ("text", "html", "markdown", "code", "task") and not isinstance(content, str):
        raise ValueError("请使用文本正文。")
    raw = payload.get("actions", [])
    if not isinstance(raw, list) or len(raw) > 8:
        raise ValueError("一条消息最多包含 8 个操作。")
    actions = []
    for row in raw:
        if not isinstance(row, dict) or row.get("action") not in ("open_project", "done", "snooze", "link"):
            raise ValueError("请检查消息操作类型。")
        key = row["action"]
        if key == "open_project" and not project:
            raise ValueError("打开项目的操作需要绑定项目。")
        entry = dict(action=key, label=sources.string(row.get("label"), 60, "操作名称"))
        if key == "link":
            entry["url"] = sources.url(row.get("url"))
        actions.append(entry)
    msg = dict(format=kind, title=sources.string(payload.get("title"), 200, "消息标题"),
               summary=sources.string(payload.get("summary", ""), 2000, "消息摘要", empty=True),
               notify=_flag(payload.get("notify", True)), content=content, actions=actions)
    sources.encoded(msg)
    return msg


def _flags(data):
    return {key: _stamp(data[key]) if key == "snoozeUntil" else _flag(data[key]) for key in STATUS if key in data}


def _settings(db):
    row = db.execute("SELECT payload FROM preferences WHERE id=1").fetchone()
    obj = {**DEFAULTS, **(json.loads(row[0]) if row else {})}
    start, end = obj["quietStart"], obj["quietEnd"]
    now = time.strftime("%H:%M")
    obj["quietActive"] = obj["quiet"] and (start <= now < end if start < end else now >= start or now < end)
    return obj


def _binding(item):
    raw = json.dumps(item["config"], sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


class Inbox:
    def __init__(self, hub):
        self.hub = hub
        self.directory = hub.lib.path.parent.resolve() / "inbox"
        self.path = self.directory / "messages.sqlite3"
        self.cache = self.directory / "media"
        self.lock = asyncio.Lock()
        self.on_change = None
        self._running = set()
        self._task = None
        self._initialized = False
        self._rates = {}

    def _projects(self, local=True):
        return {item["id"]: item for item in self.hub.state["items"] if local or item["shared"]}

    def _project(self, project):
        if project == "":
            return "system", "栖台"
        if not isinstance(project, str) or project not in self._projects():
            raise ValueError("找不到对应项目，请检查项目库。")
        return "project:" + project, self._projects()[project]["name"]

    @contextmanager
    def _db(self, local=True):
        try:
            if self.directory.resolve() != self.directory or self.path.resolve() != self.path:
                raise ValueError("消息目录不能是符号链接。")
            self.directory.mkdir(mode=0o700, exist_ok=True)
            allowed = self._projects(local)
            with closing(sqlite3.connect(self.path, timeout=4)) as db:
                db.row_factory = sqlite3.Row
                db.create_function("visible", 1, lambda project: int(not project or project in allowed))
                db.execute("PRAGMA foreign_keys=ON")
                if not self._initialized:
                    db.executescript(_SCHEMA)
                    self._initialized = True
                with db:
                    yield db
        except sqlite3.Error as exc:
            raise ValueError("本机消息库暂时不可用，原数据仍保留。请检查磁盘空间和消息库。") from exc

    async def _run(self, fn, *args):
        async with self.lock:
            # Cancellation must not release the lock while SQLite is still committing in a worker.
            writing = asyncio.create_task(asyncio.to_thread(fn, *args))
            try:
                return await asyncio.shield(writing)
            except asyncio.CancelledError:
                await asyncio.gather(writing, return_exceptions=True)
                raise

    def _item(self, row):
        item = json.loads(row["payload"])
        item.update(id=row["id"], project=row["project"], subscribed=bool(row["subscribed"]), source=row["source"], sourceName=row["source_name"],
                    externalId=row["external_id"], created=row["created"], updated=row["updated"])
        if row["project"]:
            item["sourceName"] = self._projects().get(row["project"], {}).get("name", item["sourceName"])
        item.update({key: row[key] if key == "snoozeUntil" else bool(row[key]) for key in STATUS})
        item["notify"] = bool((item["notify"] or item["snoozeUntil"]) and row["subscribed"]
                              and not any((item["read"], item["archived"], item["done"])))
        item["notifyAt"] = item["snoozeUntil"] or item["created"]
        return item

    @staticmethod
    def _row(db, ident):
        row = db.execute(_QUERY + " AND items.id=?", (_id(ident),)).fetchone()
        if row is None:
            raise web.HTTPNotFound()
        return row

    def _get(self, ident, local):
        with self._db(local) as db:
            return self._item(self._row(db, ident))

    async def get(self, ident, local=True):
        return await self._run(self._get, ident, local)

    def _list(self, data, local):
        mode = data.get("filter", "all")
        clauses = {"all": " AND NOT archived", "unread": " AND NOT archived AND NOT read",
                   "saved": " AND saved", "archived": " AND archived", "sync": ""}
        if not isinstance(mode, str) or mode not in clauses:
            raise ValueError("筛选类型无效。")
        source = sources.string(data.get("source", ""), 96, "来源", empty=True)
        query = sources.string(data.get("query", ""), 256, "搜索词", empty=True)
        limit, offset = data.get("limit", 50), data.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or not 0 <= offset <= 10**7:
            raise ValueError("请检查消息分页范围。")
        if mode == "sync":
            limit = min(limit, 50)
        condition = " AND source=?" if source else ""
        args = [source] if source else []
        with self._db(local) as db:
            unread = db.execute("SELECT count(*) FROM (" + _QUERY + condition +
                                " AND NOT read AND NOT archived)", args).fetchone()[0]
            condition += clauses[mode]
            if query:
                condition += " AND (instr(lower(payload),lower(?)) OR instr(lower(feeds.name),lower(?)))"
                args += [query, query]
            count = db.execute("SELECT count(*) FROM (" + _QUERY + condition + ")", args).fetchone()[0]
            order = ""
            if mode == "sync":
                # Include reminders coming due even if subsequent posts have pushed the item off page one.
                order = """CASE WHEN snoozeUntil BETWEEN ? AND ? AND NOT (read OR archived OR done)
                           THEN 0 ELSE 1 END, updated DESC, """
                now = int(time.time())
                args += [now - 3600, now + 3600]
            sql = _QUERY + condition + f" ORDER BY {order}created DESC,items.rowid DESC LIMIT ? OFFSET ?"
            items, size = [], 0
            for row in db.execute(sql, args + [limit, offset]):
                item = self._item(row)
                # Match web.json_response ASCII escaping to bound the actual transfer on Android.
                size += len(json.dumps(item)) + 2
                if size > 6 * 1024 * 1024:
                    break
                items.append(item)
            result = dict(items=items, total=count, unread=unread, settings=_settings(db),
                          nextOffset=offset + len(items), serverTime=int(time.time()))
            if mode != "sync":
                result["sources"] = self._feeds(db, local)
            return result

    async def list(self, data=None, local=True):
        return await self._run(self._list, data or {}, local)

    @staticmethod
    def _source(db, source, name, project):
        db.execute("""INSERT INTO feeds(id,name,project) VALUES(?,?,?)
                      ON CONFLICT(id) DO UPDATE SET name=excluded.name""", (source, name, project))

    def _insert(self, source, name, payload, project, allow_local):
        with self._db() as db:
            return self._store(db, source, name, payload, project, allow_local)

    def _store(self, db, source, name, payload, project, allow_local):
        msg = _message(payload, project)
        flags = _flags(payload)
        key = sources.string(payload.get("externalId") or secrets.token_hex(16), 256, "外部编号")
        now = int(time.time())
        created = _stamp(payload.get("created", now), 1)
        self._source(db, source, name, project)
        existing = db.execute(_QUERY + " AND source=? AND external_id=?", (source, key)).fetchone()
        if existing:
            return dict(item=self._item(existing), duplicate=True)
        msg["attachments"] = sources.attachments(self.cache, payload.get("attachments", []), allow_local)
        raw = sources.encoded(msg)
        ident = secrets.token_hex(16)
        db.execute("""INSERT INTO items(id,source,external_id,created,updated,payload,read,saved,archived,done,snoozeUntil)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (ident, source, key, created, now, raw,
                      *(flags.get(field, 0) for field in STATUS)))
        return dict(item=self._item(self._row(db, ident)), duplicate=False)

    async def publish(self, source, source_name, payload):
        """Private integrations can create a named feed, independent of any project."""
        if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9_-]{1,64}", source):
            raise ValueError("请输入有效的来源编号。")
        name = sources.string(source_name, 100, "消息来源")
        return await self._run(self._insert, source, name, payload, "", True)

    def _update(self, ident, changes, local):
        with self._db(local) as db:
            self._row(db, ident)
            # Only STATUS members reach this expression.
            columns = ",".join(k + "=?" for k in changes)
            db.execute(f"UPDATE items SET {columns},updated=? WHERE id=?", (*changes.values(), int(time.time()), ident))
            return self._item(self._row(db, ident))

    async def update(self, ident, changes, *, silent=False, local=True):
        flags = _flags(changes)
        if not flags:
            raise ValueError("请选择要更新的消息状态。")
        if flags.get("snoozeUntil"):
            flags.update(read=False, archived=False, done=False)
        item = await self._run(self._update, ident, flags, local)
        if self.on_change and not silent:
            await self.on_change(item, flags)
        return item

    def _replace(self, ident, content):
        with self._db() as db:
            row = self._row(db, ident)
            payload = json.loads(row["payload"])
            payload["content"] = content
            _message(payload, row["project"])
            db.execute("UPDATE items SET payload=?,updated=? WHERE id=?",
                       (sources.encoded(payload), int(time.time()), ident))
            return self._item(self._row(db, ident))

    async def replace_content(self, ident, content):
        return await self._run(self._replace, ident, content)

    def _read_all(self, data, local):
        source = sources.string(data.get("source", ""), 96, "来源", empty=True)
        with self._db(local) as db:
            count = db.execute("""UPDATE items SET read=1,updated=? WHERE NOT read AND NOT archived AND
                source IN (SELECT id FROM feeds WHERE visible(project) AND (?='' OR id=?))""",
                (int(time.time()), source, source)).rowcount
            return dict(count=count)

    def _feeds(self, db, local):
        projects = self._projects(local)
        # Virtual entries keep read-only calls free of SQLite writes for newly added projects.
        feeds = {"system": dict(id="system", name="栖台", project="", subscribed=True)}
        for key, item in projects.items():
            source = "project:" + key
            feeds[source] = dict(id=source, name=item["name"], project=key, subscribed=True)
            if local:
                feeds[source]["hasToken"] = False
        for row in db.execute("SELECT * FROM feeds WHERE visible(project) ORDER BY rowid"):
            key, project = row["id"], projects.get(row["project"])
            entry = dict(id=key, project=row["project"], name=project["name"] if project else row["name"],
                         subscribed=bool(row["subscribed"]))
            if local:
                entry["hasToken"] = bool(project and row["digest"] and row["binding"] == _binding(project))
            feeds[key] = entry
        return list(feeds.values())

    def _preferences(self, data, local, subscription=False):
        with self._db(local) as db:
            if subscription:
                source = sources.string(data.get("source"), 96, "来源")
                subscribed = _flag(data.get("subscribed"))
                feed = next((f for f in self._feeds(db, local) if f["id"] == source), None)
                if feed is None:
                    raise web.HTTPNotFound()
                self._source(db, source, feed["name"], feed["project"])
                db.execute("UPDATE feeds SET subscribed=? WHERE id=?", (subscribed, source))
            elif data:
                prefs = _settings(db)
                prefs.pop("quietActive")
                for key in DEFAULTS.keys() & data.keys():
                    value = data[key]
                    if isinstance(DEFAULTS[key], bool):
                        _flag(value)
                    elif not isinstance(value, str) or not sources.TIME.fullmatch(value):
                        raise ValueError("请使用 24 小时制填写免打扰时间。")
                    prefs[key] = value
                db.execute("INSERT OR REPLACE INTO preferences(id,payload) VALUES(1,?)", (sources.encoded(prefs),))
            return dict(settings=_settings(db), sources=self._feeds(db, local))

    def _issue(self, data):
        project = data.get("project")
        if not project:
            raise ValueError("请选择要授权的项目。")
        source, name = self._project(project)
        token = "" if _flag(data.get("revoke", False)) else secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest() if token else None
        with self._db() as db:
            self._source(db, source, name, project)
            db.execute("UPDATE feeds SET digest=?,binding=? WHERE id=?",
                       (digest, _binding(self._projects()[project]) if token else None, source))
        return dict(token=token)

    def _push(self, digest, data):
        with self._db() as db:
            row = db.execute("SELECT * FROM feeds WHERE digest=?", (digest,)).fetchone()
            item = self._projects().get(row["project"]) if row else None
            if not item or not secrets.compare_digest(_binding(item), row["binding"]):
                raise web.HTTPUnauthorized()
            project = item["id"]
            if data.get("project", project) != project or "source" in data:
                raise web.HTTPForbidden()
            now = time.monotonic()
            stamps = [t for t in self._rates.get(project, []) if t > now - 60]
            if len(stamps) >= 60:
                raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
            self._rates[project] = stamps + [now]
            source, name = self._project(project)
        payload = _from_producer(data)
        result = self._insert(source, name, payload, project, False)
        # A writer is never a reader, including on duplicate external IDs.
        return dict(id=result["item"]["id"], duplicate=result["duplicate"])

    async def push(self, request, data, local):
        if not local:
            raise web.HTTPForbidden()
        auth = request.headers.get("Authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", auth):
            raise web.HTTPUnauthorized()
        return await self._run(self._push, hashlib.sha256(auth[7:].encode()).hexdigest(), data)

    def _file(self, data, local):
        item = self._get(data.get("id"), local)
        key = data.get("sha256")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise web.HTTPNotFound()
        attachment = next((a for a in item["attachments"] if a.get("sha256") == key), None)
        path = self.cache / key
        if (not attachment or not regular(path) or path.resolve() != path or
                path.stat().st_size != attachment["size"]):
            raise web.HTTPNotFound()
        # This is a private, content-addressed directory with no compressed siblings.
        if any(path.with_suffix(ext).exists() for ext in (".br", ".gz", ".zst")):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={
            "Content-Type": attachment["mime"], "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; sandbox",
        })

    async def handle(self, action, data, local):
        if action == "inbox/list":
            return await self.list(data, local)
        if action == "inbox/sync":
            return await self.list(dict(data, filter="sync"), local)
        if action == "inbox/get":
            return dict(item=await self.get(data.get("id"), local))
        if action == "inbox/file":
            return await self._run(self._file, data, local)
        if action in ("inbox/update", "inbox/mark"):
            return dict(item=await self.update(data.get("id"), data, local=local))
        if action == "inbox/read-all":
            return await self._run(self._read_all, data, local)
        if action in ("inbox/settings", "inbox/subscribe"):
            return await self._run(self._preferences, data, local, action == "inbox/subscribe")
        if not local:
            raise web.HTTPForbidden()
        if action == "inbox/token":
            return await self._run(self._issue, data)
        if action == "inbox/send":
            project = data.get("project", "")
            source, name = self._project(project)
            return await self._run(self._insert, source, name, data, project, True)
        if action == "inbox/schedules":
            return dict(schedules=[s[0] for s in await self._run(self._schedules)])
        if action in ("inbox/schedule", "inbox/schedule-remove", "inbox/schedule-toggle"):
            return await self._run(self._save_job, action, data)
        if action == "inbox/schedule-run":
            ident = _id(data.get("id"))
            for job, revision, _ in await self._run(self._schedules):
                if job["id"] == ident:
                    return await self._execute(job, revision, "", int(time.time()))
            raise web.HTTPNotFound()
        raise web.HTTPNotFound()

    def _schedules(self):
        if not self.path.exists():
            return []
        with self._db() as db:
            return [(json.loads(r["payload"]), r["revision"], r["slot"])
                    for r in db.execute("SELECT * FROM schedules ORDER BY rowid DESC")]

    def _save_job(self, action, data):
        edit = data.get("id")
        ident = _id(edit) if edit or action != "inbox/schedule" else secrets.token_hex(16)
        with self._db() as db:
            row = db.execute("SELECT * FROM schedules WHERE id=?", (ident,)).fetchone()
            if edit and not row:
                raise web.HTTPNotFound()
            if action == "inbox/schedule-remove":
                db.execute("DELETE FROM schedules WHERE id=?", (ident,))
                return {}
            if action == "inbox/schedule-toggle":
                job = json.loads(row["payload"])
                job.update(enabled=_flag(data.get("enabled")), attempts=0, nextRetry=0)
            else:
                if not edit and db.execute("SELECT count(*) FROM schedules").fetchone()[0] >= 200:
                    raise ValueError("本机最多可保存 200 个自动发送计划。")
                project = data.get("project", "")
                self._project(project)
                job = sources.schedule(data, ident, project)
                if job["kind"] == "message":
                    message = job["message"]
                    _message(message, project)
                    if "externalId" in message:
                        raise ValueError("定时消息按每次发送自动编号，请移除 externalId。")
                    if message.get("attachments"):
                        sources.attachments(self.cache, message["attachments"], True)
            revision = secrets.token_hex(16)
            db.execute("""INSERT INTO schedules VALUES(?,?,'',?)
                          ON CONFLICT(id) DO UPDATE SET revision=excluded.revision, payload=excluded.payload""",
                       (ident, revision, sources.encoded(job)))
            return dict(schedule=job)

    def _finish_job(self, job, revision, slot, now, payload):
        ident = job["id"]
        with self._db() as db:
            row = db.execute("SELECT * FROM schedules WHERE id=? AND revision=?", (ident, revision)).fetchone()
            if row is None or slot and row["slot"] == slot and not job["nextRetry"]:
                return {}
            result = None
            if payload is not None:
                try:
                    project = job["project"]
                    source, name = self._project(project)
                    message = _from_producer(payload)
                    # An external source may supply a stable ID for content-based de-duplication.
                    # Scheduled reminders without such an ID repeat at every requested time.
                    key = message.get("externalId") or slot or secrets.token_hex(16)
                    message["externalId"] = "schedule:" + ident + ":" + sources.string(key, 200, "来源编号")
                    result = self._store(db, source, name, message, project, job["kind"] == "message")
                except (ValueError, TypeError, OSError, web.HTTPNotFound):
                    pass
            job.update(lastRun=now, nextRetry=0)
            if result:
                job.update(attempts=0, lastStatus="duplicate" if result["duplicate"] else "ok", lastError="")
            else:
                attempt = job["attempts"] + 1 if slot and row["slot"] == slot else 1
                retry = now + (60 if attempt == 1 else 300) if slot and attempt < 3 else 0
                job.update(attempts=attempt, lastStatus="retry" if retry else "error", nextRetry=retry,
                           lastError="请检查项目、数据源、正文格式、附件及文件权限。")
            db.execute("UPDATE schedules SET slot=?,payload=? WHERE id=?",
                       (slot or row["slot"], sources.encoded(job), ident))
            return dict(schedule=job, **(result or {}))

    async def _execute(self, job, revision, slot, now):
        ident = job["id"]
        if ident in self._running:
            if not slot:
                raise ValueError("此计划正在执行，请稍后重试。")
            return {}
        self._running.add(ident)
        try:
            payload = None
            try:
                payload = await sources.read_source(job)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError):
                pass
            result = await self._run(self._finish_job, job, revision, slot, now, payload)
            if not slot and not result.get("item"):
                raise ValueError(result.get("schedule", {}).get("lastError") or "计划已变更，请刷新。")
            return result
        finally:
            self._running.discard(ident)

    async def tick(self, now=None):
        now = int(time.time()) if now is None else now
        jobs = await self._run(self._schedules)
        gate = asyncio.Semaphore(4)

        async def run_due(job, revision, last):
            slot = sources.due_slot(job, now)
            if not slot or (slot == last and not (0 < job["nextRetry"] <= now)):
                return
            async with gate:
                await self._execute(job, revision, slot, now)

        await asyncio.gather(*(run_due(*fields) for fields in jobs))

    async def _serve(self):
        while True:
            try:
                await self.tick()
            except Exception:
                logging.warning("栖台定时消息暂时无法执行，将在下一轮重新检查。")
            await asyncio.sleep(30)

    async def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._serve(), name="qitai-inbox")

    async def close(self):
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None


def _from_producer(data):
    return {field: data[field] for field in ("title", "summary", "content", "format", "attachments",
                                           "actions", "externalId", "notify") if field in data}
