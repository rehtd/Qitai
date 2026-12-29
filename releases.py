"""Publish signed UI-only snapshots for the Android client, one writer at a time."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import zipfile

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


WEB_FILES = ("index.html", "style.css", "app.js", "icon.svg", "harbor.svg",
             "music.svg", "apple.png", "vendor/qr.js", "manifest.webmanifest")
LIMIT = 4 * 1024 * 1024
KEEP = 3


def _base64(data):
    return base64.b64encode(data).decode("ascii")


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _check(path, directory=False):
    info = path.lstat()
    is_expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not is_expected(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("发布资源和发布目录必须是本机普通文件或目录，不能使用链接。")


def _read(path, limit):
    _check(path)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("手机界面资源或更新包超过大小限制。")
    return data


# Keep the signed file list compatible with devices that already trust this hub.
EXTRA_WEB = {"app.js": ("inbox-bridge.js", "inbox.js"), "style.css": ("inbox.css",)}


def web_asset(root, name, limit=LIMIT):
    data = _read(root / name, limit)
    for extra in EXTRA_WEB.get(name, ()):
        if (root / extra).exists():
            data += b"\n" + _read(root / extra, limit)
            if len(data) > limit:
                raise ValueError("手机界面资源超过大小限制。")
    return data


def _snapshot(root):
    _check(root, directory=True)
    out = io.BytesIO()
    remaining = LIMIT
    with zipfile.ZipFile(out, "w") as archive:
        for name in WEB_FILES:
            path = root / name
            for directory in path.parents:
                if directory == root:
                    break
                _check(directory, directory=True)
            content = web_asset(root, name, remaining)
            remaining -= len(content)
            if not content:
                raise ValueError(f"不能发布空文件 {name}。")
            # Stable metadata keeps ZIP bytes independent of source mtimes and paths.
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED)
    data = out.getvalue()
    if len(data) > LIMIT:
        raise ValueError("手机更新包不能超过 4 MiB。")
    return data


def _atomic(path, data):
    # The temporary file is private and on the same volume as the destination.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        except BaseException:
            temp.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Releases:
    def __init__(self, data_dir: Path, web_dir: Path):
        self.root = Path(data_dir) / "mobile"
        self.web = Path(web_dir)

    def _versions(self):
        """Only a committed manifest makes a version visible."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _check(self.root, directory=True)
        versions = [int(p.stem) for p in self.root.iterdir()
                    if re.fullmatch(r"[1-9][0-9]{0,9}\.json", p.name)]
        return sorted(versions, reverse=True)

    def _key(self):
        path = self.root / "signing-key.pem"
        if not path.exists():
            if self._versions() or path.is_symlink():
                raise ValueError("发布签名密钥缺失，请从备份恢复原密钥。")
            key = ec.generate_private_key(ec.SECP256R1())
            _atomic(path, key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
            return key
        key = serialization.load_pem_private_key(_read(path, 4096), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("发布签名密钥格式不正确。")
        return key

    def latest_version(self) -> int:
        """Cheap version probe for update waits. Only the first call may create v1."""
        versions = self._versions()
        if not versions:
            self.publish("栖台手机版首次发布")
            return 1
        return versions[0]

    def _read_release(self, version):
        key = self._key().public_key()
        try:
            envelope = json.loads(_read(self.root / f"{version}.json", 16384))
            payload = base64.b64decode(envelope["payload"], validate=True)
            signature = base64.b64decode(envelope["signature"], validate=True)
            key.verify(signature, payload, ec.ECDSA(hashes.SHA256()))
            meta = json.loads(payload)
            bundle = _read(self.root / f"{version}.zip", LIMIT)
            if (meta["app"] != "qitai" or meta["version"] != version or meta["minShell"] != 1
                    or meta["size"] != len(bundle) or meta["sha256"] != hashlib.sha256(bundle).hexdigest()):
                raise ValueError
        except (OSError, InvalidSignature, KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"手机版 v{version} 校验失败，请检查发布文件和原签名密钥。") from exc
        return meta, envelope, bundle

    def _status(self, meta):
        try:
            changed = hashlib.sha256(_snapshot(self.web)).hexdigest() != meta["sha256"]
        except (ValueError, OSError):
            # An incomplete working copy must not prevent serving or restoring a good build.
            changed = True
        return dict(meta, changed=changed, canRollback=len(self._versions()) > 1)

    def _commit(self, bundle, notes):
        versions = self._versions()
        version = versions[0] + 1 if versions else 1
        key = self._key()
        meta = dict(app="qitai", version=version, minShell=1, uiGeneration=1, sha256=hashlib.sha256(bundle).hexdigest(),
                    size=len(bundle), notes=notes, created=int(time.time()))
        payload = _json(meta)
        signature = key.sign(payload, ec.ECDSA(hashes.SHA256()))
        envelope = dict(payload=_base64(payload), signature=_base64(signature))
        # If interrupted before manifest replacement, a later publish replaces the orphan ZIP.
        _atomic(self.root / f"{version}.zip", bundle)
        _atomic(self.root / f"{version}.json", _json(envelope))
        for expired in versions[KEEP - 1:]:
            for ext in ("json", "zip"):
                (self.root / f"{expired}.{ext}").unlink(missing_ok=True)
        return self._status(meta)

    def refresh_installed(self, version):
        """One signed publication per distinct, validated, installed Windows UI."""
        status = self.status()
        if status["changed"] or status.get("uiGeneration") != 1:
            return self.publish(f"栖台电脑版 {version} · 同步手机界面")
        return status

    def identity_fingerprint(self):
        digest = hashlib.sha256(base64.b64decode(self.public_key(), validate=True)).hexdigest()[:16].upper()
        return " ".join(digest[i:i + 4] for i in range(0, 16, 4))

    def prove_identity(self, nonce, origin=None):
        """A fresh, typed pairing response. Do not sign caller-provided payloads."""
        if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
            raise ValueError("请在栖台 App 中重新开始配对。")
        public = self.public_key()
        response = dict(app="qitai-pair-v1", nonce=nonce, publicKey=public)
        if origin is not None:
            # Only the listener's own address may be supplied by Hub, never request data.
            if not isinstance(origin, str) or not re.fullmatch(r"http://(?:[0-9]{1,3}\.){3}[0-9]{1,3}:[0-9]{4,5}", origin):
                raise ValueError("无法核对电脑地址。")
            response.update(app="qitai-probe-v1", origin=origin)
        payload = _json(response)
        signature = self._key().sign(payload, ec.ECDSA(hashes.SHA256()))
        return dict(publicKey=public, payload=_base64(payload), signature=_base64(signature))

    def sign_offline(self, manifest: dict) -> dict:
        """Only sign server-assembled, challenge-bound offline snapshots."""
        if manifest.get("schema") != 1 or "app" in manifest or "version" in manifest:
            raise ValueError("离线项目清单无效。")
        payload = _json(manifest)
        if len(payload) > 2 * 1024 * 1024:
            raise ValueError("离线项目清单过大。")
        self.latest_version()
        signature = self._key().sign(payload, ec.ECDSA(hashes.SHA256()))
        return dict(payload=_base64(payload), signature=_base64(signature))

    def public_key(self) -> str:
        self.latest_version()
        public = self._key().public_key()
        return _base64(public.public_bytes(serialization.Encoding.DER,
                                           serialization.PublicFormat.SubjectPublicKeyInfo))

    def status(self) -> dict:
        return self._status(self._read_release(self.latest_version())[0])

    def publish(self, notes: str) -> dict:
        if not isinstance(notes, str) or len(notes) > 500:
            raise ValueError("更新说明最多 500 字。")
        bundle = _snapshot(self.web)
        versions = self._versions()
        if versions:
            self._read_release(versions[0])
        return self._commit(bundle, notes.strip())

    def rollback(self) -> dict:
        versions = self._versions()
        if len(versions) < 2:
            raise ValueError("还没有可回退的手机版本。")
        previous = versions[1]
        bundle = self._read_release(previous)[2]
        return self._commit(bundle, f"恢复到 v{previous} 的界面")

    def envelope(self) -> dict:
        return self._read_release(self.latest_version())[1]

    def bundle(self, version: int) -> bytes:
        if type(version) is not int or version < 1:
            raise ValueError("无效的手机版本号。")
        self.latest_version()
        if version not in self._versions()[:KEEP]:
            raise ValueError("该手机版本不存在或已过期。")
        return self._read_release(version)[2]
