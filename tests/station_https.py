"""Hosted HTTPS publishing on a disposable local proxy. No DNS changes or real user data."""
import asyncio
import base64
from pathlib import Path
import ssl
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from aiohttp.test_utils import unused_port
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from sharing.client import Transport
from sharing.station import Station
from share_https import fixture_context
from exchange_smoke import open_center, click, submit, fill, checked

DOMAIN = "share.qitai.test"
APPS = "projects.example.test"
BASE = "https://" + DOMAIN


async def check(browser, hub, station):
    owner = await browser.new_page()
    guest = await browser.new_page(viewport={"width": 368, "height": 774}, is_mobile=True)
    for page in (owner, guest):
        page.set_default_timeout(10000)
    await open_center(owner, hub)
    await owner.locator('[data-key=sites]').click()
    await click(owner, "bind")
    await fill(owner, "url", BASE)
    await fill(owner, "code", station.store.invite("HTTPS"))
    await checked(owner, "trust")
    await submit(owner)
    sid = await owner.locator('[data-x=station]').get_attribute('data-key')
    await click(owner, "create")
    await owner.locator('dialog [name=source]').select_option('project')
    await owner.locator('dialog [name=project]').select_option(index=1)
    await fill(owner, "author", "测试")
    await submit(owner)
    await expect(owner.locator('dialog')).to_contain_text("发现网络引用")
    await owner.locator('[name=target]').select_option(sid)
    # The project shortcut defaults to a usable copy. Switch to a read-only
    # invitation explicitly and verify the guest cannot download the project.
    download = owner.locator('dialog [name=download]')
    await expect(download).to_be_checked()
    await download.uncheck()
    await expect(download).not_to_be_checked()
    await fill(owner, "slots", "1")
    await checked(owner, 'confirm')
    await submit(owner)
    await expect(owner.locator("#x-qr")).to_be_visible()
    assert await owner.locator('#x-qr').evaluate("""c=>{
      const img=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
      let dark=0;
      for(let i=0;i<img.length;i+=4)if(img[i+3]&&img[i]<100)dark++;
      return c.width>=100&&dark>1000&&dark<c.width*c.height*.7;
    }""")
    url = await owner.locator("#x-url").input_value()
    assert url.startswith(BASE+"/s/") and "#" in url
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("Optional camera decoder unavailable. Canvas rendering checked.")
    else:
        def check_scan(encoded, expected):
            qr = cv2.imdecode(np.frombuffer(base64.b64decode(encoded), dtype=np.uint8), 0)
            detector = cv2.QRCodeDetector()
            # The original canvas has 12 pixels per module. A camera can see a
            # smaller code. Sample integral module sizes without changing data.
            for factor in (1, .5, 1/3, .25, .75, 2/3, 2, 3):
                pixels = cv2.resize(qr, None, fx=factor, fy=factor, interpolation=cv2.INTER_NEAREST)
                actual, _, _ = detector.detectAndDecode(pixels)
                if actual:
                    assert actual == expected, "QR text differs from the complete sharing address"
                    return
            raise AssertionError("Camera could not read the sharing QR at any sampling size")

        encoded = await owner.locator("#x-qr").evaluate("c=>c.toDataURL('image/png').split(',')[1]")
        check_scan(encoded, url)
        # Synthetic inputs where OpenCV failed to locate the code at its
        # original size and at both larger sizes. No real site or credential.
        for sample in (
            "35682d0c41693b1712589ecc#BoT5Dzn53IZu-_Dn-7_UDLa0FqF8jhH5dQMP1Hi6JhS",
            "a575be76edeb04f415641737#rtXsUxvdyMcTYmDlzOnNFD-bq1e8Sgqly9HPuHmDxi1",
        ):
            test_url = BASE + "/s/" + sample
            canvas = await owner.evaluate("""link=>{
                const c=document.createElement('canvas');
                window.drawQR(c,link);
                return c.toDataURL('image/png').split(',')[1];
            }""", test_url)
            check_scan(canvas, test_url)
        print("PASS scanned live QR and two fixed cases including the full access fragment")
    target = hub.sharing.author.targets[sid]
    # Stop the author program before the recipient's first visit.
    await owner.close()
    await hub.close()
    await guest.goto(url)
    await guest.locator('#login button').click()
    await expect(guest.locator('#kind')).to_contain_text('静态网页')
    await expect(guest.locator('#actions')).not_to_contain_text('ZIP')
    assert '#' not in guest.url and await guest.evaluate('document.cookie') == ""
    await guest.reload()
    await guest.get_by_text("在线体验").click()
    await guest.wait_for_url("https://*."+APPS+"/")
    await expect(guest.locator('h1')).to_have_text("外部请求受限")
    assert urlsplit(guest.url).hostname.endswith("."+APPS) and guest.url.startswith("https://")
    assert await guest.evaluate("document.cookie") == ""
    cookies = await guest.context.cookies()
    assert len(cookies) == 2 and all(c["secure"] and c["httpOnly"] and c["sameSite"] == "Strict" for c in cookies)
    assert len({c["domain"] for c in cookies}) == 2
    async with Transport(BASE, target["token"]) as source:
        listing = await source.publisher("list", {})
        assert listing["items"][0]["visitors"] == 1
        await source.publisher("manage", dict(work=listing["items"][0]["work"], action="revoke", confirm=True))
    result = await guest.reload()
    assert result.status == 410
    print("PASS HTTPS binding, published QR, author offline, wildcard content host, restricted fetch, one visitor and revoke")


