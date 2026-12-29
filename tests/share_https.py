"""A real TLS connection to a disposable loopback reverse proxy, without public DNS."""
import asyncio
import base64
import hashlib
from concurrent.futures import Future
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import ipaddress
from pathlib import Path
import ssl
import sys
import tempfile

import aiohttp
from aiohttp import web
from aiohttp.test_utils import unused_port
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server

HOST = "guest.example.com"


def fixture_context(folder, domains=()):
    now = datetime.now(timezone.utc)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                           *(x509.DNSName(host) for host in domains)]), critical=False)
            .sign(key, hashes.SHA256()))
    pem = folder / "loopback.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    spki = key.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    return context, base64.b64encode(hashlib.sha256(spki).digest()).decode()


@asynccontextmanager
async def tls_proxy(context, relay):
    # Keep the disposable TLS terminator independent of the hub. On Windows
    # Chromium can reset pooled TLS connections during context teardown. The
    # proactor's socket shutdown then raises WSAECONNRESET before detaching.
    # Playwright and the real guest server retain their regular event loop.
    ready, stop = Future(), Future()

    async def serve():
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
            async def forward(request):
                return await relay(request, client)

            proxy = web.Application()
            proxy.router.add_route("*", "/{path:.*}", forward)
            runner = web.AppRunner(proxy, access_log=None)
            await runner.setup()
            try:
                listener = await asyncio.get_running_loop().create_server(
                    runner.server, "127.0.0.1", 0, ssl=context)
                try:
                    ready.set_result(listener.sockets[0].getsockname()[1])
                    await asyncio.wrap_future(stop)
                finally:
                    listener.close()
            finally:
                await runner.cleanup()
            await asyncio.wait_for(listener.wait_closed(), timeout=8)

    def launch():
        try:
            with closing(asyncio.SelectorEventLoop()) as loop:
                loop.run_until_complete(serve())
        except BaseException as error:
            if not ready.done():
                ready.set_exception(error)
            raise

    task = asyncio.create_task(asyncio.to_thread(launch))
    try:
        yield await asyncio.wrap_future(ready)
    finally:
        stop.set_result(None)
        await task


async def exercise(hub, site, folder):
    item = hub.lib.build(dict(kind="static", path=str(site), name="TLS 示例", shared=False), True)
    hub.lib.replace(item)
    preview = await hub.visitors.preview({"id":item["id"]})
    async with async_playwright() as pw:
        context, pin = fixture_context(folder)
        browser = await pw.chromium.launch(args=["--ignore-certificate-errors-spki-list=" + pin])
        try:
            for mode in ("fixed", "quick"):
                await check(browser, hub, context, item, preview, mode)
                if mode == "fixed":
                    preview = await hub.visitors.preview({"id":item["id"]})
        finally:
            await browser.close()


