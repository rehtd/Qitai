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
CHAT_UA = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Mobile Safari/537.36 MicroMessenger/8.0.60"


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


def local_probe(folder, address):
    # Use the disposable TLS proxy rather than resolving a real provider name.
    trust = ssl.create_default_context(cafile=str(folder / "loopback.pem"))

    async def verify(origin, challenge, on_verify):
        on_verify()
        async with aiohttp.ClientSession() as client:
            async with client.get("https://" + address + "/_qitai/", ssl=trust,
                                  headers={"X-Qitai-Probe": challenge}, allow_redirects=False) as reply:
                assert reply.status == 200 and reply.headers["X-Qitai-Probe"] == challenge
                assert await reply.read() == (ROOT / "guest" / "index.html").read_bytes()
                return "ready"
    return verify


async def exercise(hub, site, folder):
    item = hub.lib.build(dict(kind="static", path=str(site), name="TLS 示例", shared=False), True)
    hub.lib.replace(item)
    preview = await hub.visitors.preview({"id":item["id"]})
    async with async_playwright() as pw:
        context, pin = fixture_context(folder)
        browser = await pw.chromium.launch(args=["--ignore-certificate-errors-spki-list=" + pin])
        try:
            for mode in ("fixed", "quick"):
                await check(browser, hub, context, item, preview, mode, folder)
                if mode == "fixed":
                    preview = await hub.visitors.preview({"id":item["id"]})
        finally:
            await browser.close()


async def check_mobile_invite(browser, link, site, observations):
    """Mobile browser emulation only. Real messaging clients have separate network policies."""
    page = await browser.new_page(
        viewport={"width": 350, "height": 740}, is_mobile=True, has_touch=True,
        user_agent=CHAT_UA)
    page.set_default_timeout(6500)
    clean, secret = link.split("#")
    faults, actions, requests = [], [], []
    page.on("pageerror", lambda e: faults.append(str(e)))
    page.on("request", lambda req: requests.append(req.url))
    await page.add_init_script("Object.defineProperty(window, 'AbortController', {value: undefined})")

    async def info(route):
        actions.append("info")
        if len(actions) in (1, 3):
            await route.abort("connectionfailed")
        elif len(actions) == 4:
            await route.fulfill(status=503, body="Temporarily unavailable")
        else:
            await route.continue_()

    await page.route("**/_qitai/info", info)
    try:
        # Simulate a chat link with tracking parameters, and a dropped first read.
        await page.goto(clean + "?from=singlemessage#" + secret + "&isappinstalled=0")
        await expect(page.locator("#gate")).to_be_visible()
        assert page.url == clean and len(actions) == 2
        await page.goto(link + "?from=timeline&scene=1")
        await expect(page.locator("#retry")).to_be_visible()
        assert page.url == clean and len(actions) == 4
        await page.locator("#retry").click()
        await expect(page.locator("#gate")).to_be_visible()
        assert len(actions) == 5 and page.url == clean
        assert not await page.context.cookies()
        assert secret not in await page.evaluate("JSON.stringify([history.state, localStorage, sessionStorage])")

        # The invitation must never be taken from an HTTP parameter or another site.
        await page.reload()
        await expect(page.locator("#recover")).to_be_visible()
        await page.locator("#original").fill("https://other.invalid/_qitai/#" + secret)
        await page.locator("#recover button").click()
        await expect(page.locator("#error")).to_contain_text("同一")
        assert len(actions) == 5 and await page.locator("#original").input_value() == ""
        await page.locator("#original").fill(link)
        await page.locator("#recover button").click()
        await expect(page.locator("#gate")).to_be_visible()
        assert len(actions) == 6 and await page.locator("#original").input_value() == ""
        await page.goto(clean + "#" + secret + "x")
        await expect(page.locator("#recover")).to_be_visible()
        assert len(actions) == 6
        # A syntactically valid but wrong token must fail once, with no automatic retry.
        changed = ("A" if secret[0] != "A" else "B") + secret[1:]
        await page.goto(clean + "#" + changed)
        await expect(page.locator("#error")).to_contain_text("链接无效")
        await expect(page.locator("#retry")).to_be_hidden()
        assert len(actions) == 7
        assert not any(secret in url for url in requests)
        assert not any(path == "/_qitai/enter" for path, _ in observations)
        assert site.row["count"] == site.row["visits"] == 0
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not faults, faults
    finally:
        await page.close()
    print("PASS simulated in-app browser: link suffixes, retry, manual recovery and preview isolation")


