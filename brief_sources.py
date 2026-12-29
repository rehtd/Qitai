"""SQLite strategy-issue adapter. No network, credentials, prompts or private notes."""
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import unicodedata


def connect(row, write=False):
    uri = Path(row["path"]).as_uri() + ("?mode=rw" if write else "?mode=ro")
    db = sqlite3.connect(uri, uri=True, timeout=2)
    db.execute("PRAGMA trusted_schema=OFF")
    if not write:
        db.execute("PRAGMA query_only=ON")
    return db


def block(title, entry, fields, links=()):
    paragraphs = []
    for label, key in fields:
        value = entry.get(key)
        if isinstance(value, list):
            value = "\n".join(str(s) for s in value)
        if value and isinstance(value, str):
            paragraphs.append(dict(label=label, text=value))
    refs = [dict(label=label, url=entry[key]) for label, key in links
            if isinstance(entry.get(key), str) and entry[key].startswith(("https://", "http://"))]
    return dict(title=title, paragraphs=paragraphs, links=refs)


def edition(db, day, meta, can_write):
    if meta["date"] != day:
        raise ValueError("日报日期不一致。")
    sections, cards = {}, {}
    channels = {"enterprise": "企业 AI 落地与 Agent 实战", "cross": "跨境商业模式", "hk": "香港与大湾区产业风向"}
    candidates = db.execute("""SELECT i.id,i.card_json FROM strategy_picks p JOIN intel_items i
                            ON p.item=i.id WHERE p.day=? ORDER BY p.position""", (day,))
    for index, (number, raw) in enumerate(candidates, 1):
        item = json.loads(raw)
        story = block(item["title"], item,
                      [("事件", "fact"), ("证据边界", "boundary"), ("洞察", "insight"), ("实践建议", "application"),
                       ("来源", "source"), ("发布", "published")],
                      [("原文", "url"), ("定价依据", "price_url"), ("对照出处", "alternate_url")])
        card = db.execute("""SELECT id,favorite FROM knowledge_cards WHERE kind='news' AND deleted_at IS NULL
                            AND json_extract(original_json,'$.item_id')=?""", (number,)).fetchone()
        if card:
            cards[index] = card[0]
            story.update(id=index, favorite=bool(card[1]))
        section = channels.get(item.get("channel"), "今日资讯")
        sections.setdefault(section, []).append(story)
    lesson = meta.get("concept")
    if lesson:
        story = block(lesson["name"], lesson,
                      [("核心", "essence"), ("机制", "mechanisms"), ("面试回答示例", "interview"), ("English", "en")],
                      [("参考资料", "source_url")])
        key = day + unicodedata.normalize("NFKC", lesson["name"]).casefold()
        card = db.execute("""SELECT id,favorite FROM knowledge_cards WHERE kind='concept' AND deleted_at IS NULL
                             AND source_key=?""", ("concept:" + sha256(key.encode()).hexdigest(),)).fetchone()
        if card and lesson.get("generated") is True:
            cards[0] = card[0]
            story.update(id=0, favorite=bool(card[1]))
        sections["每日微课"] = [story]
    if action := meta.get("action"):
        sections["今日行动"] = [block("微实验", action, [("实验", "experiment"), ("选题", "title"), ("提纲", "outline")])]
    return {"schema": "brief.v1", "date": day, "canFavorite": can_write,
            "sections": [dict(title=k, items=v) for k, v in sections.items()]}, cards


def issues(row):
    result = []
    with closing(connect(row)) as db:
        db.execute("BEGIN")
        rows = db.execute("SELECT day,data FROM strategy_issues ORDER BY day DESC LIMIT 31").fetchall()
        for day, raw in reversed(rows):
            meta = json.loads(raw)
            content, _ = edition(db, day, meta, row["writeFavorites"])
            created = datetime.fromisoformat(meta["created_at"])
            today = date.fromisoformat(day) == date.today()
            result.append(dict(externalId=day, created=int(created.timestamp()), format="json", content=content,
                               title=f"{row['name']} · {day}", summary=meta.get("anchor") or "每日日报",
                               read=not today, notify=today))
    return result


def favorite(row, item, index, value):
    # Only an explicit per-card action changes an existing local card. Skip AI enrichment.
    day = item["externalId"]
    with closing(connect(row, write=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        record = db.execute("SELECT data FROM strategy_issues WHERE day=?", (day,)).fetchone()
        if not record:
            raise ValueError("该日报已移除。")
        meta = json.loads(record[0])
        current, cards = edition(db, day, meta, True)
        if index not in cards or current != item["content"]:
            raise ValueError("原日报已更新，请刷新后重试。")
        db.execute("""UPDATE knowledge_cards SET favorite=?,updated_at=?
                     WHERE id=? AND deleted_at IS NULL AND favorite<>?""",
                   (value, datetime.now(timezone.utc).isoformat(timespec="microseconds"), cards[index], value))
        return edition(db, day, meta, True)[0]
