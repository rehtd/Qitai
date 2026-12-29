"""The library lives on the computer. Paths and launch settings stay local."""
from itertools import chain
from pathlib import Path
import errno
import ipaddress
import json
import secrets
import socket
import time
from urllib.parse import urlsplit

from catalog import discover
from manifest import COLORS, ICONS, local_directory, website
from profiles import Profiles
from services import service_config
from static_apps import FOLDER_FIELDS, static_config

FIELDS = ("name", "desc", "group", "icon", "color", "pin")
COVERS = ("auto", "harbor", "music", "hills", "orbit", "plain")


def cover(item):
    name = item.get("cover", "auto")
    if name not in COVERS:
        raise ValueError("请选择内置封面。")
    return name


def validated_roots(values, existing=()):
    if not isinstance(values, list) or len(values) > 12:
        raise ValueError("最多可添加 12 个扫描目录。")
    roots = []
    for value in values:
        raw = clean({"path": value}, "path", 4096).strip('"')
        path = Path(raw)
        if (not path.is_absolute() or path.parent == path or raw.startswith(("//", "\\\\"))
                or any(p.lower() == ".state" for p in path.parts)):
            raise ValueError("请选择本机项目目录，不能扫描整个磁盘或私有数据目录。")
        # A disconnected disk must not prevent removing another saved root.
        if str(path) not in existing:
            path = local_directory(path)
        if path not in roots:
            roots.append(path)
    return [str(root) for root in roots]


def candidate_key(row):
    if row["kind"] == "static":
        path = Path(row["path"])
        return path / (row.get("startPage") or "index.html") if path.is_dir() else path
    if row["kind"] == "service":
        return urlsplit(row["url"]).port
    return row["url"]


