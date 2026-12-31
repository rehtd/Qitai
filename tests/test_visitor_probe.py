"""No DNS requests, network access or visitor credentials in these tests."""
import asyncio
from contextlib import asynccontextmanager
import socket
import ssl
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
from multidict import CIMultiDict

import visitor_probe as check


HOST = "sample-probe.trycloudflare.com"
ORIGIN = "https://" + HOST
CHALLENGE = "test_noncredential-123"


def address(ip):
    return dict(hostname=HOST, host=ip, port=443, family=socket.AF_INET6 if ":" in ip else socket.AF_INET,
                proto=socket.IPPROTO_TCP, flags=socket.AI_NUMERICHOST)


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dns = AsyncMock(return_value=[address("1.1.1.1")])
        self.verified = Mock()
        self.reply = SimpleNamespace(status=200, content_type="text/html",
                                     headers=CIMultiDict({"X-Qitai-Probe": CHALLENGE}))
        self.body = (check.GATE / "index.html").read_bytes()
        self.error = None
        self.calls = []

        @asynccontextmanager
        async def get(session, url, **options):
            self.verified.assert_called_once_with()
            self.calls.append((url, options))
            self.assertFalse(session.trust_env)
            self.assertIsInstance(session.cookie_jar, aiohttp.DummyCookieJar)
            self.assertFalse(options["allow_redirects"])
            self.assertEqual(options["headers"]["X-Qitai-Probe"], CHALLENGE)
            self.assertEqual(options["headers"]["Accept-Encoding"], "identity")
            self.assertNotIn("Authorization", options["headers"])
            self.assertNotIn("Cookie", options["headers"])
            self.assertNotIn("proxy", options)
            self.assertNotIn("auth", options)
            self.assertNotIn("ssl", options)
            if self.error:
                raise self.error
            self.reply.content = asyncio.StreamReader()
            self.reply.content.feed_data(self.body)
            self.reply.content.feed_eof()
            yield self.reply

        for stub in (patch.object(check.ThreadedResolver, "resolve", self.dns),
                     patch.object(aiohttp.ClientSession, "get", get),
                     patch.object(aiohttp, "TCPConnector", wraps=aiohttp.TCPConnector)):
            self.connector = stub.start()
            self.addCleanup(stub.stop)

    async def run_probe(self):
        self.verified.reset_mock()
        return await check.probe(ORIGIN, CHALLENGE, self.verified)

    async def test_verified_guest_only_pinned_dns(self):
        self.dns.return_value = [address(ip) for ip in
                                 ("192.168.1.1", "1.1.1.1", "::1", "2606:4700:4700::1111")]
        self.assertEqual(await self.run_probe(), "ready")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], ORIGIN + "/_qitai/")
        opts = self.connector.call_args.kwargs
        self.assertIs(opts["ssl"], True)
        pinned = opts["resolver"]
        self.dns.return_value = [address("127.0.0.1")]
        for _ in range(2):
            rows = await pinned.resolve(HOST, 443)
            self.assertEqual([row["host"] for row in rows], ["1.1.1.1", "2606:4700:4700::1111"])
        self.dns.assert_awaited_once_with(HOST, 443, socket.AF_UNSPEC)
        with self.assertRaises(OSError):
            await pinned.resolve("elsewhere.trycloudflare.com", 443)
        with self.assertRaises(OSError):
            await pinned.resolve(HOST, 80)

    async def test_reject_untrusted_input_without_dns(self):
        for origin in ("http://" + HOST, ORIGIN + "/_qitai/#fragment", ORIGIN + ":443",
                       ORIGIN + ".example.com", "https://127.0.0.1", "https://example.org"):
            self.assertEqual(await check.probe(origin, CHALLENGE, self.verified), "invalid")
        for challenge in (None, "", "abc\r\nAuthorization: value", "a" * 129):
            self.assertEqual(await check.probe(ORIGIN, challenge, self.verified), "invalid")
        self.dns.assert_not_called()
        self.verified.assert_not_called()
        self.connector.assert_not_called()

    async def test_dns_unavailable_or_no_public_answers(self):
        for ip in ("127.0.0.1", "169.254.169.254", "192.168.0.1", "10.0.0.1", "100.64.0.8",
                   "224.0.0.1", "::1", "fe80::1", "fc00::1", "ff02::1", "::ffff:127.0.0.1"):
            self.dns.return_value = [address(ip)]
            self.assertEqual(await self.run_probe(), "dns", ip)
        self.dns.side_effect = socket.gaierror("unavailable")
        self.assertEqual(await self.run_probe(), "dns")
        self.verified.assert_not_called()
        self.connector.assert_not_called()

    async def test_never_follow_redirect_or_trust_gateway_errors(self):
        self.reply.headers["Location"] = "http://127.0.0.1/"
        for status, result in ((302, "invalid"), (403, "invalid"), (502, "gateway"), (530, "tunnel")):
            self.reply.status = status
            self.assertEqual(await self.run_probe(), result)
        self.assertEqual(len(self.calls), 4)

    async def test_require_exact_html_and_single_matching_header(self):
        for body in (b"", self.body[:-1], self.body + b"!", b"x" * 65536):
            with self.subTest(size=len(body)):
                original, self.body = self.body, body
                self.assertEqual(await self.run_probe(), "invalid")
                self.body = original
        self.reply.content_type = "text/plain"
        self.assertEqual(await self.run_probe(), "invalid")
        self.reply.content_type = "text/html"
        for values in ([], ["wrong"], [CHALLENGE, CHALLENGE]):
            self.reply.headers = CIMultiDict(("X-Qitai-Probe", v) for v in values)
            self.assertEqual(await self.run_probe(), "invalid")

    async def test_errors_are_codes_and_cancellation_propagates(self):
        for error, result in ((ssl.SSLCertVerificationError("untrusted root"), "tls"),
                              (ssl.SSLError("certificate failure"), "tls"),
                              (ConnectionRefusedError("connection closed"), "tunnel"),
                              (asyncio.TimeoutError(), "timeout")):
            self.error = error
            self.assertEqual(await self.run_probe(), result)
        self.error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.run_probe()

    async def test_entire_attempt_including_dns_is_bounded(self):
        async def stuck(*args):
            await asyncio.Event().wait()

        self.dns.side_effect = stuck
        with patch.object(check, "_TIMEOUT", 0.03):
            self.assertEqual(await self.run_probe(), "timeout")
        self.verified.assert_not_called()
        self.connector.assert_not_called()
