import socket
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import network


def record(ip, family=socket.AF_INET):
    return SimpleNamespace(family=family, address=ip)


class InventoryError(Exception):
    pass


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.adapters = Mock(Error=InventoryError)
        self.adapters.net_if_stats.return_value = {
            "Wi-Fi": SimpleNamespace(isup=True),
            "vpn0": SimpleNamespace(isup=True),
            "Ethernet": SimpleNamespace(isup=False),
        }
        self.adapters.net_if_addrs.return_value = {
            "Wi-Fi": [record("192.168.1.30"), record("10.9.0.12"), record("::1", socket.AF_INET6)],
            "vpn0": [record("100.64.0.14"), record("10.9.0.12")],
            "Ethernet": [record("172.20.0.1")],
            "removed": [record("192.168.1.31")],
        }
        module = patch.object(network, "psutil", self.adapters)
        module.start()
        self.addCleanup(module.stop)
        resolver = patch.object(socket, "gethostbyname_ex", return_value=("host", [], ["127.0.1.1"]))
        self.resolve = resolver.start()
        self.addCleanup(resolver.stop)

    def test_active_interfaces_even_if_hostname_is_loopback(self):
        self.assertEqual(network.addresses(), [
            {"ip": "192.168.1.30", "rank": 0, "label": "局域网"},
            {"ip": "100.64.0.14", "rank": 1, "label": "Tailscale / 私有组网"},
            {"ip": "10.9.0.12", "rank": 2, "label": "局域网"},
        ])
        self.resolve.assert_not_called()

    def test_private_ipv4_only(self):
        valid = ["192.168.7.1", "100.127.255.254", "10.0.0.1", "172.16.0.1", "172.31.255.254"]
        invalid = ["0.0.0.0", "127.0.0.1", "169.254.0.1", "192.0.2.1", "100.63.255.254",
                   "100.128.0.1", "172.15.255.254", "172.32.0.1", "8.8.8.8", "224.0.0.1",
                   "255.255.255.255", "192.168.0.999", "10.0.1.1/16", "::1", None]
        self.adapters.net_if_addrs.return_value = {
            "Wi-Fi": [record(ip) for ip in reversed(valid + invalid)] + [record("10.0.1.1", socket.AF_INET6)]
        }
        self.assertEqual([row["ip"] for row in network.addresses()], valid)

    def test_disconnected_interfaces_do_not_reappear_from_stale_dns(self):
        self.resolve.return_value = ("host", [], ["10.9.0.12"])
        self.assertTrue(network.addresses())
        for status in self.adapters.net_if_stats.return_value.values():
            status.isup = False
        self.assertEqual(network.addresses(), [])
        self.resolve.assert_not_called()

    def test_missing_dependency_uses_filtered_hostname_addresses(self):
        self.resolve.return_value = ("host", [], ["127.0.0.1", "8.8.8.8", "10.2.3.4", "10.2.3.4"])
        with patch.object(network, "psutil", None):
            self.assertEqual(network.addresses(), [{"ip": "10.2.3.4", "rank": 2, "label": "局域网"}])

    def test_failed_or_unavailable_interface_inventory_uses_hostname(self):
        self.resolve.return_value = ("host", [], ["172.17.5.1"])
        for probe in (self.adapters.net_if_addrs, self.adapters.net_if_stats):
            with self.subTest(probe=probe):
                probe.side_effect = [OSError("inventory unavailable"), InventoryError(), {}]
                for _ in range(3):
                    self.assertEqual([row["ip"] for row in network.addresses()], ["172.17.5.1"])
                probe.side_effect = None
        self.resolve.side_effect = socket.gaierror("hostname unavailable")
        self.adapters.net_if_stats.side_effect = OSError("stats unavailable")
        self.assertEqual(network.addresses(), [])


if __name__ == "__main__":
    unittest.main()
