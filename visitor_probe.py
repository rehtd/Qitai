"""Verify a temporary guest gateway without a visitor token, password or session."""
import asyncio
import ipaddress
import re
import socket
import ssl
from urllib.parse import urlsplit

import aiohttp
from aiohttp.resolver import ThreadedResolver

from official import valid_origin
from tunnels import quick_origin
from visitor_http import GATE


_TIMEOUT = 8
_HEADER = "X-Qitai-Probe"


class _Pinned(aiohttp.abc.AbstractResolver):
    """Keep the original hostname for Host/SNI but connect only to vetted IPs."""

    def __init__(self, host, rows):
        self.host = host
        self.rows = rows

    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        if host != self.host or port != 443:
            raise OSError("Unexpected probe destination")
        return self.rows

    async def close(self):
        pass


def _public(row):
    try:
        address = ipaddress.ip_address(row["host"])
    except ValueError:
        return False
    return (row["port"] == 443 and address.is_global and not address.is_multicast
            and not address.is_reserved and not getattr(address, "scope_id", None)
            and not getattr(address, "ipv4_mapped", None)
            and not getattr(address, "sixtofour", None))


async def _check(origin, challenge, on_verify):
    host = urlsplit(origin).hostname
    resolver = ThreadedResolver()
    try:
        rows = await resolver.resolve(host, 443, socket.AF_UNSPEC)
    except asyncio.TimeoutError:
        raise
    except OSError:
        return "dns"
    finally:
        await resolver.close()
    addresses = [row for row in rows if _public(row)]
    if not addresses:
        return "dns"

    expected = (GATE / "index.html").read_bytes()
    on_verify()
    # Keep aiohttp's default TLS verification, including the Windows trust store.
    connector = aiohttp.TCPConnector(resolver=_Pinned(host, addresses), ssl=True,
                                      use_dns_cache=False, force_close=True)
    async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(),
                                     trust_env=False, auto_decompress=False) as session:
        headers = {_HEADER: challenge, "Accept-Encoding": "identity", "Cache-Control": "no-cache"}
        async with session.get(origin + "/_qitai/", headers=headers, allow_redirects=False) as reply:
            if reply.status == 530:
                return "tunnel"
            if reply.status >= 500:
                return "gateway"
            if (reply.status != 200 or reply.headers.getall(_HEADER, []) != [challenge]
                    or reply.content_type != "text/html"):
                return "invalid"
            # Bound the read even if a wrong upstream streams an unbounded page.
            try:
                body = await reply.content.readexactly(len(expected))
            except asyncio.IncompleteReadError:
                return "invalid"
            if body != expected or await reply.content.read(1):
                return "invalid"
            return "ready"


async def probe(origin, challenge, on_verify, *, official_domain=None):
    """Return just a state code. Cancellation must propagate to close the session."""
    allowed = (quick_origin(origin) if official_domain is None else valid_origin(origin, official_domain))
    if (not allowed or not isinstance(challenge, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", challenge)):
        return "invalid"
    try:
        return await asyncio.wait_for(_check(origin, challenge, on_verify), timeout=_TIMEOUT)
    except asyncio.TimeoutError:
        return "timeout"
    except (aiohttp.ClientSSLError, ssl.SSLError, ssl.CertificateError):
        return "tls"
    except (aiohttp.ClientError, OSError):
        return "tunnel"
    except ValueError:
        return "invalid"