async def main():
    with tempfile.TemporaryDirectory() as tmp, patch.object(server, "addresses", return_value=[]):
        folder = Path(tmp).resolve()
        context, pin = fixture_context(folder, [DOMAIN, "*."+APPS])
        tls = ssl.create_default_context(cafile=str(folder/"loopback.pem"))
        port = unused_port()
        station = await Station(folder/"station", port=0, public_url=BASE, apps_domain=APPS).start()
        hub = server.Hub(data=folder/"library", port=unused_port())
        site = folder/"demo"
        site.mkdir()
        (site/"index.html").write_text("""<!doctype html><meta charset=utf-8><h1>测试</h1><script>
         fetch('https://share.qitai.test/v1/status').then(()=>document.title='不应成功')
           .catch(()=>document.querySelector('h1').textContent='外部请求受限');
        </script>""", "utf8")
        item = hub.lib.build(dict(kind="static", path=str(site), name="独立项目", shared=False), True)
        hub.lib.replace(item)
        await hub.start()
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False) as client:
            async def relay(req):
                assert req.host == DOMAIN or req.host.endswith("."+APPS)
                headers = {k:v for k,v in req.headers.items() if k.lower() not in
                           ("transfer-encoding", "content-length", "connection", "accept-encoding")}
                headers["Accept-Encoding"] = "identity"
                url = f"http://127.0.0.1:{station.port}" + req.raw_path
                async with client.request(req.method, url, headers=headers, data=await req.read(),
                                          allow_redirects=False) as response:
                    result = {k:v for k,v in response.headers.items() if k.lower() not in
                              ("transfer-encoding", "content-length", "connection")}
                    return web.Response(status=response.status, headers=result, body=await response.read())

            app = web.Application(client_max_size=5*1024*1024)
            app.router.add_route("*", "/{path:.*}", relay)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port, ssl_context=context).start()

            # Chromium's mapped host resolver can ignore a changed port. This test-only
            # HTTPS transport always connects to the same disposable loopback TLS listener.
            async def connect(reader, writer):
                other = None
                try:
                    head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5)
                    method, target, _ = head.split(b"\r\n", 1)[0].decode("ascii").split()
                    if method != "CONNECT" or not (target == DOMAIN+":443" or target.endswith("."+APPS+":443")):
                        writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                        await writer.drain()
                        return
                    incoming, other = await asyncio.open_connection("127.0.0.1", port)
                    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await writer.drain()
                    async def pipe(src, dest):
                        try:
                            while payload := await src.read(65536):
                                dest.write(payload)
                                await dest.drain()
                        finally:
                            dest.close()
                    await asyncio.gather(pipe(reader, other), pipe(incoming, writer), return_exceptions=True)
                except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError, ValueError):
                    pass
                finally:
                    if other:
                        other.close()
                    writer.close()

            transport = await asyncio.start_server(connect, "127.0.0.1", 0)
            relay_port = transport.sockets[0].getsockname()[1]

            class LocalResolver(aiohttp.ThreadedResolver):
                async def resolve(self, host, requested_port=0, family=0, **kwargs):
                    assert host == DOMAIN
                    return await super().resolve("127.0.0.1", port, family=family)

            # Only test clients trust our disposable certificate and resolve the .test host.
            connector = aiohttp.TCPConnector
            def trusted(**kw):
                return connector(ssl=tls, **kw)
            try:
                async with async_playwright() as pw:
                    browser = await pw.chromium.launch(args=[
                        f"--proxy-server=http://127.0.0.1:{relay_port}",
                        "--proxy-bypass-list=127.0.0.1;localhost",
                        "--ignore-certificate-errors-spki-list="+pin])
                    try:
                        with patch("sharing.client.PublicResolver", LocalResolver), \
                                patch("sharing.client.aiohttp.TCPConnector", trusted):
                            await check(browser, hub, station)
                    finally:
                        await browser.close()
            finally:
                if hub.client and not hub.client.closed:
                    await hub.close()
                transport.close()
                await transport.wait_closed()
                await runner.cleanup()
                await station.close()


if __name__ == "__main__":
    asyncio.run(main())
