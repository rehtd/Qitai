"""Wire format, portable paths and detached publisher signatures.

The share station stores the signed payload unchanged. Clients verify the exact
bytes, pin the first publisher per work and never treat a manifest as a command.
"""
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import unicodedata

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


CHUNK = 256 * 1024
MIB = 1024 * 1024
MAX_FILE = 1024 * MIB
MAX_TOTAL = 4096 * MIB
MAX_FILES = 6000
MAX_PAYLOAD = 2 * MIB
MAX_RESPONSE = 4 * MIB
HEX = re.compile(r"[0-9a-f]{64}")
WORK = re.compile(r"[0-9a-f]{24}")
TOKEN = re.compile(r"[-_A-Za-z0-9]{43}")
IDENT = re.compile(r"[0-9a-f]{16}")
APP = "qitai-share-v1"
_UNSAFE = re.compile(r'[\x00-\x1f<>:"|?*\\\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|clock\$|conin\$|conout\$|(?:com|lpt)[0-9¹²³])(?: *\..*)?", re.I)
_PRIVATE = re.compile(
    r"(?:^|[-_. ])(?:private|passwd|passwords?|credentials?|secrets?|tokens?|keys?|keystore|wallet|"
    r"cookies?|settings|accounts?|env|database|id_rsa|id_ed25519|id_ecdsa|id_dsa|"
    r"service[-_]?account|apikey|api[-_]key|config|auth|profiles|local\.properties)(?:[-_. ]|$)", re.I)
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "private", "secrets", "logs", "log",
             "backups", "backup", "ssh", "appdata", "system volume information", "$recycle.bin"}
SKIP_EXT = {".pem", ".key", ".pfx", ".p12", ".jks", ".kdbx", ".sqlite", ".sqlite3", ".db", ".qitai",
            ".db3", ".der", ".keystore", ".log", ".bak", ".tmp", ".lnk", ".url", ".reg", ".rdp", ".ppk"}
WEB_TYPES = {
    "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8",
    "css": "text/css", "js": "text/javascript", "mjs": "text/javascript",
    "json": "application/json", "webmanifest": "application/manifest+json",
    "wasm": "application/wasm", "txt": "text/plain; charset=utf-8", "vtt": "text/vtt",
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "bmp": "image/bmp", "png": "image/png",
    "webp": "image/webp", "svg": "image/svg+xml", "gif": "image/gif", "apng": "image/apng",
    "avif": "image/avif", "ico": "image/x-icon", "mp3": "audio/mpeg", "wav": "audio/wav",
    "ogg": "audio/ogg", "oga": "audio/ogg", "m4a": "audio/mp4", "aac": "audio/aac",
    "opus": "audio/ogg", "flac": "audio/flac", "mp4": "video/mp4", "webm": "video/webm",
    "m4v": "video/mp4", "mov": "video/quicktime", "ogv": "video/ogg", "pdf": "application/pdf",
    "woff2": "font/woff2", "woff": "font/woff", "ttf": "font/ttf", "otf": "font/otf",
    "eot": "application/vnd.ms-fontobject", "csv": "text/csv", "tsv": "text/tab-separated-values",
    "glb": "model/gltf-binary", "gltf": "model/gltf+json", "geojson": "application/geo+json",
    "topojson": "application/json", "bin": "application/octet-stream", "ktx2": "image/ktx2",
    "data": "application/octet-stream", "m3u8": "application/vnd.apple.mpegurl", "m4s": "video/iso.segment",
}
TEXT_PREVIEW = {"md", "txt", "csv", "tsv", "json", "yaml", "yml", "toml"}
_PROTECTED = {"library.json", "visitors.json", "qitai.json", "desktop.ini", "thumbs.db", "ntuser.dat",
              "publisher.json", "received.json", "station.sqlite3", "station.sqlite3-wal", "station.sqlite3-shm"}
_RESERVED = {"__launch", "__grant", "__qitai_enter", "__qitai_progress", "__qitai_sync.js", "_qitai"}


def require(test, message="分享数据无效，请重新获取。"):
    if not test:
        raise ValueError(message)


def text(value, limit, required=False):
    require(isinstance(value, str) and len(value) <= limit and (not required or value.strip())
            and all(c.isprintable() or c in "\n\t\r" for c in value), "文字为空、过长或含有不允许的字符。")
    return value.strip()


def number(value, low, high):
    require(type(value) is int and low <= value <= high, "数值超出允许的范围。")
    return value


def ident(value, pattern=WORK):
    require(isinstance(value, str) and pattern.fullmatch(value), "编号或链接格式无效。")
    return value


def encoded(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, sort_keys=True,
                      allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def token():
    return secrets.token_urlsafe(32)


def token_hash(value):
    return digest(ident(value, TOKEN).encode("ascii"))


def read_json(raw):
    try:
        value = json.loads(raw.decode("utf-8"))
        require(isinstance(value, dict))
        return value
    except (UnicodeError, ValueError, RecursionError, TypeError, OverflowError) as exc:
        raise ValueError("无法读取分享信息。") from exc


def guard_location(path):
    """Storage directories belong to this installation, never follow a redirected tree."""
    path = Path(path)
    try:
        require(path.absolute() == path.resolve() and not path.is_symlink(),
                "分享数据目录被重定向，操作已停止。")
    except (RuntimeError, OSError) as exc:
        raise ValueError("无法读取分享数据目录。") from exc


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def ordinary(info):
    mask = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & mask)


