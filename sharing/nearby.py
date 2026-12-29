"""Opt-in discovery of one embedded LAN publication. Never broadcast a capability."""
import asyncio
import re
import secrets
import socket
import time

from .client import Transport
from .origins import private
from .protocol import TOKEN, ident, require

PORT = 39742
FIND = re.compile(rb"QT22 FIND ([a-f0-9]{24})")
OFFER = re.compile(rb"QT22 HERE ([a-f0-9]{24}) ([a-f0-9]{24}) ([1-9][0-9]{3,4})")


def lan(ip):
    return private(ip) and ip != "127.0.0.1" and not ip.startswith("100.")


class Nearby(asyncio.DatagramProtocol):
    def __init__(self):
        self.sock = self.site = self.timer = None
        self.seen = {}
        self.scanning = asyncio.Lock()
        self.window = self.sent = 0

    def close(self):
        if self.timer:
            self.timer.cancel()
        if self.site:
            self.site.nearby = None
        if self.sock:
            self.sock.close()
        self.sock = self.site = self.timer = None
        self.lookup = None
        self.pin = ""

    async def advertise(self, site, work, lookup):
        self.close()
        require(site and site.embedded and lan(site.host) and not site.public,
                "请选择局域网直连地址。")
        self.work = ident(work)
        self.lookup = lookup
        self.pin = f"{secrets.randbelow(10**8):08d}"
        self.remaining = 8
        self.until = time.monotonic()+300
        loop = asyncio.get_running_loop()
        try:
            self.sock, _ = await loop.create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", PORT), family=socket.AF_INET)
        except OSError:
            self.close()
            raise ValueError("附近发现端口不可用，请改用二维码或完整链接。") from None
        self.site = site
        site.nearby = self
        self.timer = loop.call_later(300, self.close)
        return {"pin": self.pin, "host": site.host, "port": site.port, "work": work}

    def datagram_received(self, raw, addr):
        match = FIND.fullmatch(raw)
        now = time.monotonic()
        if not (self.sock and match and now < self.until and addr[1] >= 1024 and lan(addr[0])):
            return
        if self.window < now:
            self.sent, self.window = 0, now+1
        if self.sent >= 24:
            return
        self.sent += 1
        nonce = match[1].decode()
        # Source IP of the reply must match the HTTP listener, even on a multihomed host.
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reply:
                reply.bind((self.site.host, 0))
                reply.sendto(f"QT22 HERE {nonce} {self.work} {self.site.port}".encode(), addr)
        except OSError:
            pass

    def exchange(self, work, code):
        require(self.site and self.work == work and time.monotonic() < self.until and self.remaining,
                "附近分享已关闭。")
        self.remaining -= 1
        require(isinstance(code, str) and re.fullmatch("[0-9]{8}", code)
                and secrets.compare_digest(code, self.pin), "取件码无效。")
        self.remaining += 1
        return {"secret": ident(self.lookup(), TOKEN)}

    async def scan(self, addresses):
        require(not self.scanning.locked(), "正在查找附近设备，请稍候。")
        async with self.scanning:
            return await self._scan(addresses)

    async def _scan(self, addresses):
        loop = asyncio.get_running_loop()
        nonce = secrets.token_hex(12)
        found = {}

        class Replies(asyncio.DatagramProtocol):
            def datagram_received(self, raw, addr):
                host = addr[0]
                if len(raw) > 128 or len(found) >= 32 or not lan(host):
                    return
                m = OFFER.fullmatch(raw)
                if m and m[1].decode() == nonce and 1024 <= int(m[3]) <= 65535:
                    key = (host, int(m[3]), m[2].decode())
                    found.setdefault(key, secrets.token_hex(12))

        async def probe(ip):
            # DatagramProtocol also works on Python 3.10 and Windows ProactorEventLoop.
            transport, _ = await loop.create_datagram_endpoint(
                Replies, local_addr=(ip, 0), family=socket.AF_INET, allow_broadcast=True)
            try:
                for _ in range(3):
                    transport.sendto(f"QT22 FIND {nonce}".encode(), ("255.255.255.255", PORT))
                    await asyncio.sleep(.7)
            finally:
                transport.close()

        ips = [a["ip"] for a in addresses if lan(a["ip"])][:12]
        await asyncio.gather(*(probe(i) for i in ips), return_exceptions=True)
        self.seen = {k: (*address, time.monotonic()+120) for address, k in found.items()}
        return {"offers": [dict(id=k, address=f"{ip}:{port}", tag=work[-6:])
                           for (ip, port, work), k in found.items()]}

    async def accept(self, key, code):
        require(isinstance(key, str) and key in self.seen, "请重新搜索附近设备。")
        ip, port, work, until = self.seen[key]
        require(time.monotonic() < until, "请重新搜索附近设备。")
        require(isinstance(code, str) and re.fullmatch("[0-9]{8}", code), "请输入 8 位取件码。")
        base = f"http://{ip}:{port}"
        async with Transport(base) as client:
            response = await client._call(f"/s/{work}/nearby", {"pin": code})
        return {"url": f"{base}/s/{work}#{ident(response.get('secret'), TOKEN)}"}
