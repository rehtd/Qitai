"""Encrypted, operator-initiated transfers between Qitai instances.

Only a local manager may reach this module. Restore never merges two libraries.
A transport archive is inert until authentication, schema validation, inspection
of the selected destinations and a second, matching, explicit confirmation.
"""
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import time
import zipfile

from aiohttp import web
from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives.serialization import pkcs12

from backups import encode
from library import FIELDS, clean, source, validated_roots
from manifest import local_directory
from offline import _directory, _ordinary, _paths, _safe_path
from profiles import Profiles
from progress import validate_snapshot
from releases import Releases
from static_apps import FOLDER_FIELDS, _locate, static_config

MAGIC = b"Qitai-v1\0"
MIB = 1024 * 1024
MAX_BYTES = 4 * 1024 * MIB
MAX_ENTRIES = 20000
MAX_METADATA = 8 * MIB
KEY = re.compile("[0-9a-f]{16}")
IDENTITY = {"mobile/signing-key.pem", "android/qitai.p12", "android/password.txt"}
INVALID = "备份格式不正确或内容不完整。"
UNSAFE = "路径不安全。请选择本机的普通文件或目录，不要使用链接或私有目录。"


def _require(ok, message=INVALID):
    if not ok:
        raise ValueError(message)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def _path(value, *, backup=False):
    path = Path(value)
    _require(path.is_absolute() and not str(value).startswith(("//", "\\\\"))
             and all(p != ".." and (backup or p.casefold() != ".state") and ":" not in p for p in path.parts[1:]), UNSAFE)
    return path


def _destination(value, private):
    folder = local_directory(_path(value))
    _require(not folder.is_relative_to(private) and folder != folder.parent, UNSAFE)
    return folder


def _regular(path):
    _require(all(_directory(p) for p in reversed(path.parents)) and _ordinary(path.lstat())
             and path.resolve(strict=True) == path, UNSAFE)
    return path


def _cipher(password, salt, nonce):
    _require(isinstance(password, str) and 12 <= len(password) <= 256
             and password == password.strip(), "请用 12 至 256 个字符的密码，首尾不能有空格。")
    key = Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(password.encode())
    return Cipher(algorithms.AES(key), modes.GCM(nonce))


def _encrypt(plain, target, password):
    # Standard AES-256-GCM streaming API. No plaintext names in the outer file.
    salt, nonce = os.urandom(16), os.urandom(12)
    writer = _cipher(password, salt, nonce).encryptor()
    prefix = MAGIC + salt + nonce
    writer.authenticate_additional_data(prefix)
    plain.seek(0)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(prefix)
            while chunk := plain.read(MIB):
                output.write(writer.update(chunk))
            output.write(writer.finalize())
            output.write(writer.tag)
            output.flush()
            os.fsync(output.fileno())
            output.close()
            _require(not os.path.lexists(target), "备份文件已存在。")
            temp.rename(target)
        finally:
            output.close()
            temp.unlink(missing_ok=True)


def _decrypt(path, plain, password):
    # Do not parse or expose the unnamed temporary file until GCM authenticates it.
    digest = hashlib.sha256()
    with _regular(path).open("rb") as src:
        size = os.fstat(src.fileno()).st_size
        _require(size <= MAX_BYTES + 64 * MIB, "备份文件超过容量上限。")
        head = src.read(len(MAGIC) + 28)
        _require(head.startswith(MAGIC) and len(head) == len(MAGIC) + 28)
        digest.update(head)
        reader = _cipher(password, head[-28:-12], head[-12:]).decryptor()
        reader.authenticate_additional_data(head)
        left = size - len(head) - 16
        _require(left > 0)
        while left:
            chunk = src.read(min(left, MIB))
            _require(chunk)
            digest.update(chunk)
            plain.write(reader.update(chunk))
            left -= len(chunk)
        tag = src.read(16)
        _require(len(tag) == 16 and not src.read(1))
        digest.update(tag)
        try:
            plain.write(reader.finalize_with_tag(tag))
        except InvalidTag as exc:
            raise ValueError("密码错误或备份内容已损坏。") from exc
    plain.seek(0)
    return digest.hexdigest()


