"""List private IPv4 addresses for pairing and direct guest links, without binding sockets."""

import ipaddress
import socket

try:
    import psutil
except (ImportError, OSError, RuntimeError):
    # Keep existing installations usable if the native module isn't available.
    psutil = None


# Keep in sync with Android HubApi.origin. is_private also admits unsupported ranges.
TAILNET = ipaddress.ip_network("100.64.0.0/10")
LAN = tuple(ipaddress.ip_network(block) for block in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"))


def _ipv4_candidates():
    if psutil is not None:
        try:
            stats = psutil.net_if_stats()
            interfaces = psutil.net_if_addrs()
            if stats and interfaces:
                # An empty result here is meaningful. Never re-add a down adapter
                # merely because the host name still resolves to its old IP.
                return [record.address for name, records in interfaces.items()
                        if name in stats and stats[name].isup
                        for record in records if record.family == socket.AF_INET]
        except (OSError, RuntimeError, ValueError, psutil.Error):
            pass
    try:
        return socket.gethostbyname_ex(socket.gethostname())[2]
    except (OSError, UnicodeError):
        return []


def addresses():
    """Read a fresh snapshot for each network selection and authorization check."""
    rows = {}
    for addr in _ipv4_candidates():
        if not isinstance(addr, str) or addr in rows:
            continue
        try:
            ip = ipaddress.IPv4Address(addr)
        except ValueError:
            continue
        if ip in TAILNET:
            label, rank = "Tailscale / 私有组网", 1
        elif any(ip in network for network in LAN):
            label, rank = "局域网", (0 if addr.startswith("192.168.") else 2)
        else:
            continue
        rows[addr] = dict(ip=addr, label=label, rank=rank)
    return sorted(rows.values(), key=lambda x: (x["rank"], x["ip"]))
