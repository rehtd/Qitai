"""Local project settings history. Never roll back a revoked credential or a device grant."""
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from library import FIELDS, cover, storage_key, validated_roots, source
from static_apps import FOLDER_FIELDS

LIMIT = 20
NAME = re.compile(r"\d{8}-\d{12}-[0-9a-f]{20}")


def encode(state):
    # Keep the format intentionally narrower than library.json. Exclude device
    # grants, last-open counters, network bindings and service execution policies.
    return json.dumps(dict(version=1, roots=state.get("roots", []),
                           items=[{k: v for k, v in i.items() if k != "last"} for i in state["items"]]),
                      sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()[:20]


class History:
    def __init__(self, hub):
        self.hub = hub
        self.root = hub.lib.path.parent.resolve() / "backups"
        self.error = ""
        self.previous = encode(hub.state)
        if hub.state["items"] or hub.state.get("roots"):
            try:
                self.save(self.previous)
            except (ValueError, OSError):
                self.error = "未能创建初始备份，请检查存储权限和空间。"
        hub.lib.before_save = self.before_save

    def entries(self):
        if self.root.resolve() != self.root:
            raise ValueError("备份目录不可使用链接。")
        return sorted((p for p in self.root.glob("*.json") if NAME.fullmatch(p.stem)
                       and p.is_file() and not p.is_symlink()), reverse=True)

    def save(self, raw, manual=False):
        files = self.entries()
        code = digest(raw)
        if not manual and files and files[0].stem.endswith(code) and files[0].read_bytes() == raw:
            return files[0].stem
        self.root.mkdir(exist_ok=True)
        name = datetime.now().strftime("%Y%m%d-%H%M%S%f") + "-" + code
        target = self.root / (name + ".json")
        tmp = target.with_suffix(".tmp")
        with tmp.open("xb") as output:
            output.write(raw)
        tmp.replace(target)
        for old in files[LIMIT-1:]:
            old.unlink(missing_ok=True)
        self.error = ""
        return name

    def before_save(self, state):
        raw = encode(state)
        if raw != self.previous:
            try:
                if self.previous != encode({"items": []}):
                    self.save(self.previous)
                if state["items"] or state.get("roots"):
                    self.save(raw)
                self.error = ""
            except (ValueError, OSError):
                # A full backup volume must not prevent emergency device revocation.
                self.error = "自动备份失败，请检查存储权限和空间。"
            self.previous = raw

    def read(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError("无效备份编号。")
        file = self.root / (name + ".json")
        if file not in self.entries():
            raise ValueError("该备份已不存在，请刷新。")
        raw = file.read_bytes()
        if not name.endswith(digest(raw)):
            raise ValueError("备份校验失败，当前配置未变更。")
        return json.loads(raw)

    def list(self):
        rows = []
        for file in self.entries():
            try:
                total = len(self.read(file.stem)["items"])
            except (KeyError, TypeError, ValueError, OSError):
                total = None
            rows.append(dict(id=file.stem, created=int(file.stat().st_mtime), count=total))
        return rows

    def prepare(self, name):
        snapshot = self.read(name)
        hub = self.hub
        original = {i["id"]: i for i in hub.state["items"]}
        saved = {i["id"]: i for i in snapshot["items"]}
        # Revalidate changed sources using the normal local project validator, in a
        # scratch library. A duplicate or port collision rejects the entire plan.
        scratch = copy.copy(hub.lib)
        rows = [it for key, it in original.items() if key not in saved]
        scratch.state = dict(hub.state, items=rows)
        report = dict(added=[], changed=[], skipped=[], scripts=[], retained=len(rows), id=name,
                      revision=digest(encode(hub.state)), roots=snapshot["roots"])
        roots = validated_roots(snapshot["roots"], hub.state["roots"])
        for key, item in saved.items():
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{16}", key):
                raise ValueError("备份项目编号不正确。")
            old = original.get(key)
            same = old and item["config"] == old["config"] and item["port"] == old["port"] and item["kind"] == old["kind"]
            if item.get("imported") and not (same and old.get("imported")):
                report["skipped"].append(item["name"])
                if old:
                    rows.append(old)
                continue
            if same:
                restored = dict(old, **{k: item[k] for k in FIELDS}, priority=item.get("priority", 0))
                if cover(item) == "auto":
                    restored.pop("cover", None)
                else:
                    restored["cover"] = item["cover"]
                # Do not expand or revoke current sharing for a metadata-only restore.
            else:
                if item.get("imported") or (old and old.get("imported")) or (old and item["kind"] != old["kind"]):
                    raise ValueError("恢复将改变导入项或项目类型，请先检查项目配置。")
                cfg = item["config"]
                if item["kind"] == "static" and not Path(cfg["path"]).is_file():
                    report["skipped"].append(item["name"])
                    if old:
                        rows.append(old)
                    continue
                data = dict(item, trusted=True, shared=False, cover=cover(item))
                if item["kind"] == "static":
                    data["path"] = source(item)
                    data.update({k: cfg[k] for k in (*FOLDER_FIELDS, "spa") if k in cfg})
                else:
                    data.update({k: cfg[k] for k in ("url", "script", "runtime") if k in cfg})
                if item["kind"] != "link":
                    data["projectPort"] = item["port"]
                if cfg.get("script"):
                    report["scripts"].append(cfg["script"])
                restored = scratch.build(data, True, old)
                restored.update(id=key, shared=False, priority=item.get("priority", 0))
                if cfg.get("restricted") and not restored["config"].get("restricted"):
                    raise ValueError("受限项目缺少原本机访问规则，无法恢复。")
            if any(x["id"] == key or storage_key(x) == storage_key(restored)
                   or (x["port"] and restored["port"] == x["port"]) for x in rows):
                raise ValueError("项目或端口冲突，已保留当前配置。")
            if not old or old != restored:
                report["changed" if old else "added"].append(restored["name"])
            rows.append(restored)
        return report, rows, roots

    async def restore(self, data):
        async with self.hub.lock:
            if self.hub.processes.installing:
                raise ValueError("依赖安装进行中，请稍后恢复配置。")
            report, rows, roots = self.prepare(data.get("id"))
            if data.get("revision") != report["revision"] or data.get("confirm") is not True:
                raise ValueError("请重新预览并确认恢复，当前配置可能已变更。")
            if report["scripts"] and data.get("trust") is not True:
                raise ValueError("请先确认恢复的服务启动脚本。")
            hub = self.hub
            current = hub.state
            self.save(encode(current), manual=True)
            prior = {r["id"]: r for r in current["items"]}
            for item in rows:
                key = item["id"]
                old = prior.get(key)
                if old and (item["config"], item["port"]) != (old["config"], old["port"]):
                    await hub.unmount(key)
                    await hub.visitors.invalidate(key)
                    await hub.processes.stop(key)
            before = dict(current)
            if "servicePolicies" in current:
                unchanged = {it["id"] for it in rows if it["id"] in prior and prior[it["id"]]["config"] == it["config"]}
                current["servicePolicies"] = {k:v for k,v in current["servicePolicies"].items() if k in unchanged}
            if "progressEnabled" in current:
                kept = {it["id"] for it in rows if it["id"] in prior and prior[it["id"]]["config"] == it["config"]}
                current["progressEnabled"] = [k for k in current["progressEnabled"] if k in kept]
            current.update(items=rows, roots=roots)
            try:
                hub.lib.save()
            except Exception:
                current.update(before)
                raise
            return report