def _allowed(name):
    if not _safe_path(name):
        return False
    if name in IDENTITY or name in ("catalog.json", "profiles.json"):
        return True
    if re.fullmatch(r"mobile/[1-9][0-9]{0,9}\.(json|zip)|adapters/[A-Za-z0-9_-]+\.js|"
                    r"progress/[0-9a-f]{16}\.json", name):
        return True
    parts = name.split("/")
    return (len(parts) == 2 and parts[0] == "imports"
            or len(parts) >= 3 and parts[0] == "projects" and KEY.fullmatch(parts[1]))


class Archive:
    """Use only stored ZIP entries. Check the same limits on both ends."""
    def __init__(self, archive):
        self.archive = archive
        self.names = set()
        self.total = 0

    def count(self, name, size):
        _require(_allowed(name) and name.casefold() not in self.names, "备份中存在重复或无效的文件名。")
        self.names.add(name.casefold())
        self.total += size
        large = name.split("/")[0] in ("projects", "imports")
        _require(len(self.names) <= MAX_ENTRIES and len(name.encode()) <= 1024
                 and size <= (256 * MIB if large else MAX_METADATA)
                 and self.total <= MAX_BYTES, "备份超限。最多 2 万个文件，单个资源 256 MiB，总计 4 GiB。")

    def add(self, name, path):
        info = _regular(path).stat()
        self.count(name, info.st_size)
        with path.open("rb") as src, self.archive.open(name, "w") as out:
            _require(os.path.samestat(info, os.fstat(src.fileno())), UNSAFE)
            shutil.copyfileobj(src, out, MIB)
            _require(src.tell() == info.st_size and path.stat().st_mtime_ns == info.st_mtime_ns,
                     "备份时有文件正在变动，请稍后重试。")

    def extract(self, stage):
        for member in self.archive.infolist():
            name = member.filename
            _require(member.orig_filename == name and member.compress_type == zipfile.ZIP_STORED
                     and member.file_size == member.compress_size and not member.flag_bits & 1)
            self.count(name, member.file_size)
            path = stage / name
            _require(path.is_relative_to(stage), UNSAFE)
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self.archive.open(member) as src, path.open("xb") as out:
                os.chmod(path, 0o600)
                shutil.copyfileobj(src, out, MIB)
                _require(out.tell() == member.file_size)
        _require("catalog.json" in self.names)


def _read(path):
    return json.loads(path.read_text("utf-8-sig"))


def _identity(folder, web_root):
    for name in IDENTITY:
        if os.path.lexists(folder / name):
            _regular(folder / name)
    android = folder / "android"
    password = android / "password.txt"
    key = android / "qitai.p12"
    _require(password.exists() == key.exists(), "个人 APK 签名文件不完整。")
    if key.exists():
        private_key, certificate, _ = pkcs12.load_key_and_certificates(
            key.read_bytes(), password.read_bytes().strip())
        _require(private_key and certificate, "个人 APK 签名无效。")
    result = dict(personal=key.exists(), fingerprint="", versions=[])
    if (folder / "mobile").exists():
        releases = Releases(folder, web_root)
        versions = releases._versions()
        pem = releases.root / "signing-key.pem"
        _require(not versions or pem.exists(), "手机发布签名文件缺失。")
        if pem.exists():
            _require(versions, "尚未完成首次手机发布，请先检查手机版本。")
            result.update(fingerprint=releases.identity_fingerprint(), versions=versions)
            for version in versions:
                releases._read_release(version)
    return result


