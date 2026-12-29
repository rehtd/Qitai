"""Opt-in LAN discovery for an existing phone listener. Replies are hints, never trust anchors."""

import asyncio
import ipaddress
import re
import socket
import time

from network import LAN, psutil

GROUP = "239.255.87.76"
PORT = 47876
_QUERY = re.compile(rb"QITAI_DISCOVER_1 ([0-9a-f]{32})-----")


def _subnet(ip):
    if psutil is None:
        return None
    try:
        for rows in psutil.net_if_addrs().values():
            for row in rows:
                if row.family != socket.AF_INET or row.address != str(ip) or not row.netmask:
                    continue
                subnet = ipaddress.IPv4Network((row.address, row.netmask), strict=False)
                if subnet.prefixlen <= 30 and any(subnet.subnet_of(block) for block in LAN):
                    return subnet
    except (OSError, RuntimeError, ValueError, psutil.Error):
        pass
    return None


class _Responder(asyncio.DatagramProtocol):
    def __init__(self, ip, port, subnet):
        self.ip, self.port, self.subnet = ip, port, subnet
        self.second, self.count = 0, 0
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        # A reply fits inside the query. No tokens, names or account details on UDP.
        match = _QUERY.fullmatch(data)
        if not match or addr[1] < 1024 or self.transport.is_closing():
            return
        client = ipaddress.IPv4Address(addr[0])
        if client not in self.subnet or client in (self.ip, self.subnet.network_address,
                                                    self.subnet.broadcast_address):
            return
        now = int(time.monotonic())
        if now != self.second:
            self.second, self.count = now, 0
        if self.count >= 24:
            return
        self.count += 1
        self.transport.sendto(b"QITAI_HUB_1 %s %d" % (match[1], self.port), addr)


class Discovery:
    """An unavailable multicast adapter or occupied UDP port must not break pairing."""

    def __init__(self):
        self._transport = None
        self._generation = 0
        self.error = ""

    @property
    def active(self):
        return self._transport is not None and not self._transport.is_closing()

    def close(self):
        self._generation += 1
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        self.error = ""

    async def bind(self, ip, port):
        self.close()
        generation = self._generation
        try:
            local = ipaddress.IPv4Address(ip)
        except ValueError:
            return
        if not any(local in block for block in LAN) or not isinstance(port, int) or not 1024 <= port <= 65535:
            return
        subnet = _subnet(local)
        if subnet is None:
            self.error = "无法确定局域网范围，请扫码或输入电脑地址。"
            return
        # asyncio closes the previous socket on the next event-loop turn.
        # Let it release the port before a repeated "enable mobile access".
        await asyncio.sleep(0)
        if generation != self._generation:
            return
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            # Windows receives multicast via INADDR_ANY. Join on the selected interface
            # only, then also filter by its private subnet before sending any reply.
            sock.bind(("0.0.0.0", PORT))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(GROUP) + socket.inet_aton(str(local)))
            sock.setblocking(False)
            transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: _Responder(local, port, subnet), sock=sock)
            sock = None  # ownership transferred to the asyncio transport
            if self._generation == generation:
                self._transport = transport
            else:
                transport.close()
        except (OSError, ValueError, RuntimeError, NotImplementedError):
            if self._generation == generation:
                self.error = "局域网发现暂不可用，请扫码或输入电脑地址。"
        finally:
            if sock is not None:
                sock.close()