async def check(browser, hub, context, item, preview, mode):
    from unittest.mock import patch
    public = {}
    observations = []

    async def relay(request, client):
        assert request.host == public["local"]
        headers = {k:v for k,v in request.headers.items()
                   if k.lower() in {"origin","range","cookie","x-qitai-guest","content-type"}}
        # No browser DNS or proxy overrides. Emulate the outward hostname at this
        # loopback-only TLS boundary, preserving the viewer's same-origin check.
        if "Origin" in headers:
            assert headers["Origin"] == "https://" + public["local"]
            headers["Origin"] = "https://" + public["authority"]
        headers["Host"] = public["upstream"] if mode == "quick" else public["authority"]
        url = "http://" + public["upstream"] + request.raw_path
        try:
            async with client.request(request.method, url, headers=headers,
                                      data=await request.read(), allow_redirects=False) as response:
                returned = {k:v for k,v in response.headers.items()
                            if k.lower() in {"content-type","set-cookie","cache-control","content-security-policy"}}
                observations.append((request.path, response.status))
                return web.Response(status=response.status, headers=returned, body=await response.read())
        except aiohttp.ClientError:
            return web.Response(status=502)

    async with tls_proxy(context, relay) as port:
        public["local"] = f"127.0.0.1:{port}"
        public["authority"] = f"{HOST}:8443" if mode=="fixed" else HOST
        origin = "https://" + public["authority"]

        class LocalTunnel:
            def __init__(self, guest_port):
                self.running = False

            async def start(self):
                self.running = True
                return origin

            async def close(self):
                self.running = False

        with patch("visitors.QuickTunnel",LocalTunnel):
            options = dict(id=item["id"],preview=preview["preview"],mode=mode,origin=origin,
                           ttl=900,publicConfirmed=True,password="sample",limit=1)
            row = (await hub.visitors.api("create",options))["item"]
            public["upstream"] = "127.0.0.1:" + str(row["port"])
            assert row["origin"] == origin and row["port"] != hub.port
            page = await browser.new_page(viewport={"width":375,"height":760})
            page.set_default_timeout(6500)
            response = await page.goto(row["url"].replace(origin, "https://" + public["local"]))
            assert response.status==200, (response.status, observations)
            await page.locator("#gate input").fill("sample")
            await page.get_by_role("button",name="打开项目").click()
            await expect(page.locator("h1")).to_have_text("Guest session")
            cookies = await page.context.cookies()
            assert len(cookies) == 1 and cookies[0]["secure"] and cookies[0]["httpOnly"]
            assert cookies[0]["name"].startswith("__Host-")
            assert page.url == "https://" + public["local"] + "/"
            assert await page.evaluate("document.cookie") == ""
            assert ("/_qitai/enter",200) in observations
            assert ("/",200) in observations
            assert not hub.state["devices"] and not hub.state["address"]
            await hub.visitors.api("revoke",{"id":row["id"]})
            result = await page.reload()
            assert result.status == 502
            await page.close()
    print("PASS", mode, "loopback TLS, Host forwarding, Secure HttpOnly cookie, revocation")


