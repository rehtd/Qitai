"""WBO — unmodified Socket.IO whiteboard with disposable boards."""
from pathlib import Path
import shutil

from .compat_frontend import checkout, install_locked

PROJECT = "WBO"
URL = "https://github.com/lovasoa/whitebophir"
REVISION = "83443d8d2511d88d293a958d2a3d097167dee3c7"
LICENSE = "AGPL-3.0-or-later"


def prepare(cache: Path):
    with checkout(cache, URL, REVISION) as (repo, env):
        install_locked(repo, env, production=True)
        shutil.copytree(repo, cache / "wbo", symlinks=True, ignore=shutil.ignore_patterns(".git"))


async def ready(page):
    await page.wait_for_function("""() => {
      const app = window.WBOApp;
      return app?.connection?.state === 'connected' && app.connection.socket?.connected &&
        app.connection.socket.io.engine.transport.name === 'websocket' &&
        app.replay?.awaitingSnapshot === false && app.writes?.isWritePaused() === false;
    }""")


async def draw(page, points):
    await page.locator("#toolID-pencil").click()
    await page.mouse.move(*points[0])
    await page.mouse.down()
    for point in points[1:]:
        await page.mouse.move(*point, steps=6)
    await page.mouse.up()


async def run(case):
    from playwright.async_api import expect

    repo = case.cache / "wbo"
    boards = case.tmp / "boards"
    boards.mkdir()
    port = case.port()
    env = dict(PORT=str(port), HOST="127.0.0.1", WBO_HISTORY_DIR=str(boards),
               NODE_ENV="production", OTEL_SDK_DISABLED="true", LOG_LEVEL="error")
    async with case.process(["node", str(repo / "server/server.mjs")], cwd=repo, env=env):
        await case.wait_port(port)
        desktop, phone = await case.service(port)
        for page in (desktop, phone):
            await page.locator("#board").fill("qitai-studio")
            await page.locator("#named-board-form input[type=submit]").click()
            await ready(page)
        await draw(desktop, [(125, 244), (214, 145), (303, 244), (283, 226), (283, 318),
                             (153, 318), (153, 213)])
        paths = "#drawingArea path"
        await expect(phone.locator(paths)).to_have_count(1)
        case.ok("新建画板，电脑端手绘通过 WebSocket 同步至配对端")
        guest = await case.guest("/boards/qitai-studio")
        await ready(guest)
        await expect(guest.locator(paths)).to_have_count(1)
        await draw(guest, [(190, 315), (190, 260), (234, 260), (234, 315)])
        for page in (desktop, phone):
            await expect(page.locator(paths)).to_have_count(2)
        case.ok("访客看到已有笔迹并回传第二笔，电脑和手机同时收到")
        await case.shot(guest, "guest-board")
        await phone.evaluate("() => {window.WBOApp.connection.socket.disconnect()}")
        await phone.wait_for_load_state("networkidle")
        await phone.reload()
        await ready(phone)
        await expect(phone.locator(paths)).to_have_count(2)
        case.ok("配对端刷新重连，恢复两笔画板内容")
        await case.shot(phone, "phone-replay")
        for page in (desktop, phone, guest):
            await page.evaluate("() => {window.WBOApp.connection.socket.disconnect()}")
        await case.detach()
