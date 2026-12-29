"""Minimal synchronous Qitai producer. Copy this file into any Python 3.10+ project."""
import http.client
import json
import os
import secrets
import time
from urllib.parse import urlsplit


class PushError(Exception):
    """The caller can retain externalId and retry later after fixing connectivity."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class Client:
    def __init__(self, token=None, url=None, *, timeout=10):
        """Use a project-specific token. Only an explicitly configured relay may use HTTPS."""
        url = os.getenv("QITAI_URL", "http://127.0.0.1:8787") if url is None else url
        self._token = os.getenv("QITAI_TOKEN") if token is None else token
        if (not isinstance(self._token, str) or not self._token.isascii() or not self._token
                or any(c.isspace() or ord(c) < 32 for c in self._token)):
            raise ValueError("Please configure a project-specific QITAI_TOKEN.")
        target = urlsplit(url)
        self._tls = target.scheme == "https"
        if (not self._tls and (target.scheme != "http" or target.hostname not in ("127.0.0.1", "localhost"))
                or not target.hostname or target.username is not None or target.fragment or target.query
                or target.port == 0 or "\\" in url or any(c.isspace() or ord(c) < 32 for c in url)):
            raise ValueError("Use the local Qitai address or an explicitly trusted HTTPS relay.")
        self._host = target.hostname if self._tls else "127.0.0.1"
        self._port = target.port
        self._path = target.path.rstrip("/") + "/api/inbox/push"
        self._timeout = timeout

    def send(self, title, content="", *, format="text", externalId=None, **options):
        """Send a message. Keep externalId stable when retrying across program restarts."""
        payload = dict(options, title=title, content=content, format=format,
                       externalId=externalId or secrets.token_hex(16))
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if len(body) >= 524288:
            raise ValueError("Message body must be smaller than 512 KiB.")
        headers = {"X-Qitai": "1", "Content-Type": "application/json",
                   "Authorization": "Bearer " + self._token}
        transport = http.client.HTTPSConnection if self._tls else http.client.HTTPConnection
        # The same externalId makes a retry safe if the first reply was lost.
        for attempt in range(3):
            conn = transport(self._host, self._port, timeout=self._timeout)
            try:
                conn.request("POST", self._path, body=body, headers=headers)
                response = conn.getresponse()
                if response.status == 200:
                    try:
                        result = json.loads(response.read(2049))
                        if (isinstance(result, dict) and isinstance(result.get("id"), str)
                                and isinstance(result.get("duplicate"), bool)):
                            return {"id": result["id"], "duplicate": result["duplicate"]}
                    except (ValueError, RecursionError, UnicodeError):
                        pass
                    raise PushError("Unexpected response from Qitai.", 200)
                if response.status not in (408, 500, 502, 503, 504) or attempt == 2:
                    raise PushError(f"Qitai rejected this message (HTTP {response.status}).", response.status)
            except (OSError, http.client.HTTPException) as exc:
                if attempt == 2:
                    raise PushError("Could not reach Qitai. Check the address and connection.") from exc
            finally:
                conn.close()
            time.sleep(0.25 * (2 ** attempt))


def notify(title, content="", **options):
    """Shortcut using QITAI_TOKEN and an optional QITAI_URL from the environment."""
    return Client().send(title, content, **options)
