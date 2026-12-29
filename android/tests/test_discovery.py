"""LAN discovery tests. No access to real adapters, sockets, user data or phones."""
import asyncio
from contextlib import contextmanager
import ipaddress
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import discovery

IP = ipaddress.IPv4Address("192.168.12.44")
SUBNET = ipaddress.IPv4Network("192.168.12.0/24")
NONCE = b"83cf04cf538d40808c5da12f7ece22d5"
QUERY = b"QITAI_DISCOVER_1 " + NONCE + b"-----"
PHONE = ("192.168.12.35", 52435)


@contextmanager
def fake_socket():
    # Never replace socket.socket globally. The Windows event loop checks its type.
    create = MagicMock()
    with patch.object(discovery, "socket", SimpleNamespace(**dict(vars(socket), socket=create))):
        yield create


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_no_fallback_to_untrusted_ranges(self):
        def test(mask):
            row = SimpleNamespace(address=str(IP), netmask=mask, family=socket.AF_INET)
            with patch.object(discovery, "psutil", SimpleNamespace(
                    net_if_addrs=lambda: {"Wi-Fi": [row]}, Error=Exception)):
                return discovery._subnet(IP)
        self.assertEqual(test("255.255.255.0"), SUBNET)
        for invalid in ("0.0.0.0", "255.0.0.0", "255.255.255.255", "malformed", None):
            self.assertIsNone(test(invalid))
        with patch.object(discovery, "psutil", None):
            self.assertIsNone(discovery._subnet(IP))

    def test_answers_only_local_queries_and_limits_rate(self):
        service = discovery._Responder(IP, 18787, SUBNET)
        transport = MagicMock()
        transport.is_closing.return_value = False
        service.connection_made(transport)
        for query in (b"", b"QITAI_DISCOVER_1 "+NONCE, QUERY+b"\n", QUERY.replace(b"cf", b"xx"), b"x"*4096):
            service.datagram_received(query, PHONE)
        for host in ("127.0.0.1", "8.8.8.8", "100.64.4.2", "192.168.13.3", "192.168.12.0",
                     "192.168.12.255", str(IP)):
            service.datagram_received(QUERY, (host, PHONE[1]))
        service.datagram_received(QUERY, (PHONE[0], 53))
        transport.sendto.assert_not_called()
        with patch("discovery.time.monotonic", return_value=123):
            service.datagram_received(QUERY, PHONE)
            expected = b"QITAI_HUB_1 " + NONCE + b" 18787"
            transport.sendto.assert_called_once_with(expected, PHONE)
            self.assertLessEqual(len(expected), len(QUERY))
            for _ in range(40):
                service.datagram_received(QUERY, PHONE)
            self.assertEqual(transport.sendto.call_count, 24)
        transport.is_closing.return_value = True
        service.datagram_received(QUERY, PHONE)
        self.assertEqual(transport.sendto.call_count, 24)

    async def test_lifecycle_and_interface_selection(self):
        instance = discovery.Discovery()
        loop = asyncio.get_running_loop()
        with patch("discovery._subnet", return_value=SUBNET), fake_socket() as create, \
                patch.object(loop, "create_datagram_endpoint", new_callable=AsyncMock) as start:
            for unsupported in ("", "127.0.0.1", "100.64.0.1", "8.8.8.8", "not-an-ip"):
                await instance.bind(unsupported, 8787)
            await instance.bind(str(IP), 80)
            create.assert_not_called()
            transport = MagicMock()
            transport.is_closing.return_value = False
            start.return_value = (transport, None)
            await instance.bind(str(IP), 8787)
            self.assertTrue(instance.active)
            create.return_value.setsockopt.assert_called_once_with(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                socket.inet_aton("239.255.87.76")+IP.packed)
            create.return_value.close.assert_not_called()
            await instance.bind("100.71.0.2", 8787)
            self.assertFalse(instance.active)
            transport.close.assert_called_once()
            instance.close()
            transport.close.assert_called_once()

    async def test_rebind_waits_for_the_old_transport_to_release_its_port(self):
        instance = discovery.Discovery()
        loop = asyncio.get_running_loop()
        busy = False

        def bind(addr):
            nonlocal busy
            if busy:
                raise OSError("Address still in use")
            busy = True

        def release():
            nonlocal busy
            busy = False

        with patch("discovery._subnet", return_value=SUBNET), fake_socket() as create, \
                patch.object(loop, "create_datagram_endpoint", new_callable=AsyncMock) as start:
            create.return_value.bind.side_effect = bind
            transport = MagicMock()
            transport.is_closing.return_value = False
            transport.close.side_effect = lambda: loop.call_soon(release)
            start.return_value = (transport, None)
            for _ in range(3):
                await instance.bind(str(IP), 8787)
                self.assertTrue(instance.active)
            instance.close()
            await asyncio.sleep(0)
            self.assertFalse(busy)

    async def test_cleanup_on_port_busy_or_stop_while_binding(self):
        instance = discovery.Discovery()
        loop = asyncio.get_running_loop()
        with patch("discovery._subnet", return_value=SUBNET), fake_socket() as create, \
                patch.object(loop, "create_datagram_endpoint", new_callable=AsyncMock) as start:
            create.return_value.bind.side_effect = OSError("Address in use")
            await instance.bind(str(IP), 8787)
            self.assertFalse(instance.active)
            self.assertTrue(instance.error)
            create.return_value.close.assert_called_once()
            create.return_value.bind.side_effect = None
            stale = MagicMock()

            async def stopped(*args, **kwargs):
                instance.close()
                return stale, None
            start.side_effect = stopped
            await instance.bind(str(IP), 8787)
            stale.close.assert_called_once()
            self.assertFalse(instance.active)
            self.assertFalse(instance.error)


if __name__ == "__main__":
    unittest.main()
