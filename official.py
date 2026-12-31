"""Opt-in, single-owner control channel and locally managed Cloudflare connectors.

Credentials, SSH trust and project-to-host bindings live only in the private data
directory. No management action, domain, target or credential comes from a phone.
"""
import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

import aiohttp
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from official_quota import Quota
from releases import _atomic
from tunnels import QuickTunnel, _executable, _stop, validate_origin


_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_LABEL = re.compile(r"qt-[0-9a-f]{16}")
_UNAVAILABLE = "官方服务配置不可用，请在电脑核对内测接入。"
_LIMIT = "内测配额已满。最多同时开放 2 条分享，每 24 小时 10 条。"


def binding(project, source):
    # An unrelated replacement project must never inherit the previous browser origin.
    return hashlib.sha256((project + ":" + source).encode("utf8")).hexdigest()


def _read(path, limit=16384):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size > limit
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(_UNAVAILABLE)
    return path.read_text(encoding="utf-8").strip()


def valid_origin(origin, domain=None):
    try:
        if validate_origin(origin) != origin:
            return False
        parsed = urlsplit(origin)
        prefix, suffix = parsed.hostname.split(".", 1)
        return (not parsed.port and bool(_LABEL.fullmatch(prefix)) and "." in suffix
                and (domain is None or domain == suffix))
    except (ValueError, TypeError, AttributeError):
        return False


def config(folder):
    """Only the local operator can opt in. No fallback to local if a remote fails."""
    try:
        if folder.resolve() != folder.absolute() or (folder / "disabled").exists():
            return None
        cfg = json.loads(_read(folder / "config.json"))
        if not isinstance(cfg, dict) or cfg.get("enabled") is not True or cfg.get("schema") != 1:
            return None
        domain = cfg["domain"]
        if not isinstance(domain, str) or not valid_origin("https://qt-" + "0"*16 + "." + domain, domain):
            return None
        mode = cfg["control"]
        if mode == "ssh":
            ipaddress.IPv4Address(cfg["host"])
            if not isinstance(cfg["host"], str) or not shutil.which("ssh"):
                return None
            for name in ("pilot.key", "hosts"):
                if not (folder / name).is_file() or (folder / name).is_symlink():
                    return None
        elif mode == "https":
            if (validate_origin(cfg["endpoint"]) != cfg["endpoint"]
                    or not re.fullmatch("[0-9a-f]{64}", _read(folder / "control.key"))):
                return None
        elif mode != "local":
            return None
        return cfg
    except (OSError, KeyError, TypeError, ValueError):
        return None


async def _communicate(args, payload=b"", timeout=10, **options):
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(payload), timeout)
        if proc.returncode or len(out) > 8192:
            raise OSError("control request failed")
        return out.strip()
    finally:
        await _stop(proc)


async def control(folder, cfg, action, **data):
    try:
        if cfg["control"] == "local":
            def call():
                db = Quota(folder / "leases.sqlite3")
                if action != "status":
                    getattr(db, action)("pilot", **data)
            await asyncio.to_thread(call)
            return
        if cfg["control"] == "ssh":
            # No shell, remote commands, forwarding, agent, password or SSH config.
            args = [shutil.which("ssh"), "-T", "-F", "none", "-i", str(folder / "pilot.key"),
                    "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none",
                    "-o", "StrictHostKeyChecking=yes", "-o", "GlobalKnownHostsFile=none",
                    "-o", 'UserKnownHostsFile="' + (folder / "hosts").as_posix() + '"',
                    "-o", "ConnectTimeout=5", "-o", "ClearAllForwardings=yes",
                    "qitai-pilot@" + cfg["host"]]
            reply = await _communicate(args, json.dumps(dict(data, action=action)).encode())
            if reply == b"qitai-pilot-v1:ok":
                return
            if reply == b"qitai-pilot-v1:quota":
                raise ValueError(_LIMIT)
        elif cfg["control"] == "https" and action in ("acquire", "renew", "release"):
            headers = {"Authorization": "Bearer " + _read(folder / "control.key")}
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6),
                                             cookie_jar=aiohttp.DummyCookieJar(), trust_env=False) as session:
                async with session.post(cfg["endpoint"] + "/v1/" + action, json=data, headers=headers,
                                        allow_redirects=False) as response:
                    if response.status == 429:
                        raise ValueError(_LIMIT)
                    if (response.status == 200 and response.content_type == "application/json"
                            and response.content_length is not None and response.content_length <= 128
                            and json.loads(await response.read()) == {"ok": True}):
                        return
    except (OSError, asyncio.TimeoutError, aiohttp.ClientError, json.JSONDecodeError):
        pass
    raise ValueError("官方授权服务未连接或已拒绝请求。请稍后重试。")