def safe_name(part):
    if not isinstance(part, str) or not part or part.startswith(".") or part.strip() != part:
        return False
    name = unicodedata.normalize("NFKC", part).casefold()
    return (len(part) <= 200 and len(part.encode("utf8", "replace")) <= 240
            and not name.startswith(".") and not name.endswith((".", " ")) and "/" not in name
            and not _UNSAFE.search(name) and not _DEVICE.fullmatch(name)
            and name not in SKIP_DIRS | _PROTECTED and not _PRIVATE.search(name)
            and not name.endswith(("-wal", "-shm", "-journal"))
            and Path(name).suffix not in SKIP_EXT)


def valid_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 768 and path.count("/") <= 32
            and all(safe_name(part) for part in path.split("/"))
            and path.split("/")[0].casefold() not in _RESERVED)


def suffix(name):
    return Path(name).suffix[1:].lower()


def preview_type(name):
    ext = suffix(name)
    if ext in TEXT_PREVIEW:
        return "text/plain; charset=utf-8"
    mime = WEB_TYPES.get(ext, "")
    if ext != "svg" and (mime.startswith(("image/", "audio/", "video/")) or ext == "pdf"):
        return mime
    return ""


def validate(manifest):
    require(isinstance(manifest, dict) and set(manifest) == {
        "app", "work", "revision", "kind", "title", "author", "description", "license",
        "entry", "spa", "note", "created", "files"}, "无法识别这个项目包。")
    require(manifest["app"] == APP)
    ident(manifest["work"])
    number(manifest["revision"], 1, 10000000)
    number(manifest["created"], 1, 4102444800)
    for key, limit in [("title", 80), ("author", 80), ("description", 800), ("license", 120), ("note", 600)]:
        require(text(manifest[key], limit, key in ("title", "author")) == manifest[key])
    kind, entry = manifest["kind"], manifest["entry"]
    require(kind in ("web", "files") and type(manifest["spa"]) is bool and isinstance(entry, str))
    rows = manifest["files"]
    require(isinstance(rows, list) and 0 < len(rows) <= MAX_FILES, "每份分享需包含 1 至 6000 个文件。")
    paths, folders, sizes, total = set(), set(), {}, 0
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"path", "size", "sha256"})
        path = row["path"]
        require(valid_path(path), "存在不可分享的文件名或路径。")
        key = unicodedata.normalize("NFKC", path).casefold()
        require(key not in paths and key not in folders, "文件名重复或与目录冲突。")
        paths.add(key)
        parts = key.split("/")
        for i in range(1, len(parts)):
            parent = "/".join(parts[:i])
            require(parent not in paths, "文件与目录冲突。")
            folders.add(parent)
        if kind == "web":
            require(suffix(path) in WEB_TYPES, "网页含有未支持的文件类型。")
        size = number(row["size"], 0, MAX_FILE)
        sha = ident(row["sha256"], HEX)
        require(sizes.setdefault(sha, size) == size)
        total += size
        require(total <= MAX_TOTAL, "每次分享总计不能超过 4 GiB。")
    if kind == "web":
        require(suffix(entry) in ("html", "htm") and "/" not in entry and
                any(row["path"] == entry for row in rows), "分享清单缺少网页入口。")
    else:
        require(not entry and not manifest["spa"])
    return manifest


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def decode(value, limit):
    require(isinstance(value, str) and len(value) <= 2 * limit + 8)
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("无法识别签名数据。") from exc
    require(len(raw) <= limit)
    return raw


def publisher_key(directory):
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / "publisher.pem"
    if not file.exists():
        private = ec.generate_private_key(ec.SECP256R1())
        raw = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
        try:
            with os.fdopen(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(raw)
        except FileExistsError:
            pass
    require(ordinary(file.lstat()) and file.stat().st_size < 8192, "发布身份文件无效。")
    key = serialization.load_pem_private_key(file.read_bytes(), password=None)
    require(isinstance(key, ec.EllipticCurvePrivateKey) and isinstance(key.curve, ec.SECP256R1))
    return key


def public_key(key):
    return b64(key.public_key().public_bytes(serialization.Encoding.DER,
                                            serialization.PublicFormat.SubjectPublicKeyInfo))


def seal(manifest, key):
    raw = encoded(validate(manifest))
    require(len(raw) <= MAX_PAYLOAD, "清单过大，请减少文件数量或缩短路径。")
    return dict(payload=b64(raw), key=public_key(key), signature=b64(key.sign(raw, ec.ECDSA(hashes.SHA256()))))


def verify(package, work, pin=""):
    require(isinstance(package, dict) and set(package) == {"payload", "signature", "key"})
    try:
        require(not pin or pin == package["key"], "发布者身份已变化，已停止更新。")
        raw = decode(package["payload"], MAX_PAYLOAD)
        key = serialization.load_der_public_key(decode(package["key"], 256))
        require(isinstance(key, ec.EllipticCurvePublicKey) and isinstance(key.curve, ec.SECP256R1))
        key.verify(decode(package["signature"], 128), raw, ec.ECDSA(hashes.SHA256()))
    except (TypeError, InvalidSignature, OverflowError) as exc:
        raise ValueError("分享签名不匹配，无法保存。") from exc
    info = validate(read_json(raw))
    require(info["work"] == work and encoded(info) == raw, "项目编号或签名清单不一致。")
    return info, digest(raw)


def summary(info):
    return {**{k: info[k] for k in ("work", "title", "author", "description", "license", "revision",
                                     "kind", "note", "created", "entry")},
            "count": len(info["files"]), "size": sum(r["size"] for r in info["files"])}
