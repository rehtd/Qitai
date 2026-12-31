"""Scoped delegation for paired devices. A pairing alone never grants publishing rights."""
import asyncio
import json
import secrets
import time

from aiohttp import web

from releases import _atomic


class PhoneVisitors:
    def __init__(self, visitors, source_id):
        self.owner = visitors
        self.lib = visitors.lib
        self.identity = source_id
        self.path = self.lib.path.with_name("visitor-access.json")
        self.grants = {}
        self.problem = False
        if self.path.exists():
            try:
                state = json.loads(self.path.read_text("utf-8"))
                if state["version"] != 1 or not isinstance(state["grants"], dict):
                    raise ValueError
                self.grants = state["grants"]
            except (ValueError, OSError, TypeError, KeyError):
                self.problem = True

    def device(self, key):
        return next((d for d in self.lib.state["devices"]
                     if d["id"] == key and d["expires"] > time.time()), None)

    def eligible(self, item):
        return (item.get("shared") is True and item["kind"] in ("static", "service")
                and not item.get("imported"))

    def grant(self, device, item):
        if not device or not self.eligible(item):
            return None
        grant = self.grants.get(device["id"] + "/" + item["id"])
        if (isinstance(grant, dict) and grant.get("scope") in ("private", "public")
                and isinstance(grant.get("key"), str) and grant["key"]
                and grant.get("source") == self.identity(item)):
            return grant

    def valid(self, row):
        if "issuer" not in row:
            return True
        try:
            item = self.lib.find(row["project"], False)
            grant = self.grant(self.device(row["issuer"]), item)
            return bool(grant and grant["key"] == row.get("permission")
                        and (row["mode"] == "direct" or
                             row["mode"] == "quick" and grant["scope"] == "public"))
        except (ValueError, TypeError, KeyError):
            return False

    def options(self, item):
        if self.problem:
            raise ValueError("手机分享授权记录不可用，请在电脑检查本机备份。")
        devices = []
        for d in self.lib.state["devices"]:
            if d["expires"] <= time.time():
                continue
            grant = self.grant(d, item)
            devices.append(dict(id=d["id"], name=d["name"], since=d["since"],
                                scope=grant["scope"] if grant else "off"))
        return dict(devices=devices, enabled=self.eligible(item),
                    public=not item["config"].get("script"), source=self.identity(item))

    async def replace(self, updates, removed):
        grants = {k: v for k, v in self.grants.items() if k not in removed}
        grants.update(updates)
        if grants == self.grants:
            return
        _atomic(self.path, json.dumps(dict(version=1, grants=grants)).encode())
        self.grants = grants
        stale = [r for r in self.owner.shares.values() if "issuer" in r and not r.get("revoked")
                 and not self.valid(r)]
        if stale:
            for row in stale:
                self.owner._retire(row, "手机授权已收回")
            try:
                self.owner.persist()
            finally:
                await asyncio.gather(*(self.owner._stop(row["id"]) for row in stale))
                self.owner._reserve()

    async def forget(self, project=None, device=None):
        keys = [k for k in self.grants if (project and k.endswith("/" + project)) or
                (isinstance(device, str) and k.startswith(device + "/"))]
        if keys:
            await self.replace({}, keys)

    async def configure(self, data):
        item = self.lib.find(data.get("id"))
        options = self.options(item)
        device = self.device(data.get("device"))
        scope = data.get("scope")
        if (not device or not options["enabled"] or data.get("source") != options["source"]
                or scope not in ("off", "private", "public")):
            raise ValueError("设备或项目已变动，请刷新并重新确认。")
        if scope != "off" and data.get("confirmed") is not True:
            raise ValueError("请确认允许这部手机向访客分享项目。")
        if scope == "public" and (not options["public"] or data.get("publicConfirmed") is not True):
            raise ValueError("请先核对项目的公网分享权限。")
        old = self.grant(device, item)
        key = device["id"] + "/" + item["id"]
        if not old or old["scope"] != scope:
            new = dict(scope=scope, source=options["source"], key=secrets.token_hex(16))
            await self.replace({key: new} if scope != "off" else {}, [key])
        return self.options(item)

    async def handle(self, action, data, device, address):
        if not device or self.device(device["id"]) is not device:
            raise web.HTTPUnauthorized()
        if action == "list":
            return {"items": [self.owner.public(r) for r in reversed(list(self.owner.shares.values()))
                              if r.get("issuer") == device["id"] and self.valid(r)]}
        if action == "revoke":
            row = self.owner.shares.get(data.get("id"))
            if not row or row.get("issuer") != device["id"] or not self.valid(row):
                raise web.HTTPForbidden()
            return await self.owner.api("revoke", {"id": row["id"]})
        if action not in ("preview", "create"):
            raise web.HTTPForbidden()
        item = self.lib.find(data.get("id"), False)
        grant = self.grant(device, item)
        if not grant:
            raise ValueError("请在电脑打开这个项目的「更多 → 临时体验 → 授权手机」，允许这部手机分享。")
        actor = (device["id"], grant["key"])
        if action == "preview":
            preview = await self.owner.preview(data, actor)
            if self.grant(self.device(device["id"]), self.lib.find(item["id"], False)) != grant:
                raise web.HTTPForbidden()
            preview["addresses"] = [a for a in preview["addresses"] if a["ip"] == address]
            if grant["scope"] != "public":
                preview.update(quick=False, official=False, quickReason="电脑仅允许这部手机在当前私网分享。")
            return preview
        if (data.get("mode") not in ("quick", "direct") or data.get("origin")
                or data.get("download") or data.get("mode") == "quick" and grant["scope"] != "public"
                or data.get("mode") == "direct" and data.get("ip") != address):
            raise web.HTTPForbidden()
        if (type(data.get("ttl")) is not int or not 60 <= data["ttl"] <= 86400
                or type(data.get("limit")) is not int or not 1 <= data["limit"] <= 20):
            raise ValueError("手机分享限 1 至 20 位访客，有效期为 1 分钟至 24 小时。")
        async with self.owner.admin:
            if self.grant(self.device(device["id"]), self.lib.find(item["id"], False)) != grant:
                raise web.HTTPForbidden()
            row = await self.owner.create(data, actor)
            return {"item": self.owner.public(row)}