def _env(work):
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "LANG", "LC_ALL") if key in os.environ}
    env.update(HOME=work, USERPROFILE=work, TEMP=work, TMP=work, TMPDIR=work)
    return env


def preflight(folder, cfg, source):
    """Check the private binding and operator prerequisites before spending a lease."""
    if not isinstance(source, str) or not re.fullmatch("[0-9a-f]{64}", source):
        raise ValueError(_UNAVAILABLE)
    route = folder / (source + ".route")
    key = folder / (source + ".json")
    ready = folder / (source + ".ready")
    try:
        hostname = _read(route) if route.exists() else None
        if hostname is not None and not valid_origin("https://" + hostname, cfg["domain"]):
            raise ValueError(_UNAVAILABLE)
        if key.exists() or ready.exists():
            uid = json.loads(_read(key))["TunnelID"]
            if not hostname or not _ID.fullmatch(uid):
                raise ValueError(_UNAVAILABLE)
            if ready.exists():
                if _read(ready) != uid + " " + hostname:
                    raise ValueError(_UNAVAILABLE)
                return
        if cfg.get("provision") is not True or (not hostname and len(list(folder.glob("*.route"))) >= 12):
            raise ValueError("尚无可用的项目专属域名，请在电脑检查内测配额。")
        if not (Path.home() / ".cloudflared" / "cert.pem").is_file():
            raise ValueError("请先在电脑完成 Cloudflare 管理授权。")
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        raise ValueError(_UNAVAILABLE) from None


def supports(folder, source):
    cfg = config(folder)
    if cfg is None:
        return False
    try:
        preflight(folder, cfg, source)
        return True
    except (OSError, ValueError):
        return False


async def provision(folder, cfg, source):
    """One stable name per project binding. No overwrite or removal of DNS records."""
    preflight(folder, cfg, source)
    route = folder / (source + ".route")
    try:
        if not route.exists():
            if cfg.get("provision") is not True or len(list(folder.glob("*.route"))) >= 12:
                raise ValueError("尚无可用的项目专属域名，请在电脑检查内测配额。")
            _atomic(route, ("qt-" + secrets.token_hex(8) + "." + cfg["domain"]).encode("ascii"))
        hostname = _read(route)
        if not valid_origin("https://" + hostname, cfg["domain"]):
            raise ValueError(_UNAVAILABLE)
        key = folder / (source + ".json")
        ready = folder / (source + ".ready")
        if not ready.exists():
            if cfg.get("provision") is not True:
                raise ValueError(_UNAVAILABLE)
            cert = Path.home() / ".cloudflared" / "cert.pem"
            if not cert.is_file():
                raise ValueError("请先在电脑完成 Cloudflare 管理授权。")
            with tempfile.TemporaryDirectory(prefix="qt-register-") as work:
                cli = [_executable(), "tunnel", "--origincert", str(cert)]
                if not key.exists():
                    await _communicate(cli + ["create", "--credentials-file", str(key),
                                               "qitai-" + hostname.split(".")[0][3:]],
                                       cwd=work, env=_env(work), timeout=15)
                uid = json.loads(_read(key))["TunnelID"]
                if not _ID.fullmatch(uid):
                    raise ValueError(_UNAVAILABLE)
                await _communicate(cli + ["route", "dns", uid, hostname],
                                   cwd=work, env=_env(work), timeout=15)
                _atomic(ready, (uid + " " + hostname).encode("ascii"))
        uid = json.loads(_read(key))["TunnelID"]
        if not _ID.fullmatch(uid) or _read(ready) != uid + " " + hostname:
            raise ValueError(_UNAVAILABLE)
        return hostname, uid, key
    except (OSError, TypeError, KeyError, json.JSONDecodeError, asyncio.TimeoutError):
        raise ValueError("项目域名注册失败，请检查 Cloudflare 登录、网络和专属 DNS 记录。") from None