def _selected(archive, item, hub):
    config, site = hub.offline._rules(dict(item, shared=True))
    found = False
    for relative in _paths(config):
        if "/" + relative in site.get("links", {}):
            continue
        try:
            path = _locate("/" + relative, config)
        except web.HTTPNotFound:
            continue
        if path.relative_to(config["root"]).as_posix() != relative:
            continue
        archive.add("projects/" + item["id"] + "/" + relative, path)
        found |= path == Path(config["path"])
    _require(found, "无法读取「" + item["name"] + "」的入口。")


def _export(hub, target, password, selected):
    root = hub.lib.path.parent
    state = copy.deepcopy(hub.state)
    items = state["items"]
    choices = {i["id"] for i in items if i["kind"] == "static" and not i.get("imported")}
    _require(isinstance(selected, list) and set(selected) <= choices, "请选择有效的静态项目。")
    identity = _identity(root, hub.mobile.releases.web)
    meta = dict(version=1, created=int(time.time()), embedded=sorted(set(selected)),
                items=items, roots=state.get("roots", []), nextPort=state["nextPort"],
                progressEnabled=state.get("progressEnabled", []))
    with tempfile.TemporaryFile(dir=root) as plain:
        with zipfile.ZipFile(plain, "w") as bundle:
            archive = Archive(bundle)
            catalog = _json(meta)
            archive.count("catalog.json", len(catalog))
            bundle.writestr("catalog.json", catalog)
            for name in (*sorted(IDENTITY), "profiles.json"):
                if os.path.lexists(root / name):
                    archive.add(name, root / name)
            for version in identity["versions"]:
                for ext in ("zip", "json"):
                    name = f"mobile/{version}.{ext}"
                    archive.add(name, root / name)
            if (root / "adapters").exists():
                _require(_directory(root / "adapters"), UNSAFE)
                for path in (root / "adapters").glob("*.js"):
                    archive.add("adapters/" + path.name, path)
            for item in items:
                key = item["id"]
                _require(KEY.fullmatch(key))
                if item.get("imported"):
                    path = Path(item["config"]["path"])
                    _require(path.parent == root / "imports" and item["config"]["scope"] == "single")
                    archive.add("imports/" + path.name, path)
                elif key in selected:
                    _selected(archive, item, hub)
                progress = root / "progress" / (key + ".json")
                if os.path.lexists(progress):
                    validate_snapshot(_read(_regular(progress)))
                    archive.add("progress/" + progress.name, progress)
        _encrypt(plain, target, password)
    return dict(path=str(target), projectCount=len(items), files=len(archive.names),
                bytes=target.stat().st_size, identity=identity)


def _blocked(hub):
    state = hub.state
    folder = hub.lib.path.parent
    if (state["items"] or state["devices"] or state["address"] or state.get("roots")
            or state.get("progressEnabled") or state.get("servicePolicies")
            or hub.sites or hub.invite or hub.grants or hub.tickets
            or hub.visitors.shares or hub.visitors.live or hub.lib.visitor_ports
            or any(ip != "127.0.0.1" for ip in hub.managers)):
        return "仅能在未配对、未共享且没有项目和扫描目录的新实例中恢复。当前库不会被覆盖。"
    for name in ("profiles.json", "adapters", "imports", "android", "progress", "backups", "sharing"):
        path = folder / name
        if os.path.lexists(path) and (not _directory(path) or any(path.iterdir())):
            return "当前实例已有本机配置、签名、项目文件或历史记录。请在全新实例恢复。"
    mobile = folder / "mobile"
    if os.path.lexists(mobile) and (not _directory(mobile) or any(
            not _allowed("mobile/" + path.name) for path in mobile.iterdir())):
        return "本机已有其他手机发布文件，请在全新实例恢复。"
    return ""