async def check(browser, hub, context, item, preview, mode, folder):
    from unittest.mock import patch
    public = {}
    observations = []

    async def relay(request, client):
        assert request.host == public["local"]
        headers = {k:v for k,v in request.headers.items()
                   if k.lower() in {"origin","range","cookie","x-qitai-guest","content-type","x-qitai-probe"}}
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
                            if k.lower() in {"content-type","set-cookie","cache-control","content-security-policy","x-qitai-probe"}}
                observations.append((request.path, response.status))
                return web.Response(status=response.status, headers=returned, body=await response.read())
        except aiohttp.ClientError:
            return web.Response(status=502)

    async with tls_proxy(context, relay) as port:
        public["local"] = f"127.0.0.1:{port}"
        public["authority"] = f"{HOST}:8443" if mode=="fixed" else "guest-test.trycloudflare.com"
        origin = "https://" + public["authority"]

        class LocalTunnel:
            def __init__(self, guest_port):
                self.running = False

            async def start(self):
                self.running = True
                return origin

            async def close(self):
                self.running = False

        with (patch("visitors.QuickTunnel", LocalTunnel),
              patch("visitors.probe", local_probe(folder, public["local"]))):
            options = dict(id=item["id"],preview=preview["preview"],mode=mode,origin=origin,
                           ttl=900,publicConfirmed=True,password="sample",limit=1)
            row = (await hub.visitors.api("create",options))["item"]
            public["upstream"] = "127.0.0.1:" + str(row["port"])
            if mode == "quick":
                assert row["status"] == "pending" and not row["url"]
                site = hub.visitors.live[row["id"]]
                await asyncio.wait_for(asyncio.shield(site.verifier), 5)
                row = hub.visitors.public(site.row)
                assert row["status"] == "active" and row["count"] == 0
            assert row["origin"] == origin and row["port"] != hub.port
            if mode == "quick":
                link = row["url"].replace(origin, "https://" + public["local"])
                await check_mobile_invite(browser, link, site, observations)
            page = await browser.new_page(viewport={"width":375,"height":760},
                                          **({"is_mobile": True, "user_agent": CHAT_UA} if mode == "quick" else {}))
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
                   if k.lower() in {"origin", "cookie", "content-type", "x-qitai-guest", "sec-fetch-site", "x-qitai-probe"}}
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
                                             "content-security-policy", "referrer-policy", "location", "x-qitai-probe"}]
                return web.Response(status=res.status, body=await res.read(), headers=returned)
        except (aiohttp.ClientError, OSError):
            return web.Response(status=502)

    context, pin = fixture_context(folder, (domain,))
    async with tls_proxy(context, forward) as edge, async_playwright() as pw:
        # Keep all browser traffic on loopback, including WebSocket upgrades.
        state["loopback"] = f"127.0.0.1:{edge}"
        browser = await pw.chromium.launch(args=["--ignore-certificate-errors-spki-list=" + pin])
        try:
            with (patch("visitors.cloudflared_available", return_value=True),
                  patch("visitors.QuickTunnel", LocalTunnel),
                  patch("visitors.probe", local_probe(folder, state["loopback"]))):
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
                phone = await browser.new_page(viewport=dict(width=375, height=780), is_mobile=True,
                                               user_agent=CHAT_UA)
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
