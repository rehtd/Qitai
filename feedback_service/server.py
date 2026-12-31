"""Standalone, loopback-only service for Qitai feedback. No third-party dependencies."""
import argparse
from collections import deque
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import stat
import threading
import time

from .store import BadRequest, Store, require


PUBLIC_PORT, ADMIN_PORT = 18761, 18762
PUBLIC = Path(__file__).resolve().with_name("public")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
MAX_BODY = 16384
PUBLIC_CALLS = {"/v1/feedback", "/v1/status", "/v1/delete", "/v1/event", "/v1/forget"}
CROSS_SITE = {"/v1/event", "/v1/forget"}
ADMIN_CALLS = {"/v1/admin/" + name for name in ("stats", "list", "update")}
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def load_key(path):
    path = Path(path)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o037)
            or info.st_size > 66):
        raise ValueError("Expected a private admin key file")
    raw = path.read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{64}(?:\r?\n)?", raw):
        raise ValueError("Expected 32 random bytes encoded as lowercase hexadecimal")
    return raw.rstrip(b"\r\n")


def unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


class Traffic:
    """Bounded in-memory rate limits. Neither IP addresses nor buckets go to disk."""

    def __init__(self, admin):
        self.lock = threading.Lock()
        self.seed = secrets.token_bytes(32)
        self.recent = deque()
        self.by_source = {}
        self.ceiling = 240 if admin else 1200

    def check(self, source, route):
        if route == "/v1/feedback":
            window, maximum, group = 600, 10, "submit"
        elif route in CROSS_SITE:
            window, maximum, group = 60, 120, "event"
        else:
            window, maximum, group = 60, 180, "read"
        source = ipaddress.ip_address(source)
        prefix = source.packed[:8]  # group IPv6 privacy addresses in the same /64
        key = (hmac.digest(self.seed, prefix, "sha256")[:16], group)
        with self.lock:
            now = time.monotonic()
            while self.recent and self.recent[0] <= now - 60:
                self.recent.popleft()
            if len(self.recent) >= self.ceiling:
                return False
            self.recent.append(now)
            if key not in self.by_source and len(self.by_source) >= 4096:
                self.by_source = {k: q for k, q in self.by_source.items() if q and q[-1] > now}
                if len(self.by_source) >= 4096:
                    return False
            q = self.by_source.setdefault(key, deque())
            while q and q[0] <= now:
                q.popleft()
            if len(q) >= maximum:
                return False
            q.append(now + window)
            return True