def _profiles(stage, entries, trusted):
    path = stage / "profiles.json"
    if not path.exists():
        return Profiles(stage), 0
    Profiles(stage)  # validate before remapping
    sites = []
    scripts = 0
    for site in _read(path).get("sites", []):
        if site["entry"] not in entries:
            continue
        site["entry"] = entries[site["entry"]]
        site["links"] = {k: entries[v] for k, v in site.get("links", {}).items() if v in entries}
        scripts += len(site.get("mobile", {}))
        for script in site.get("mobile", {}).values():
            _require((stage / "adapters" / script).is_file(), "备份缺少手机适配脚本。")
        if not trusted:
            site.pop("mobile", None)
        sites.append(site)
    # Do not restore executable discovery suggestions from a different machine.
    path.write_bytes(_json(dict(sites=sites)))
    return Profiles(stage), scripts


def _check_files(stage, all_names, meta):
    ids = set()
    copies = set()
    choices = set()
    _require(meta["version"] == 1 and isinstance(meta["items"], list))
    for item in meta["items"]:
        key = item["id"]
        _require(KEY.fullmatch(key) and key not in ids)
        ids.add(key)
        if item.get("imported"):
            _require(item["kind"] == "static" and item["config"]["scope"] == "single")
            copies.add("imports/" + Path(item["config"]["path"]).name.casefold())
        elif item["kind"] == "static":
            choices.add(key)
    embedded = set(meta["embedded"])
    _require(embedded <= choices and set(meta["progressEnabled"]) <= ids)
    _require({n for n in all_names if n.startswith("imports/")} == copies)
    _require({n.split("/")[1] for n in all_names if n.startswith("projects/")} == embedded)
    progress = set()
    for path in (stage / "progress").glob("*.json"):
        _require(path.stem in ids)
        validate_snapshot(_read(path))
        progress.add(path.stem)
    return progress


