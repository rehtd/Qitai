"""Single-use SSH forced command. No shell interpretation or remote target selection."""
import http.client
import json
from pathlib import Path
import re
import signal
import sys


KEY = Path("/etc/qitai-feedback/admin.key")
LIMIT = 16384
RESPONSE_LIMIT = 2 * 1024 * 1024
FAIL = {"ok": False, "error": "无法完成反馈管理请求。"}


def _fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def dispatch(raw, key_file=KEY, port=18762):
    if len(raw) > LIMIT:
        return FAIL
    try:
        msg = json.loads(raw.decode("utf-8"), object_pairs_hook=_fields)
        if (type(msg) is not dict or set(msg) != {"action", "data"}
                or msg["action"] not in ("list", "stats", "update") or type(msg["data"]) is not dict):
            return FAIL
        key = key_file.read_bytes().rstrip(b"\r\n")
        if not re.fullmatch(rb"[0-9a-f]{64}", key):
            return FAIL
        body = json.dumps(msg["data"], ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(body) > LIMIT:
            return FAIL
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            conn.request("POST", "/v1/admin/" + msg["action"], body=body,
                         headers={"Content-Type": "application/json", "Authorization": b"Bearer " + key})
            res = conn.getresponse()
            if res.status not in (200, 400, 404, 429, 503) or res.headers.get_content_type() != "application/json":
                return FAIL
            raw_reply = res.read(RESPONSE_LIMIT + 1)
            if len(raw_reply) > RESPONSE_LIMIT:
                return FAIL
            answer = json.loads(raw_reply)
            if type(answer) is dict and answer.get("ok") is (res.status == 200):
                return answer
        finally:
            conn.close()
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    return FAIL


if __name__ == "__main__":
    if hasattr(signal, "alarm"):
        signal.alarm(12)
    result = dispatch(sys.stdin.buffer.read(LIMIT + 1))
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8") + b"\n")