async def check_service(hub, folder):
    """Real browser, HTTPS/WSS and backend. Only the provider edge is emulated locally."""
    from unittest.mock import patch
    from services import relay as copy_messages, service_config

    domain = "demo-backend.trycloudflare.com"
    origin = "https://" + domain
    address = "http://127.0.0.1:" + str(unused_port())
    external = dict(id="independent", config=service_config(
        address, str(Path(__file__).with_name("guest_backend.py").resolve()), "python"))
    await hub.processes.start(external)
    state = {}

    class LocalTunnel:
        def __init__(self, guest_port):
            state["guest"] = "http://127.0.0.1:" + str(guest_port)
            self.running = False

        async def start(self):
            self.running = True
            return origin

        async def close(self):
            self.running = False

    async def forward(request, client):
        assert request.host == state["loopback"]
        if "Origin" in request.headers:
            assert request.headers["Origin"] == "https://" + state["loopback"]
        headers = {k: v for k, v in request.headers.items()
                   if k.lower() in {"origin", "cookie", "content-type", "x-qitai-guest", "sec-fetch-site"}}
        if "Origin" in headers:
            headers["Origin"] = origin
        headers["X-Forwarded-Proto"] = "https"
        target = state["guest"] + request.raw_path
        try:
            if request.headers.get("Upgrade", "").lower() == "websocket":
                async with client.ws_connect(target, headers=headers, protocols=["demo.v1"]) as peer:
                    socket = web.WebSocketResponse(protocols=["demo.v1"])
                    await socket.prepare(request)
                    tasks = [asyncio.create_task(copy_messages(a, b))
                             for a, b in ((socket, peer), (peer, socket))]
                    try:
                        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
                        await socket.close()
                    return socket
            async with client.request(request.method, target, headers=headers, data=await request.read(),
                                      allow_redirects=False) as res:
                if request.path == "/demo/":
                    assert "wss://" + domain in res.headers["Content-Security-Policy"]
                returned = [(k, v.replace("wss://" + domain, "wss://" + state["loopback"])
                             if k.lower() == "content-security-policy" else v) for k, v in res.headers.items()
                            if k.lower() in {"content-type", "set-cookie", "cache-control",
                                             "content-security-policy", "referrer-policy", "location"}]
                return web.Response(status=res.status, body=await res.read(), headers=returned)
        except (aiohttp.ClientError, OSError):
            return web.Response(status=502)

    context, pin = fixture_context(folder, (domain,))
    async with tls_proxy(context, forward) as edge, async_playwright() as pw:
        # Keep all browser traffic on loopback, including WebSocket upgrades.
        state["loopback"] = f"127.0.0.1:{edge}"
        browser = await pw.chromium.launch(args=["--ignore-certificate-errors-spki-list=" + pin])
        try:
            with patch("visitors.cloudflared_available", return_value=True), patch("visitors.QuickTunnel", LocalTunnel):
                owner = await browser.new_page(viewport=dict(width=1200, height=800))
                owner.set_default_timeout(9000)
                await owner.goto(f"http://127.0.0.1:{hub.port}/")
                await owner.locator('[data-do=add]:visible').first.click()
                await owner.fill("#smart-source input", address.rsplit(":", 1)[1])
                await owner.click("#smart-source [type=submit]")
                await owner.fill('#smart-review [name=name]', "演示端口")
                await owner.click('#smart-review [type=submit]')
                await owner.get_by_role("button", name="演示端口 的操作").click()
                await owner.click('dialog [data-do=visitor-share]')
                form = owner.locator("#visitor-create")
                await form.locator('[name=access]').select_option("quick")
                await form.locator('[name=path]').fill("/demo/")
                await form.locator('[name=serviceConfirmed]').check()
                await form.locator('[name=publicConfirmed]').check()
                await form.locator('[type=submit]').click()
                link = await owner.locator("#visitor-url").input_value()
                assert link.startswith(origin + "/_qitai/#")
                assert not hub.state["devices"] and not hub.state["address"]
                assert not hub.state["items"][-1]["shared"]
                phone = await browser.new_page(viewport=dict(width=375, height=780), is_mobile=True)
                link = link.replace(origin, "https://" + state["loopback"])
                await phone.goto(link)
                await expect(phone.locator("#context")).to_contain_text("一个浏览器")
                await expect(phone.locator('input[name=password]')).to_be_hidden()
                await phone.get_by_role("button", name="打开项目").click()
                await expect(phone.locator("#api")).to_have_text("接口就绪")
                await expect(phone.locator("#ws")).to_have_text("消息就绪")
                assert phone.url == "https://" + state["loopback"] + "/demo/"
                cookies = [c for c in await phone.context.cookies() if c["name"].startswith("__Host-")]
                assert len(cookies) == 2 and all(c["secure"] and c["httpOnly"] for c in cookies)
                assert await phone.evaluate("document.cookie") == ""
                second = await browser.new_page()
                await second.goto(link)
                await second.get_by_role("button", name="打开项目").click()
                await expect(second.locator("#error")).to_contain_text("名额已满")
                await owner.click('dialog [data-do=visitor-revoke]')
                await owner.click('#visitor-change [type=submit]')
                await expect(owner.locator(".visitor-meta-wrap")).to_contain_text("已撤销")
                assert (await phone.reload()).status == 502
                assert not hub.visitors.live
                assert (await owner.request.get(address + "/demo/")).status == 200
                print("PASS public service, bare port, TLS, WSS, cookie scope, single claim and revoke")
        finally:
            await browser.close()


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        site = folder / "site"
        site.mkdir()
        (site / "index.html").write_text("<h1>Guest session</h1>", "utf8")
        hub = server.Hub(data=folder / "library", port=unused_port())
        await hub.start()
        try:
            await exercise(hub, site, folder)
            await check_service(hub, folder)
        finally:
            await hub.close()


if __name__ == "__main__":
    asyncio.run(main())
