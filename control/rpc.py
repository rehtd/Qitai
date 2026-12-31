"""Single command for the pilot SSH key. Never evaluate SSH_ORIGINAL_COMMAND."""
import json
import os
from pathlib import Path
import signal
import sys


def dispatch(data, base):
    from official_quota import Quota, QuotaExceeded
    if (base / "disabled").exists():
        return "disabled"
    if data == {"action": "status"}:
        Quota(base / "leases.sqlite3")
        return "ok"
    if not isinstance(data, dict):
        return "invalid"
    op = data.get("action")
    keys = {"action", "lease"}
    if op == "acquire":
        keys.update(("ttl", "limit"))
    if set(data) != keys or op not in ("acquire", "renew", "release"):
        return "invalid"
    db = Quota(base / "leases.sqlite3")
    try:
        if op == "acquire":
            db.acquire("pilot", data["lease"], data["ttl"], data["limit"])
        elif op == "renew":
            db.renew("pilot", data["lease"])
        else:
            db.release("pilot", data["lease"])
    except QuotaExceeded:
        return "quota"
    except ValueError:
        return "rejected"
    return "ok"


if __name__ == "__main__":
    signal.alarm(10)
    os.umask(0o077)
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    try:
        raw = sys.stdin.buffer.read(513)
        reply = dispatch(json.loads(raw), here / "state") if len(raw) <= 512 else "invalid"
    except Exception:
        reply = "rejected"
    print("qitai-pilot-v1:" + reply)