def _local_tls(work):
    """A dead connector cannot direct new requests to an unrelated reused port."""
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Qitai local guest")])
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=4))
                   .add_extension(x509.SubjectAlternativeName(
                       [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                   .sign(key, hashes.SHA256()))
    _atomic(work / "guest.pem", certificate.public_bytes(serialization.Encoding.PEM))
    _atomic(work / "guest.key", key.private_bytes(serialization.Encoding.PEM,
                                                 serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(work / "guest.pem", work / "guest.key")
    return ctx


class OfficialTunnel(QuickTunnel):
    def __init__(self, port, folder, source, ttl, limit):
        super().__init__(port)
        self.folder = folder.absolute()
        self.cfg = config(self.folder)
        if not self.cfg:
            raise ValueError(_UNAVAILABLE)
        self.source = source
        self.grant = dict(ttl=ttl, limit=limit)
        self.lease = secrets.token_hex(16)
        self._work = tempfile.TemporaryDirectory(prefix="qt-pilot-")
        self.tls = _local_tls(Path(self._work.name))
        self._valid_until = 0
        self._watcher = None
        self._acquired = False

    @property
    def running(self):
        return super().running and self._valid_until > time.monotonic()

    async def start(self):
        preflight(self.folder, self.cfg, self.source)
        issued = time.monotonic()
        await control(self.folder, self.cfg, "acquire", lease=self.lease, **self.grant)
        self._acquired = True
        self._valid_until = issued + 85
        self._watcher = asyncio.create_task(self._heartbeat())
        self.hostname, self.uid, self.key = await provision(self.folder, self.cfg, self.source)
        return await super().start()

    async def _heartbeat(self):
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), 30)
                return
            except asyncio.TimeoutError:
                pass
            before = time.monotonic()
            if self._valid_until <= before or config(self.folder) != self.cfg:
                self._stop.set()
                return
            try:
                await control(self.folder, self.cfg, "renew", lease=self.lease)
            except Exception:
                self._stop.set()
                return
            self._valid_until = before + 85

    async def _spawn(self, executable, work):
        local = Path(self._work.name)
        # JSON strings are YAML scalars. A final catch-all rejects all other hosts.
        conf = ("tunnel: " + self.uid + "\ncredentials-file: " + json.dumps(str(self.key)) +
                "\ningress:\n  - hostname: " + self.hostname +
                "\n    service: https://127.0.0.1:" + str(self._port) +
                "\n    originRequest:\n      caPool: " + json.dumps(str(local / "guest.pem")) +
                "\n  - service: http_status:404\n")
        path = Path(work) / "config.yml"
        _atomic(path, conf.encode("utf-8"))
        return await asyncio.create_subprocess_exec(
            executable, "tunnel", "--config", str(path), "--no-autoupdate",
            "--metrics", "127.0.0.1:0", "run", self.uid,
            cwd=work, env=_env(work), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    async def _consume(self, stream):
        while True:
            raw = await stream.readline()
            if not raw:
                return
            if not self._stop.is_set() and b"Registered tunnel connection" in raw:
                self._origin = "https://" + self.hostname
                self._ready.set()

    async def close(self):
        try:
            await super().close()
            if self._watcher:
                self._watcher.cancel()
                await asyncio.gather(self._watcher, return_exceptions=True)
            if self._acquired:
                self._acquired = False
                try:
                    await control(self.folder, self.cfg, "release", lease=self.lease)
                except (ValueError, OSError):
                    pass  # Lease expires server side even when the control service is offline.
        finally:
            self._work.cleanup()


class GuestBudget:
    """Link-wide limits include anonymous requests, ranges and failed invitations."""
    def __init__(self):
        self.hits = deque()
        self.starts = deque()
        self.inflight = 0

    def allow(self, path):
        t = time.monotonic()
        for times in (self.hits, self.starts):
            while times and times[0] <= t - 60:
                times.popleft()
        if len(self.hits) >= 900 or self.inflight >= 24:
            return False
        if path == "/_qitai/enter":
            if len(self.starts) >= 30:
                return False
            self.starts.append(t)
        self.hits.append(t)
        return True
