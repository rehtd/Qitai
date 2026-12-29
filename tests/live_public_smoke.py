"""Opt-in only. Opens a short-lived public tunnel to the synthetic clock, never a user's library."""
import argparse
import asyncio
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from tunnels import quick_origin
from visitor_service import public_listener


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
                                    ttl=120, limit=1))
    key = row["id"]
    try:
        link = visitor.public(row)["url"]
        if not quick_origin(row["origin"]) or not link.startswith(row["origin"] + "/_qitai/#"):
            raise ValueError("Unexpected guest origin")
        print("Temporary provider connection registered. No link or password will be logged.", flush=True)
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            try:
                context = await browser.new_context(viewport={"width": 375, "height": 812}, is_mobile=True)
                page = await context.new_page()
                page.set_default_timeout(9000)
                origin = urlsplit(row["origin"])
                async def allow_demo_only(route):
                    destination = urlsplit(route.request.url)
                    if destination.scheme == "https" and destination.netloc == origin.netloc:
                        await route.continue_()
                    else:
                        await route.abort()
                await context.route("**/*", allow_demo_only)
                deadline = time.monotonic() + 40
                while True:
                    try:
                        response = await page.goto(link, timeout=10000)
                        if response and response.status == 200:
                            break
                        print("Provider HTTP status", response.status if response else "unavailable", flush=True)
                    except Exception as exc:
                        code = re.search(r"net::ERR_[A-Z0-9_]+", str(exc))
                        print("HTTPS navigation", code[0] if code else "not ready", flush=True)
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Provider did not become reachable")
                    await asyncio.sleep(2)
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
                assert key not in visitor.live
                try:
                    result = await page.reload(timeout=7000)
                except Exception:
                    result = None
                assert not result or result.status != 200
                print("PASS revocation and public connection cleanup", flush=True)
            finally:
                await browser.close()
    finally:
        if not row.get("revoked") and visitor.status(row) in ("active", "offline"):
            await visitor.api("revoke", {"id": key})


async def exercise(folder, port, pid):
    hub = server.Hub(data=folder / "data", port=unused_port())
    try:
        await hub.start()
        assert not hub.state["items"] and not hub.state["address"] and not hub.state["devices"]
        await asyncio.wait_for(verify(hub, str(port), pid), 110)
    finally:
        await hub.close()
        assert not hub.visitors.live
        print("Test instance closed.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-public-clock", action="store_true", required=True,
                        help="Use Cloudflare Quick Tunnel to expose only a disposable UTC clock for up to 120 s")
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
        message = str(exc) if isinstance(exc, ValueError) and "http" not in str(exc).lower() else ""
        print("Live check did not pass:", type(exc).__name__, message[:120])
        sys.exit(1)
