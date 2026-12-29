"""Parse only station origins and links issued by this protocol."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit

from aiohttp.resolver import ThreadedResolver

from .protocol import TOKEN, WORK, require

_NETWORKS = [ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def private(ip):
    try:
        value = ipaddress.ip_address(ip)
        return str(value) == "127.0.0.1" or any(value in subnet for subnet in _NETWORKS)
    except ValueError:
        return False


def domain(value):
    require(isinstance(value, str) and 3 <= len(value) <= 240 and "." in value and
            all(_LABEL.fullmatch(part) for part in value.split(".")) and
            any(char.isalpha() for char in value.split(".")[-1]), "请输入有效的域名。")
    return value


def _parts(value):
    require(isinstance(value, str) and 0 < len(value) <= 1024 and value.isascii()
            and not re.search(r"[\x00-\x20\x7f\\@%?]", value), "请输入完整的栖台分享地址。")
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError as exc:
        raise ValueError("分享地址或端口无效。") from exc
    require(u.scheme in ("http", "https") and u.hostname and u.hostname == u.netloc.split(":")[0]
            and u.netloc == u.hostname + (":" + str(port) if port is not None else ""), "分享地址无效。")
    if u.scheme == "http":
        require(private(u.hostname) and port and port >= 1024,
                "公网分享站必须使用 HTTPS。私网地址应填写完整的 IPv4 地址和端口。")
    else:
        domain(u.hostname)
        require(port is None or port == 443 or port >= 1024)
    return u


def origin(value):
    u = _parts(value)
    require(u.path in ("", "/") and not u.fragment, "只需填写站点根地址。")
    return u.scheme + "://" + (u.hostname if u.scheme == "https" and u.port == 443 else u.netloc)


def parse_link(value):
    u = _parts(value)
    require(u.path.startswith("/s/") and WORK.fullmatch(u.path[3:]) and TOKEN.fullmatch(u.fragment),
            "请粘贴完整分享链接，保留井号和后面的内容。")
    return origin(u.scheme + "://" + u.netloc), u.path[3:], u.fragment


class PublicResolver(ThreadedResolver):
    """Names never resolve to an internal destination. Direct LAN use requires a literal IP."""
    async def resolve(self, host, port=0, family=socket.AF_INET):
        rows = await super().resolve(host, port, family)
        allowed = []
        for row in rows:
            address = ipaddress.ip_address(row["host"])
            if address.is_global and not address.is_multicast and not address.is_reserved:
                allowed.append(row)
        if not allowed:
            raise OSError("分享站域名没有可用的公网地址。")
        return allowed
