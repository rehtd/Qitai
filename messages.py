"""Local adapter registry. Adapters run on the computer, never on the phone."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time

from inbox_sources import string
import brief_sources


class Messages:
    def __init__(self, hub):
        self.box = hub.inbox
        self.path = self.box.directory / "sources.json"
        self.lock = asyncio.Lock()
        self.sources = {}
        self.status = {}
        self.task = None
        self.invalid = False

    async def start(self):
        if self.path.exists():
            try:
                rows = json.loads(self.path.read_text("utf-8"))
                self.sources = {row["id"]: row for row in rows}
            except (ValueError, OSError, KeyError, TypeError):
                self.invalid = True
                return
        self.task = asyncio.create_task(self.watch())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def watch(self):
        while True:
            async with self.lock:
                for row in self.sources.values():
                    if row["enabled"]:
                        await self.refresh(row)
            await asyncio.sleep(60)

    def save(self, rows):
        self.path.parent.mkdir(exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(list(rows.values()), ensure_ascii=False, indent=2), "utf-8")
        os.replace(temp, self.path)
        self.sources = rows

    async def refresh(self, row):
        total = added = 0
        failure = ""
        try:
            issues = await asyncio.to_thread(brief_sources.issues, row)
            for issue in issues:
                result = await self.box.publish(row["id"], row["name"], issue)
                if result["duplicate"]:
                    item = result["item"]
                    if item["content"] != issue["content"]:
                        await self.box.replace_content(item["id"], issue["content"])
                else:
                    added += 1
                total += 1
        except (OSError, ValueError, sqlite3.Error, KeyError, TypeError, AttributeError, OverflowError):
            failure = "读取日报失败，请检查数据库路径、内容和访问权限。一分钟后重试。"
        self.status[row["id"]] = dict(last=int(time.time()), error=failure, count=total, added=added)

    async def mark(self, data, local):
        item = await self.box.get(data.get("id"), local)
        row = self.sources.get(item["source"])
        if not row or not row["enabled"] or not row.get("writeFavorites"):
            raise ValueError("该来源未开启收藏同步。")
        index, value = data.get("index"), data.get("favorite")
        if type(index) is not int or type(value) is not bool:
            raise ValueError("收藏请求无效。")
        try:
            content = await asyncio.to_thread(brief_sources.favorite, row, item, index, value)
        except (sqlite3.Error, OSError, TypeError, KeyError, AttributeError) as exc:
            raise ValueError("收藏同步失败，请检查本机来源后重试。") from exc
        await self.box.replace_content(item["id"], content)
        return dict(favorite=value)

    async def handle(self, action, data, local):
        if self.invalid:
            raise ValueError("来源配置无法读取，已保留原文件。")
        async with self.lock:
            if action == "brief/mark":
                return await self.mark(data, local)
            if not local:
                raise ValueError("只能在本机配置来源。")
            if action == "center/source":
                if data.get("kind") != "strategy" or len(self.sources) >= 32:
                    raise ValueError("请选择有效的来源类型，最多 32 个日报库。")
                path = Path(string(data.get("path"), 1024, "路径"))
                if path.anchor.startswith(("\\\\", "//")) or not path.is_absolute():
                    raise ValueError("请选择本机文件。")
                path = path.resolve(strict=True)
                if path.anchor.startswith(("\\\\", "//")) or not path.is_file() or path.suffix.lower() not in (".db", ".sqlite", ".sqlite3"):
                    raise ValueError("请选择本机 SQLite 日报数据库。")
                if any(Path(r["path"]) == path for r in self.sources.values()):
                    raise ValueError("此来源已接入。")
                ident = "feed-" + secrets.token_hex(8)
                row = dict(id=ident, name=string(data.get("name"), 80, "来源名称"), enabled=True,
                           path=str(path), kind="strategy", writeFavorites=data.get("writeFavorites") is True)
                try:
                    await asyncio.to_thread(brief_sources.issues, row)
                except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError) as exc:
                    raise ValueError("数据库结构或日报数据不匹配。") from exc
                self.save({**self.sources, ident: row})
                await self.refresh(row)
            elif action in ("center/refresh", "center/toggle", "center/remove"):
                ident = data.get("id")
                if ident not in self.sources:
                    raise ValueError("来源不存在。")
                rows = self.sources.copy()
                if action == "center/remove":
                    rows.pop(ident)
                    self.save(rows)
                else:
                    if action == "center/toggle":
                        rows[ident] = {**rows[ident], "enabled": not rows[ident]["enabled"]}
                        self.save(rows)
                    if rows[ident]["enabled"]:
                        await self.refresh(rows[ident])
            elif action != "center/sources":
                raise ValueError("未知的来源操作。")
            return dict(feeds=[{**r, **self.status.get(k, {})} for k, r in self.sources.items()])