def _plan(hub, stage, digest, names, data):
    root = hub.lib.path.parent
    meta = _read(stage / "catalog.json")
    progress = _check_files(stage, names, meta)
    identity = _identity(stage, hub.mobile.releases.web)
    expected = {"mobile/" + str(v) + "." + ext for v in identity["versions"] for ext in ("json", "zip")}
    _require({n for n in names if n.startswith("mobile/")} - IDENTITY == expected)
    report = dict(archive=digest, identity=identity, blocked=_blocked(hub), created=meta["created"],
                  files=len(names), projectCount=len(meta["items"]), paths=[], scripts=[], warnings=[],
                  progress=len(progress), errors=[], destination="", adapters=0)
    scratch = copy.copy(hub.lib)
    scratch.state = dict(version=1, items=[], devices=[], address="", roots=[], progressEnabled=[],
                         nextPort=meta["nextPort"])
    _require(type(meta["nextPort"]) is int and 1024 <= meta["nextPort"] <= 65535)
    for scan in meta["roots"]:
        try:
            scratch.state["roots"] = validated_roots(scratch.state["roots"] + [scan])
        except (ValueError, OSError):
            report["warnings"].append("跳过不可用的扫描目录 " + str(scan))
    if meta["embedded"]:
        folder = data.get("folder")
        if folder:
            target = _destination(folder, root) / ("Qitai-" + digest[:12])
            if os.path.lexists(target):
                report["errors"].append("目标子目录已存在，请选择其他目录。")
            report["destination"] = str(target)
        else:
            report["errors"].append("请选择还原项目文件的目录。")
    paths = data.get("paths", {})
    entries, configs = {}, {}
    for item in meta["items"]:
        cfg, key = item["config"], item["id"]
        if item["kind"] != "static":
            continue
        old = cfg["path"]
        single = cfg["scope"] == "single"
        _require(single or cfg["scope"] == "folder")
        embedded = key in meta["embedded"]
        if item.get("imported") or embedded:
            sub = Path("imports") if item.get("imported") else Path("projects") / key
            selected = stage / sub
            final = root / sub if item.get("imported") else Path(report["destination"]) / key
            if single:
                selected /= Path(old).name
        else:
            raw = paths.get(key, source(item))
            row = dict(id=key, name=item["name"], kind="file" if single else "folder", path=raw, valid=False)
            report["paths"].append(row)
            try:
                selected = _path(raw)
                if single:
                    local_directory(selected.parent)
                    _regular(selected)
                else:
                    local_directory(selected)
                _require(not selected.is_relative_to(root), UNSAFE)
                final = selected.parent if single else selected
            except (ValueError, OSError):
                report["errors"].append("请重新定位「" + item["name"] + "」。")
                continue
        try:
            checked = static_config(str(selected), **{f: cfg[f] for f in FOLDER_FIELDS if f in cfg})
            _require(checked["scope"] == cfg["scope"])
        except ValueError as exc:
            report["errors"].append(item["name"] + " · " + str(exc))
            continue
        if not embedded and not item.get("imported"):
            row["valid"] = True
        entries[old] = str(final / Path(checked["path"]).name)
        configs[key] = checked
    if report["errors"]:
        return report, None
    scratch.profiles, report["adapters"] = _profiles(stage, entries, data.get("adapters") is True)
    for item in meta["items"]:
        cfg, kind, key = item["config"], item["kind"], item["id"]
        options = {field: item[field] for field in FIELDS}
        options.update(kind=kind, shared=False, cover=item.get("cover", "auto"))
        if kind != "link":
            options["projectPort"] = item["port"]
        old = None
        if kind == "static":
            checked = configs[key]
            final = Path(entries[cfg["path"]])
            site = scratch.profiles.site({"path": str(final)})
            _require(not cfg.get("restricted") or "allow" in site, "缺少项目访问规则，无法安全还原。")
            if "allow" in site:
                checked["restricted"] = True
            else:
                checked["spa"] = cfg.get("spa") is True
            if key in meta["embedded"]:
                # Only the same public assets that the static server accepts may be installed.
                working = dict(checked, allow=site.get("allow"), spa=False)
                for path in (stage / "projects" / key).rglob("*"):
                    if path.is_file():
                        relative = path.relative_to(stage / "projects" / key).as_posix()
                        _require(_locate("/" + relative, working) == path)
            checked.update(path=str(final), root=str(final.parent))
            # This config already passed static_config at its staging location.
            # Use Library's immutable-copy branch for the not-yet-installed path.
            old = dict(kind=kind, config=checked, imported=True, id=key, shared=False,
                       last=0, port=0, pin=False)
        else:
            options["url"] = cfg["url"]
            if cfg.get("script"):
                report["scripts"].append(dict(name=item["name"], path=cfg["script"]))
        try:
            restored = scratch.build(options, True, old)
        except ValueError as exc:
            report["errors"].append(item["name"] + " · " + str(exc))
            continue
        if not item.get("imported"):
            restored.pop("imported", None)
        for field in ("last", "priority"):
            value = item.get(field, 0)
            _require(type(value) is int and 0 <= value < 2**53)
            restored[field] = value
        restored["id"] = key
        if item.get("manifest") and kind == "static" and entries[cfg["path"]] == cfg["path"]:
            manifest = _path(item["manifest"])
            if manifest.name == "qitai.json" and manifest.is_file():
                restored.update(manifest=str(manifest), version=clean(item, "version", 64))
        scratch.state["items"].append(restored)
        if key in meta["progressEnabled"]:
            if key in meta["embedded"] or item.get("imported"):
                scratch.state["progressEnabled"].append(key)
            else:
                report["warnings"].append("请核对「" + item["name"] + "」后再开启进度同步。")
    report["roots"] = scratch.state["roots"]
    return report, scratch.state