class FeedbackServer(ThreadingHTTPServer):
    """A given socket exposes exactly one API surface for its entire lifetime."""
    allow_reuse_address = os.name == "posix"  # allow a Linux service restart during TIME_WAIT
    request_queue_size = 16

    def __init__(self, store, port, *, domain=None, admin_key=None):
        if domain is not None and (admin_key is not None or len(domain) > 253 or not DOMAIN.fullmatch(domain)):
            raise ValueError("Expected a dedicated public hostname")
        if admin_key is not None and not re.fullmatch(rb"[0-9a-f]{64}", admin_key):
            raise ValueError("Invalid administrator key")
        self.admin = admin_key is not None
        self.secret = admin_key
        self.store = store
        self.domain = domain
        self.budget = Traffic(self.admin)
        self.slots = threading.BoundedSemaphore(4 if self.admin else 12)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = domain or f"127.0.0.1:{self.server_port}"
        self.origin = ("https://" if domain else "http://") + self.host

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Do not fall back to socketserver's client IP and traceback output.
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 5
    path = ""
    cors = False
    body_read = False

    def log_message(self, *args):
        # Deliberately omit access logs and any request-derived messages.
        pass

    def send_error(self, code, *args, **kwargs):
        self.respond(code, {"ok": False, "error": "请求不受支持。"})

    def respond(self, code, data, mime="application/json; charset=utf-8"):
        self.close_connection = True
        body = data if type(data) is bytes else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response_only(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("CDN-Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self' data:; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        if self.server.domain:
            self.send_header("Strict-Transport-Security", "max-age=86400")
        if self.cors:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)
        if code >= 400 and not self.body_read:
            # Drain a pending POST fragment after finishing an early error.
            # In particular, Windows may otherwise reset the connection.
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.2)
                self.rfile.read1(MAX_BODY + 1)
            except OSError:
                pass

    def verify_peer(self):
        s, h = self.server, self.headers
        require(self.requestline.split()[1] == self.path, "地址无效。", 404)
        require(h.get_all("Host", []) == [s.host], "地址无效。", 403)
        source = self.client_address[0]
        if s.domain:
            require(h.get_all("X-Forwarded-Proto", []) == ["https"], "请使用 HTTPS。", 403)
            if "CF-Connecting-IP" in h:
                require(len(h.get_all("CF-Connecting-IP")) == 1)
                source = h["CF-Connecting-IP"]
        self.cors = not s.admin and self.path in CROSS_SITE and self.command in ("OPTIONS", "POST")
        require(s.budget.check(source, self.path), "请求过于频繁，请稍后再试。", 429)
        if s.admin:
            require(self.path in ADMIN_CALLS, "地址无效。", 404)
            auth = h.get_all("Authorization", [])
            require(len(auth) == 1 and auth[0].isascii()
                    and hmac.compare_digest(auth[0].encode("ascii"), b"Bearer " + s.secret)
                    and "Origin" not in h and "Cookie" not in h, "管理身份验证失败。", 401)
        else:
            require("Authorization" not in h, "不需要登录凭据。", 403)
            if self.cors:
                require("Cookie" not in h, "请勿发送用户凭据。", 403)
            elif self.command == "POST":
                require(h.get_all("Origin", []) in ([], [s.origin]), "请使用本站页面。", 403)
                require(h.get_all("Sec-Fetch-Site", []) in ([], ["same-origin"], ["none"]),
                        "请使用本站页面。", 403)

    def parse_body(self):
        h = self.headers
        require(not any(n in h for n in ("Transfer-Encoding", "Content-Encoding", "Expect")))
        require(len(h.get_all("Content-Type", [])) == 1 and h.get_content_type() == "application/json",
                "请发送 JSON。", 415)
        lengths = h.get_all("Content-Length", [])
        require(len(lengths) == 1 and re.fullmatch("[0-9]{1,10}", lengths[0]))
        size = int(lengths[0])
        require(size <= MAX_BODY, "提交内容过长。", 413)
        body = self.rfile.read(size)
        self.body_read = True
        require(len(body) == size)
        data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields)
        require(type(data) is dict)
        return data

    def route(self):
        self.verify_peer()
        s = self.server
        if self.command == "OPTIONS":
            require(self.cors and self.headers.get("Access-Control-Request-Method") == "POST"
                    and self.headers.get("Access-Control-Request-Headers", "").lower() in ("content-type", ""),
                    "不允许跨域访问。", 403)
            return self.respond(204, b"")
        if self.command in ("GET", "HEAD"):
            require(not s.admin, "请求不受支持。", 405)
            if self.path == "/health":
                return self.respond(200, {"ok": True})
            require(self.path in ASSETS, "地址无效。", 404)
            name, mime = ASSETS[self.path]
            path = PUBLIC / name
            require(path.is_file() and path.resolve() == path and path.stat().st_size <= 1024 * 1024,
                    "地址无效。", 404)
            return self.respond(200, path.read_bytes(), mime)
        require(self.path in (ADMIN_CALLS if s.admin else PUBLIC_CALLS), "地址无效。", 404)
        data = self.parse_body()
        actions = {"/v1/feedback": s.store.submit, "/v1/event": s.store.record, "/v1/forget": s.store.forget,
                   "/v1/status": s.store.lookup, "/v1/delete": lambda d: s.store.lookup(d, delete=True),
                   "/v1/admin/list": s.store.listing, "/v1/admin/update": s.store.update,
                   "/v1/admin/stats": s.store.stats}
        self.respond(200, {"ok": True, **actions[self.path](data)})

    def handle_request(self):
        try:
            self.route()
        except BadRequest as exc:
            self.respond(exc.status, {"ok": False, "error": exc.message})
        except (ValueError, RecursionError):
            self.respond(400, {"ok": False, "error": "提交内容无效。"})
        except (OSError, sqlite3.Error):
            self.respond(503, {"ok": False, "error": "服务暂时不可用，请稍后再试。"})

    do_GET = do_HEAD = do_POST = do_OPTIONS = handle_request


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--domain", required=True, help="Public HTTPS hostname without scheme or path")
    args.add_argument("--data", type=Path, default=Path("/var/lib/qitai-feedback"))
    args.add_argument("--admin-key", type=Path, default=Path("/etc/qitai-feedback/admin.key"))
    args.add_argument("--port", type=int, default=PUBLIC_PORT)
    args.add_argument("--admin-port", type=int, default=ADMIN_PORT)
    cfg = args.parse_args()
    os.umask(0o077)
    if os.name == "posix" and os.geteuid() == 0:
        args.error("Use a dedicated unprivileged account")
    if not all(1024 <= port <= 65535 for port in (cfg.port, cfg.admin_port)) or cfg.port == cfg.admin_port:
        args.error("Use two distinct unprivileged ports")
    db = cfg.data.resolve()
    if db.is_relative_to(Path(__file__).resolve().parent) or cfg.admin_key.resolve().is_relative_to(db):
        args.error("Keep application, data directory and key separate")
    try:
        store = Store(cfg.data)
        with FeedbackServer(store, cfg.port, domain=cfg.domain) as public, \
                FeedbackServer(store, cfg.admin_port, admin_key=load_key(cfg.admin_key)) as admin:
            for server in (public, admin):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                while True:
                    time.sleep(3600)
                    store.prune()
            finally:
                public.shutdown()
                admin.shutdown()
    except (OSError, sqlite3.Error, ValueError):
        args.error("Check dedicated domain, data directory, key permissions and local ports")


if __name__ == "__main__":
    main()
