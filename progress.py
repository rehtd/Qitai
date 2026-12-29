"""Opt-in, versioned JSON snapshots for a single static project's own origin."""
import json
import os
from pathlib import Path
import re
import tempfile

from aiohttp import web

LIMIT = 64 * 1024
MAX_REV = 2**53 - 1


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def validate_snapshot(obj):
    if (not isinstance(obj, dict) or set(obj) != {"version", "revision", "values"}
            or type(obj["version"]) is not int or obj["version"] != 1
            or type(obj["revision"]) is not int or not 0 <= obj["revision"] <= MAX_REV
            or not isinstance(obj["values"], dict)):
        raise ValueError("同步记录格式不正确。")
    try:
        if len(encode(obj)) > LIMIT:
            raise ValueError("同步记录过大，请控制在 64 KiB 以内。")
    except (RecursionError, TypeError, UnicodeError) as exc:
        raise ValueError("同步记录无法编码。") from exc
    return obj


class Progress:
    def __init__(self, hub):
        self.hub = hub
        self.folder = hub.lib.path.parent / "progress"

    def file(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{16}", key):
            raise ValueError("项目编号无效。")
        path = self.folder / (key + ".json")
        if self.folder.resolve() != self.folder.parent.resolve() / self.folder.name or path.resolve() != path.absolute():
            raise ValueError("同步记录位置无效。")
        return path

    def read(self, key):
        path = self.file(key)
        if not path.exists():
            return {"version": 1, "revision": 0, "values": {}}
        if path.stat().st_size > LIMIT:
            raise ValueError("同步记录过大。")
        return validate_snapshot(json.loads(path.read_bytes()))

    def write(self, key, snapshot):
        target = self.file(key)
        self.folder.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as out:
            name = Path(out.name)
            try:
                out.write(encode(validate_snapshot(snapshot)))
                out.flush()
                os.fsync(out.fileno())
                out.close()
                name.replace(target)
            finally:
                out.close()
                name.unlink(missing_ok=True)

    def disable(self, key):
        enabled = self.hub.state.get("progressEnabled", [])
        if key in enabled:
            self.hub.state["progressEnabled"] = [k for k in enabled if k != key]

    async def handle(self, action, data):
        if action not in ("progress/status", "progress/config"):
            raise web.HTTPNotFound()
        async with self.hub.lock:
            item = self.hub.lib.find(data.get("id"))
            key = item["id"]
            if item["kind"] != "static" or Path(item["config"]["path"]).suffix.lower() not in (".html", ".htm"):
                raise ValueError("进度同步仅适用于接入同步接口的 HTML 项目。")
            if action == "progress/config":
                enabled = data.get("enabled")
                if type(enabled) is not bool or (enabled and data.get("confirm") is not True):
                    raise ValueError("请确认项目可信并同意共享此项目的进度。")
                prior = self.hub.state.get("progressEnabled", [])
                self.disable(key)
                if enabled:
                    self.hub.state["progressEnabled"] = [*self.hub.state.get("progressEnabled", []), key]
                try:
                    self.hub.lib.save()
                except Exception:
                    self.hub.state["progressEnabled"] = prior
                    raise
            try:
                revision = self.read(key)["revision"]
            except (ValueError, RecursionError, OSError):
                revision = None
            return {"enabled": key in self.hub.state.get("progressEnabled", []), "revision": revision}

    async def serve(self, request, item, ip, digest):
        if (request.method != "POST" or request.content_type != "application/json"
                or request.headers.get("Origin") != "http://" + request.host
                or request.headers.get("X-Qitai-Sync") != "1"):
            raise web.HTTPForbidden()
        if request.content_length is None or request.content_length > LIMIT + 100:
            raise web.HTTPRequestEntityTooLarge(max_size=LIMIT, actual_size=request.content_length or 0)
        key = item["id"]
        try:
            data = await request.json()
            # Recheck after reading the body. No await between compare and replace.
            if (key not in self.hub.state.get("progressEnabled", [])
                    or not any(row is item for row in self.hub.state["items"])
                    or (digest and (not self.hub.device(digest) or not item["shared"]
                                    or ip not in self.hub.managers))):
                raise web.HTTPForbidden()
            if not isinstance(data, dict) or (data and set(data) != {"revision", "values"}):
                raise ValueError()
            old = self.read(key)
            headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
            if not data:
                return web.json_response(old, headers=headers)
            if type(data["revision"]) is not int or not isinstance(data["values"], dict):
                raise ValueError()
            if data["revision"] != old["revision"]:
                return web.json_response(old, status=409, headers=headers)
            new = dict(version=1, revision=old["revision"] + 1, values=data["values"])
            self.write(key, new)
            return web.json_response(new, headers=headers)
        except (ValueError, TypeError, RecursionError, OSError, RuntimeError):
            return web.json_response({"error": "记录无效、超过 64 KiB 或暂时无法保存。原记录已保留。"},
                                     status=400, headers={"Cache-Control": "no-store"})