def _commit(hub, stage, state, report, password):
    root = hub.lib.path.parent
    _require(not _blocked(hub), "当前实例已变化，请重新检查。")
    rollback = root / ("before-migration-" + secrets.token_hex(8) + ".qitai")
    _export(hub, rollback, password, [])
    (stage / "library.json").write_bytes(_json(state))
    before = stage / "original"
    before.mkdir()
    installed = []
    external = None
    try:
        if report["destination"]:
            target = Path(report["destination"])
            target.mkdir(mode=0o700)
            external = target
            shutil.copytree(stage / "projects", target, dirs_exist_ok=True)
        for name in ("android", "mobile", "adapters", "profiles.json", "imports", "progress", "library.json"):
            new, live = stage / name, root / name
            if not new.exists():
                continue
            if os.path.lexists(live):
                if name not in ("mobile", "library.json"):
                    _require(_directory(live) and not any(live.iterdir()), "目标已变化，请重新检查。")
                live.rename(before / name)
            installed.append(name)
            new.rename(live)
        profiles = Profiles(root)
    except BaseException:
        for name in reversed(installed):
            live = root / name
            if live.exists():
                live.rename(stage / name)
            if (before / name).exists():
                (before / name).rename(live)
        if external:
            shutil.rmtree(external)
        raise
    hub.state.clear()
    hub.state.update(state)
    hub.lib.profiles = hub.offline.profiles = hub.visitors.files.profiles = profiles
    hub.maintenance.history.previous = encode(state)
    hub.mobile.versions.clear()
    return dict(count=len(state["items"]), rollback=str(rollback), destination=report["destination"])


class Migration:
    def __init__(self, hub):
        self.hub = hub
        self.ticket = None
        self.busy = asyncio.Lock()

    def _run(self, action, data):
        hub = self.hub
        root = hub.lib.path.parent
        password = data.get("password")
        if action == "migration/export":
            folder = _destination(data.get("folder", ""), root)
            name = time.strftime("Qitai-%Y%m%d-%H%M%S-") + secrets.token_hex(4) + ".qitai"
            return _export(hub, folder / name, password, data.get("selected", []))
        _require(action in ("migration/preview", "migration/restore"), "没有这个迁移操作。")
        path = _path(data.get("path", ""), backup=True)
        _require(path.suffix.lower() == ".qitai", "请选择 .qitai 加密备份。")
        with tempfile.TemporaryDirectory(dir=root) as folder:
            stage = Path(folder)
            with tempfile.TemporaryFile(dir=root) as plain:
                digest = _decrypt(path, plain, password)
                with zipfile.ZipFile(plain) as bundle:
                    archive = Archive(bundle)
                    archive.extract(stage)
            report, state = _plan(hub, stage, digest, archive.names, data)
            revision = hashlib.sha256(_json([report, state, data.get("adapters") is True])).digest()
            if action == "migration/preview":
                if not report["errors"] and not report["blocked"]:
                    token = secrets.token_urlsafe(24)
                    self.ticket = (token, revision, time.monotonic() + 300)
                    report["token"] = token
                return report
            ticket, self.ticket = self.ticket, None
            _require(ticket and ticket[0] == data.get("token") and ticket[1] == revision
                     and time.monotonic() <= ticket[2] and data.get("confirmed") is True
                     and not report["errors"] and not report["blocked"],
                     "请重新检查备份并确认恢复。")
            return _commit(hub, stage, state, report, password)

    async def handle(self, action, data):
        if action == "migration/options":
            items = [dict(id=i["id"], name=i["name"], path=source(i))
                     for i in self.hub.state["items"] if i["kind"] == "static" and not i.get("imported")]
            return dict(items=items, blocked=_blocked(self.hub))
        if self.busy.locked():
            raise ValueError("正在备份或恢复，请稍后再试。")
        async with self.busy, self.hub.lock, self.hub.mobile.writer:
            # A disconnected browser must not release the locks mid-transaction.
            task = asyncio.create_task(asyncio.to_thread(self._run, action, data))
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
            except (TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError,
                    zipfile.BadZipFile, UnsupportedAlgorithm, web.HTTPException) as exc:
                raise ValueError(INVALID) from exc
            except OSError as exc:
                raise ValueError("迁移读写失败，请检查文件权限、可用空间与路径。") from exc
