"""Optional loopback-only pilot quota service. Does not relay any project traffic."""
import argparse
from collections import deque
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import stat
import threading
import time

from official_quota import Quota, QuotaConflict, QuotaExceeded, QuotaUnavailable


ROUTES = {"/v1/acquire": {"lease", "ttl", "limit"}, "/v1/renew": {"lease"}, "/v1/release": {"lease"}}
MAX_BODY = 512


def load_key(path: Path) -> bytes:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or (os.name == "posix" and info.st_mode & 0o077)
            or info.st_size > 66):
        raise ValueError("Use a private regular key file")
    raw = path.read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{64}(?:\r?\n)?", raw):
        raise ValueError("Invalid owner key")
    return raw.rstrip(b"\r\n")


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return obj


class PilotServer(ThreadingHTTPServer):
    """Use a separate authenticated SSH session or TLS edge for remote access."""

    allow_reuse_address = False
    request_queue_size = 8

    def __init__(self, port, quota, key_file):
        self.key = load_key(key_file)
        self.disabled = key_file.with_name("disabled")
        self.quota = quota
        self.slots = threading.BoundedSemaphore(8)
        self.recent = deque()
        self.rate_lock = threading.Lock()
        super().__init__(("127.0.0.1", port), Handler)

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

    def permit(self):
        with self.rate_lock:
            now = time.monotonic()
            while self.recent and self.recent[0] <= now - 60:
                self.recent.popleft()
            if len(self.recent) >= 60:
                return False
            self.recent.append(now)
            return True

    def handle_error(self, request, client_address):
        # Avoid printing exception context that may contain caller-supplied data.
        pass


class Handler(BaseHTTPRequestHandler):
    timeout = 4

    def log_message(self, *args):
        pass

    def send_error(self, code, *args, **kwargs):
        self.respond(code)

    def respond(self, status):
        self.close_connection = True
        body = b'{"ok":true}' if status == 200 else b'{"ok":false}'
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)
        # A client may still be sending a small POST when headers are rejected.
        # Finish the response before closing to avoid Windows discarding it.
        if status >= 400 and not getattr(self, "body_read", False):
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.2)
                self.rfile.read1(2048)
            except OSError:
                pass

    def do_POST(self):
        if not self.server.permit():
            return self.respond(429)
        if self.path not in ROUTES or self.requestline.split()[1] != self.path:
            return self.respond(404)
        auth = self.headers.get_all("Authorization", [])
        if (len(auth) != 1 or not auth[0].isascii()
                or not hmac.compare_digest(auth[0].encode("ascii"), b"Bearer " + self.server.key)):
            return self.respond(401)
        if ("Origin" in self.headers or "Content-Encoding" in self.headers or
                "Transfer-Encoding" in self.headers or "Expect" in self.headers or
                len(self.headers.get_all("Host", [])) != 1):
            return self.respond(400)
        if (len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/json"):
            return self.respond(415)
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch("[0-9]{1,10}", lengths[0]):
            return self.respond(400)
        length = int(lengths[0])
        if length > MAX_BODY:
            return self.respond(413)
        try:
            data = self.rfile.read(length)
            self.body_read = True
            if len(data) != length:
                return self.respond(400)
            body = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
            if not isinstance(body, dict) or body.keys() != ROUTES[self.path]:
                return self.respond(400)
            if self.path != "/v1/release":
                try:
                    self.server.disabled.lstat()
                except FileNotFoundError:
                    pass
                else:
                    return self.respond(503)
            if self.path == "/v1/acquire":
                self.server.quota.acquire("pilot", **body)
            elif self.path == "/v1/renew":
                self.server.quota.renew("pilot", **body)
            else:
                self.server.quota.release("pilot", **body)
        except QuotaExceeded:
            return self.respond(429)
        except QuotaConflict:
            return self.respond(409)
        except (QuotaUnavailable, OSError):
            return self.respond(503)
        except (ValueError, RecursionError):
            return self.respond(400)
        self.respond(200)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18764)
    args = parser.parse_args()
    os.umask(0o077)
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a non-privileged loopback port")
    if os.name == "posix" and os.geteuid() == 0:
        parser.error("Use a dedicated unprivileged account")
    try:
        with PilotServer(args.port, Quota(args.database), args.key_file) as srv:
            srv.serve_forever()
    except (OSError, ValueError):
        parser.error("Check loopback port, private owner key and quota storage")


if __name__ == "__main__":
    main()
