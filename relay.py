"""Optional, single-owner push relay. Serve behind a private HTTPS reverse proxy."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import re
import secrets
from types import SimpleNamespace

from aiohttp import web

from inbox import Inbox


READ = ("sync", "get", "update", "file")


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def mailbox(folder):
    project = dict(id="0000000000000001", name="远程收件箱", shared=True, config={"relay": 1})
    hub = SimpleNamespace(state={"items": [project]}, lib=SimpleNamespace(path=folder / "relay.json"))
    return Inbox(hub)


async def init(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    box = mailbox(folder)
    reader = secrets.token_urlsafe(32)
    config = folder / "relay.json"
    # Exclusive creation prevents an accidental re-init from replacing live keys.
    with config.open("x", encoding="utf-8") as out:
        out.write(json.dumps({"reader": digest(reader)}))
    writer = await box.handle("inbox/token", {"project": "0000000000000001"}, True)
    return dict(device=reader, writer=writer["token"])


def application(folder):
    expected = json.loads((folder / "relay.json").read_text("utf-8"))["reader"]
    box = mailbox(folder)

    async def handler(req):
        if (req.headers.get("X-Qitai") != "1" or req.content_type != "application/json"
                or "Origin" in req.headers or "Content-Encoding" in req.headers):
            raise web.HTTPForbidden()
        op = req.match_info["op"]
        if op != "push":
            token = req.headers.get("X-Device", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or not secrets.compare_digest(digest(token), expected):
                raise web.HTTPUnauthorized()
        try:
            data = await req.json()
            if not isinstance(data, dict):
                raise ValueError()
            if op == "push":
                result = await box.push(req, data, True)
            else:
                result = await box.handle("inbox/" + op, data, False)
        except (TypeError, KeyError, ValueError, RecursionError) as exc:
            raise web.HTTPBadRequest(text="Invalid message") from exc
        if isinstance(result, web.StreamResponse):
            return result
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    app = web.Application(client_max_size=524288, handler_args={"auto_decompress": False})
    app.router.add_post("/api/inbox/{op:" + "|".join(("push", *READ)) + "}", handler)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "serve"))
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8799)
    args = parser.parse_args()
    if args.command == "init":
        print(json.dumps(asyncio.run(init(args.data.resolve())), indent=2))
    else:
        web.run_app(application(args.data.resolve()), host="127.0.0.1", port=args.port, access_log=None)


if __name__ == "__main__":
    main()
