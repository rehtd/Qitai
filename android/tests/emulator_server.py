"""Local-only test harness for a stock Android emulator. No real library or LAN access."""
import asyncio
import json
import secrets
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import patch

HUB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HUB))
import server
from releases import WEB_FILES

WORK = HUB / "android" / "test-output"
TEST_HOST = "10.0.2.2"  # The emulator's alias for the host loopback adapter.
PORT = 29183


def make_demo(work):
    """Exercise both file and directory hosting without scanning the developer's projects."""
    examples = work / "examples"
    site = examples / "site"
    site.mkdir(parents=True, exist_ok=True)
    page = examples / "sample.html"
    head = '<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
    page.write_text(head + "<h1>栖台 · 单页项目已打开</h1>", encoding="utf-8")
    (site / "index.html").write_text(
        head + '<link href="style.css" rel="stylesheet"><h1>栖台 · 目录项目已打开</h1>', encoding="utf-8")
    (site / "style.css").write_text("h1 { color: teal; }", encoding="utf-8")

    hub = server.Hub(data=work / "demo", base=examples, port=PORT)
    hub.mobile.apk = work / "Demo.apk"
    if not hub.state["items"]:
        for source, title in ((page, "单页示例"), (site, "目录示例")):
            item = hub.lib.build(dict(kind="static", name=title, pin=True, path=str(source)), True)
            hub.lib.replace(item)
    # Change the site's origin on restart to exercise an uncached first load.
    for item in hub.state["items"]:
        if item["config"].get("root") == str(site):
            item["port"] = 30000 + secrets.randbelow(8000)
    hub.state["address"] = TEST_HOST
    hub.invite = dict(code=f"{secrets.randbelow(10**8):08}", token=secrets.token_urlsafe(20),
                      expires=int(time.time()) + 900, attempts=8)
    return hub


async def publish_fixture(hub, op, work):
    source = hub.mobile.releases.web
    web = work / "fixture-web"
    for name in WEB_FILES:
        (web / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, web / name)
    if op == "preview":
        with (web / "style.css").open("a", encoding="utf-8") as css:
            css.write('\nbody::after { content:"PREVIEW"; position:fixed; top:0; right:0; '
                      'z-index:9999; background:teal; color:white; pointer-events:none }\n')
    else:
        (web / "app.js").write_text("// Blank test page", encoding="utf-8")
    hub.mobile.releases.web = web
    try:
        return await hub.mobile.admin("mobile/publish", {"notes": "仅用于模拟器回归测试"})
    finally:
        hub.mobile.releases.web = source


async def main():
    original = server.bind

    async def loopback(app, ip, port):
        if ip != TEST_HOST:
            raise ValueError("Unexpected emulator host")

        async def timing(req, res):
            if port != PORT:
                with (WORK / "timing.log").open("a", encoding="utf-8") as log:
                    print(round(time.time(), 2), port, req.path, res.status, res.content_length, file=log)

        app.on_response_prepare.append(timing)
        return await original(app, "127.0.0.1", port)

    hub = make_demo(WORK)
    trigger = WORK / "command.txt"
    trigger.write_text("", "utf-8")
    with patch.object(server, "bind", loopback):
        hub.managers[TEST_HOST] = await hub.manager(TEST_HOST)
        try:
            print(f"Emulator only: http://{TEST_HOST}:{PORT}  Code: {hub.invite['code']}", flush=True)
            start = time.monotonic()
            while time.monotonic() - start < 1800:
                op = trigger.read_text("utf-8-sig").strip()
                if op:
                    trigger.write_text("", "utf-8")
                    if op == "stop":
                        break
                    if op in ("preview", "missing-ui"):
                        result = await publish_fixture(hub, op, WORK)
                        print("version", result["version"], flush=True)
                    elif op in ("publish", "rollback"):
                        result = await hub.mobile.admin("mobile/" + op, {"notes": "模拟器测试版"})
                        print("version", result["version"], flush=True)
                    elif op == "status":
                        print(hub.mobile.versions, flush=True)
                (WORK / "observed.json").write_text(json.dumps({
                    "paired": len(hub.state["devices"]),
                    "reported": [row[0] for row in hub.mobile.versions.values()],
                    "latest": hub.mobile.releases.latest_version(),
                    "opens": sum(bool(it["last"]) for it in hub.state["items"])
                }), "utf-8")
                await asyncio.sleep(.5)
        finally:
            await hub.close()


if __name__ == "__main__":
    asyncio.run(main())
