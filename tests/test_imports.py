import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import imports
from imports import import_file


def request(*chunks, length=None):
    async def read(size):
        for chunk in chunks:
            if isinstance(chunk, BaseException):
                raise chunk
            for i in range(0, len(chunk), size):
                yield chunk[i:i + size]
    return SimpleNamespace(content=SimpleNamespace(iter_chunked=read), content_length=length)


class UploadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / ".state" / "imports"

    def assert_empty(self):
        self.assertFalse(imports._pending)
        self.assertFalse(self.folder.exists() and list(self.folder.iterdir()))

    async def test_html_title_and_binary_copy(self):
        body = "<title>课堂 &amp; 练习</title>".encode()
        path, title = await import_file(request(body[:3], body[3:], length=len(body)),
                                        self.folder, "原始文件.HTML")
        self.assertEqual(title, "课堂 & 练习")
        self.assertEqual(path.parent, self.folder)
        self.assertRegex(path.name, r"^[a-f0-9]{32}\.html$")
        self.assertEqual(path.read_bytes(), body)
        for suffix in ("pdf", "mp4", "mp3", "txt", "jpg", "htm"):
            content = b"document" * 10000
            other, name = await import_file(request(content), self.folder, "新" * 75 + "." + suffix)
            self.assertEqual(name, "新" * 60)
            self.assertEqual(other.read_bytes(), content)
            self.assertEqual(other.suffix, "." + suffix)
        self.assertFalse(imports._pending)

    async def test_invalid_names_empty_and_incomplete(self):
        for name in ("", "../test.html", "C:\\x.txt", "x:y.jpg", "a.py", "a.exe", "x\0.txt"):
            with self.assertRaises(ValueError):
                await import_file(request(b"data"), self.folder, name)
        for req in (request(), request(length=0), request(b"x", length=2), request(b"xx", length=1)):
            with self.assertRaises(ValueError):
                await import_file(req, self.folder, "test.txt")
            self.assert_empty()

    async def test_quotas_preflight_and_chunked(self):
        self.assertEqual(imports._MAX_FILE, 32 * 1024 * 1024)
        self.assertEqual(imports._MAX_TOTAL, 512 * 1024 * 1024)
        with patch.object(imports, "_MAX_FILE", 4), patch.object(imports, "_MAX_TOTAL", 6):
            for req in (request(length=5), request(b"1234", b"5")):
                with self.assertRaisesRegex(ValueError, "32 MiB"):
                    await import_file(req, self.folder, "x.txt")
                self.assert_empty()
            await import_file(request(b"1234", length=4), self.folder, "x.txt")
            for req in (request(length=3), request(b"12", b"3")):
                with self.assertRaisesRegex(ValueError, "512 MiB"):
                    await import_file(req, self.folder, "x.txt")
            await import_file(request(b"12"), self.folder, "x.txt")
            self.assertEqual(sum(p.stat().st_size for p in self.folder.iterdir()), 6)

    async def test_concurrent_uploads_reserve_space(self):
        async def interleaved(size):
            yield b"12"
            with self.assertRaisesRegex(ValueError, "512 MiB"):
                await import_file(request(b"abc", length=3), self.folder, "second.txt")
            yield b"34"
        req = SimpleNamespace(content=SimpleNamespace(iter_chunked=interleaved), content_length=4)
        with patch.object(imports, "_MAX_TOTAL", 6):
            await import_file(req, self.folder, "first.txt")
            await import_file(request(b"56"), self.folder, "third.txt")
        self.assertFalse(imports._pending)

    async def test_cleanup_after_interruption_validation_and_collision(self):
        for exc in (ConnectionResetError(), asyncio.CancelledError()):
            with self.assertRaises(type(exc)):
                await import_file(request(b"first", exc), self.folder, "file.pdf")
            self.assert_empty()
        with patch.object(imports, "static_config", side_effect=ValueError("invalid")):
            with self.assertRaises(ValueError):
                await import_file(request(b"x"), self.folder, "file.pdf")
            self.assert_empty()
        with patch.object(imports.secrets, "token_hex", return_value="existing"):
            first, _ = await import_file(request(b"first"), self.folder, "test.pdf")
            with self.assertRaises(FileExistsError):
                await import_file(request(b"second"), self.folder, "next.pdf")
            self.assertEqual(first.read_bytes(), b"first")