def clean(data, key, limit, default=""):
    value = data.get(key, default)
    if (not isinstance(value, str) or len(value) > limit
            or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError("请检查输入格式和长度。")
    return value.strip()


def _available(port, address=None):
    # New origins need to be free on loopback and the selected sharing interface.
    # A disconnected adapter must not prevent offline project registration.
    try:
        ip = ipaddress.IPv4Address(address) if address else None
    except ValueError:
        ip = None
    if ip and not ip.is_unspecified and not ip.is_multicast and str(ip) != "127.0.0.1":
        try:
            with socket.socket() as shared:
                shared.bind((str(ip), port))
        except OSError as exc:
            if exc.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(exc, "winerror", None) in (10048, 10013):
                return False
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def source(item):
    config = item["config"]
    if item["kind"] == "static":
        return config["path" if config["scope"] == "single" else "root"]
    return config["url"]


def storage_key(item):
    if item["kind"] == "static":
        return Path(item["config"]["path"])
    if item["kind"] == "service":
        return item["config"]["target"]
    return item["config"]["url"]


def describe(item, local, owned=False):
    config = item["config"]
    public = {k: item[k] for k in (*FIELDS, "id", "kind", "last", "shared")}
    public.update(cover=item.get("cover", "auto"), imported=bool(item.get("imported")), priority=item.get("priority", 0))
    if item["kind"] == "static":
        public["missing"] = not Path(config["path"]).is_file()
        public["scope"] = config["scope"]
        public["format"] = Path(config["path"]).suffix[1:].upper()
    if item["kind"] == "service":
        public["managed"] = bool(config.get("script"))
        public["owned"] = owned
    if local:
        if "manifest" in item:
            public.update(manifest=item["manifest"], version=item.get("version", ""))
        if item["kind"] != "link":
            public["projectPort"] = item["port"]
        public["config"] = config
        public["source"] = source(item)
    elif item["kind"] == "link":
        public["source"] = config["url"]
    return public


class Library:
    def __init__(self, folder, base=None, port=8787):
        self.profiles = Profiles(folder)
        self.port = port
        self.visitor_ports = set()
        folder.mkdir(exist_ok=True, parents=True)
        self.path = folder / "library.json"
        if self.path.exists():
            self.state = json.loads(self.path.read_text("utf-8"))
            if self.state.get("version") != 1:
                raise ValueError("Unknown project library version")
        else:
            self.state = dict(version=1, items=[], devices=[], address="", nextPort=18701,
                              roots=validated_roots([str(base)]) if base is not None else [])
            self.save()
        self.state.setdefault("roots", [])

    def suggestions(self):
        roots = [Path(root) for root in self.state["roots"]]
        seen = {storage_key(it) for it in self.state["items"]}
        result = []
        found = chain.from_iterable(discover(root) for root in roots)
        for row in chain(self.profiles.candidates(roots), found):
            key = candidate_key(row)
            if key not in seen:
                seen.add(key)
                result.append(row)
        return result

    before_save = None

    def save(self):
        if self.before_save:
            self.before_save(self.state)
        tmp = self.path.with_suffix(".new")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def find(self, key, local=True):
        for item in self.state["items"]:
            if item["id"] == key and (local or item["shared"]):
                return item
        raise ValueError("找不到此项目，请刷新后重试。")

    def check_service_port(self, target):
        if target in {self.port, *self.visitor_ports, *(it["port"] for it in self.state["items"])}:
            raise ValueError("这个端口已由栖台使用。请填写项目自身的 HTTP 端口。")

    def build(self, data, local, old=None):
        kind = old["kind"] if old else data.get("kind")
        if not local and kind != "link" and not old:
            raise ValueError("请在电脑端接入本机项目。")
        if old and (old.get("imported") or (not local and kind != "link")):
            config = old["config"]
        elif kind == "link":
            config = website(clean(data, "url", 4096, source(old) if old else ""))
        elif kind == "static":
            path = clean(data, "path", 4096, source(old) if old else "").strip('"')
            unchanged = old and source(old) == path
            previous = old["config"] if unchanged else {}
            options = {k: data.get(k, previous.get(k)) for k in FOLDER_FIELDS if k in data or k in previous}
            if unchanged and all(v == previous.get(k, "" if k == "startPage" else []) for k, v in options.items()):
                config = dict(previous)
            else:
                config = static_config(path, **options)
                if unchanged and previous.get("restricted") and "allow" not in self.profiles.site(config):
                    raise ValueError("请先恢复此项目的本机访问规则。")
                entry = Path(config["path"])
                if any(p.lower() == ".state" for p in entry.parts) and entry.parent != self.path.parent / "imports":
                    raise ValueError("不能共享栖台的私有数据目录。")
                if "allow" in self.profiles.site(config):
                    config["restricted"] = True
            if config.get("restricted"):
                config.pop("spa", None)
            else:
                config["spa"] = data.get("spa", config.get("spa")) is True
        elif kind == "service":
            previous = old["config"] if old else {}
            config = service_config(clean(data, "url", 4096, previous.get("url", "")),
                                    clean(data, "script", 4096, previous.get("script", "")),
                                    clean(data, "runtime", 20, previous.get("runtime", "")),
                                    clean(data, "nodeRoot", 4096, previous.get("nodeRoot", "")))
            self.check_service_port(config["target"])
            if config.get("script") and config != previous and data.get("trusted") is not True:
                raise ValueError("请确认你信任此脚本。")
        else:
            raise ValueError("不支持这个项目类型。")

        info = {**(old or {}), **data}
        inferred = config.get("title") or urlsplit(config.get("url", "")).netloc
        entry = dict(id=old["id"] if old else secrets.token_hex(8), kind=kind, config=config,
                     name=clean(info, "name", 60) or inferred[:60], desc=clean(info, "desc", 150),
                     group=clean(info, "group", 20) or "未分类", color=clean(info, "color", 12, "teal"),
                     icon=clean(info, "icon", 12, "globe" if kind == "link" else "box"),
                     pin=info.get("pin") is True, last=old["last"] if old else 0,
                     shared=(info.get("shared", kind != "service") is True if local else (old["shared"] if old else True)))
        if cover(info) != "auto":
            entry["cover"] = info["cover"]
        if old and config == old["config"] and "manifest" in old:
            entry.update(manifest=old["manifest"], version=old.get("version", ""))
        if local and data.get("manifest"):
            manifest = Path(clean(data, "manifest", 4096))
            if not manifest.is_absolute() or manifest.name != "qitai.json":
                raise ValueError("请选择本机的 qitai.json。")
            entry.update(manifest=str(manifest), version=clean(data, "version", 64))
        if old and old.get("imported"):
            entry["imported"] = True
        if old:
            entry["priority"] = old.get("priority", 0)
        if entry["pin"] and (not old or not old["pin"]):
            entry["priority"] = int(time.time() * 1000)
        if entry["icon"] not in ICONS or entry["color"] not in COLORS:
            raise ValueError("请选择列表中的图标或颜色。")
        taken = {self.port, *self.visitor_ports}
        for other in self.state["items"]:
            taken.update((other["port"], other["config"].get("target")))
            if other["id"] != entry["id"] and storage_key(other) == storage_key(entry):
                if not local and not other["shared"]:
                    raise ValueError("暂时无法添加这个入口。")
                raise ValueError("已添加为「" + other["name"] + "」。")
        preferred = self.profiles.site(config).get("preferredPort")
        requested = data.get("projectPort") if local else None
        keep = old and storage_key(old) == storage_key(entry)
        taken.add(config.get("target"))
        if kind == "link":
            entry["port"] = 0
        elif requested is not None:
            if type(requested) is not int or not 1024 <= requested <= 65535:
                raise ValueError("项目端口应为 1024 至 65535 之间的整数。")
            if not (keep and requested == old["port"]) and (requested in taken or not _available(requested, self.state.get('address'))):
                raise ValueError("该项目端口已被占用或不可用，请换一个端口。")
            entry["port"] = requested
        elif keep:
            entry["port"] = old["port"]
        elif preferred and preferred not in taken:
            entry["port"] = preferred
        else:
            # Never move an existing origin automatically. Reuse would mix browser data.
            port = self.state["nextPort"]
            for _ in range(512):
                if port >= 65000:
                    raise ValueError("可用项目端口已用完，请手动指定。")
                if port not in taken and _available(port, self.state.get('address')):
                    break
                port += 1
            else:
                raise ValueError("找不到空闲端口，请手动指定项目端口。")
            entry["port"] = port
            self.state["nextPort"] = port + 1
        return entry

    def replace(self, item):
        items = self.state["items"]
        for idx, other in enumerate(items):
            if item["id"] == other["id"]:
                items[idx] = item
                break
        else:
            items.append(item)
        self.save()

    def opened(self, item):
        item["last"] = int(time.time() * 1000)
        self.save()
