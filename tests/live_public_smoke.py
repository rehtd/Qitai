"""Opt-in only. Opens a short-lived public tunnel to the synthetic clock, never a user's library."""
import argparse
import asyncio
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from tunnels import quick_origin
from visitor_service import public_listener
from visitors import READY_TIMEOUT


# The server owns DNS and HTTPS retries. Give its final check a small scheduling margin.
WAIT_BUDGET = READY_TIMEOUT + 15
GUEST_TTL = 120


async def wait_for_ready(visitor, row):
    while True:
        item = visitor.public(row)
        if item["status"] == "active":
            return item
        if item["status"] != "pending":
            raise RuntimeError("The guest listener failed before becoming ready")
        if item.get("url") or item.get("origin") or item["expires"] or item["count"]:
            raise RuntimeError("The pending invitation was exposed, timed or consumed too early")
        await asyncio.sleep(1)


async def verify(hub, address, pid):
    project = hub.lib.build({"name": "Clock demo", "kind": "service", "url": address, "shared": False}, True)
    hub.lib.replace(project)
    visitor = hub.visitors
    meta = await visitor.preview({"id": project["id"]})
    if meta["quickReason"]:
        raise ValueError(meta["quickReason"])
    if getattr(public_listener(project), "pid", None) != pid:
        raise RuntimeError("Clock ownership changed")
    print("Isolated HTTP demo ready. Requesting a temporary HTTPS guest listener.", flush=True)
    row = await visitor.create(dict(id=project["id"], preview=meta["preview"], mode="quick",
                                    serviceConfirmed=True, publicConfirmed=True, singleUse=True,
                                    ttl=GUEST_TTL, limit=1))
    key = row["id"]
    try:
        print("Waiting up to 15 minutes for server-side DNS and HTTPS verification.", flush=True)
        item = await asyncio.wait_for(wait_for_ready(visitor, row), WAIT_BUDGET)
        link = item["url"]
        if (not quick_origin(item["origin"]) or not link.startswith(item["origin"] + "/_qitai/#")
                or not urlsplit(link).fragment or item["count"] or item["expires"] - item["created"] != GUEST_TTL):
            raise ValueError("Invalid ready invitation")
        print("Server reports ready. Testing the first mobile navigation.", flush=True)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                context = await browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
                page = await context.new_page()
                page.set_default_timeout(9000)
                origin = urlsplit(item["origin"])
                async def allow_demo_only(route):
                    destination = urlsplit(route.request.url)
                    if destination.scheme == "https" and destination.netloc == origin.netloc:
                        await route.continue_()
                    else:
                        await route.abort()
                await context.route("**/*", allow_demo_only)
                # One navigation only: browser retries would hide a premature ready state.
                response = await page.goto(link, timeout=15000)
                if not response or response.status != 200 or response.request.redirected_from:
                    raise RuntimeError("First guest navigation failed")
                await expect(page.locator("#name")).to_have_text("Clock demo", timeout=12000)
                assert row["count"] == 0
                await page.get_by_role("button", name="打开项目").click()
                await expect(page.locator("#time")).to_have_text(re.compile(r"\d\d:\d\d:\d\d"), timeout=12000)
                async with page.expect_response("**/api/time") as updated:
                    await page.get_by_role("button", name="重新获取时间").click()
                tick = await updated.value
                assert tick.status == 200 and "utc" in await tick.json()
                assert row["count"] == 1
                print("PASS public HTTPS gate, mobile browser, live backend and clock refresh", flush=True)
                await visitor.api("revoke", {"id": key})
                assert key not in visitor.live and not visitor.public(row).get("url")
                try:
                    result = await page.reload(timeout=7000)
                except Exception:
                    result = None
                assert not result or result.status != 200
                print("PASS revocation and public connection cleanup", flush=True)
            finally:
                await browser.close()
    finally:
        if not row.get("revoked") and visitor.status(row) in ("pending", "active", "offline"):
            await visitor.api("revoke", {"id": key})


async def exercise(folder, port, pid):
    hub = server.Hub(data=folder / "data", port=unused_port())
    try:
        await hub.start()
        assert not hub.state["items"] and not hub.state["address"] and not hub.state["devices"]
        await asyncio.wait_for(verify(hub, str(port), pid), WAIT_BUDGET + 30 + GUEST_TTL)
    finally:
        await hub.close()
        assert not hub.visitors.live
        print("Test instance closed.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--allow-public-clock", action="store_true", required=True,
                        help="Allow up to 15 min for tunnel checks, then share only a disposable UTC clock for 120 s")
    parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        port = unused_port()
        demo = ROOT / "examples/port-only/demo.py"
        with subprocess.Popen([sys.executable, "-B", "-I", str(demo), "--port", str(port)], cwd=folder,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
            try:
                assert child.stdout.readline().strip() == f"http://127.0.0.1:{port}/".encode()
                asyncio.run(exercise(folder, port, child.pid))
            finally:
                if child.poll() is None:
                    child.terminate()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Never log public URLs, link fragments, cookies or the browser's call log.
        print("Live check did not pass:", type(exc).__name__)
        sys.exit(1)
