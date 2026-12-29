"""Bounded in the regular suite. --full uses synthetic input and needs 13 GiB free."""
import argparse
import asyncio
import hashlib
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import time
import zipfile

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharing.client import Transport
from sharing.protocol import (APP, MAX_FILE, MAX_FILES, MAX_TOTAL, MIB, digest, encoded, public_key,
                              publisher_key, seal, token, token_hash)
from sharing.receiver import Receiver
from sharing.station import Station


async def release(site, binding, identity, blob, sha, names):
    rows = [dict(path=name, size=blob.stat().st_size, sha256=sha) for name in names]
    work = secrets.token_hex(12)
    info = dict(app=APP, work=work, revision=1, kind="files", title="传输检查", author="测试",
                license="", note="", description="", entry="", spa=False, created=int(time.time()), files=rows)
    secret = token()
    policy = dict(secret=token_hash(secret), ttl=3600, follow=False, download=True)
    async with Transport(site.url, binding["token"]) as c:
        reply = await c.publisher("begin", dict(work=work, package=seal(info, identity), policy=policy))
        version = digest(encoded(info))
        assert reply["hash"] == version and reply["missing"] == [sha]
        await c.put(work, version, rows[0], blob)
        result = await c.publisher("commit", dict(work=work, hash=version))
        assert result["hash"] == version
    return site.url + "/s/" + work + "#" + secret, work, version


async def archive(site, folder, code, work, version, names, total):
    output = folder/"download.zip"
    url = f"{site.url}/s/{work}/archive/{version}"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600)) as http:
        async with http.get(url, headers={"Authorization": "Bearer "+code}) as response:
            assert response.status == 200 and response.content_type == "application/zip"
            with output.open("xb") as f:
                async for block in response.content.iter_chunked(256*1024):
                    await asyncio.to_thread(f.write, block)
    with zipfile.ZipFile(output) as z:
        assert z.namelist() == names
        assert sum(r.file_size for r in z.infolist()) == total
        assert await asyncio.to_thread(z.testzip) is None
        if total >= 2**32:
            assert any(r.header_offset > 2**31 for r in z.infolist())
            assert output.stat().st_size > 2**32
    output.unlink()


async def run(full):
    length = MAX_FILE if full else 2*MIB
    count = MAX_FILES if full else 160
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        assert shutil.disk_usage(folder).free > (13*1024 if full else 100)*MIB, "Need more temporary space"
        identity = publisher_key(folder/"author")
        site = await Station(folder/"station", port=0).start()
        try:
            blob = folder/"sample.bin"
            with blob.open("xb") as f:
                f.truncate(length)
            h = hashlib.sha256()
            with blob.open("rb") as f:
                while block := f.read(MIB):
                    h.update(block)
            binding = site.store.bind(site.store.invite("demo"), public_key(identity))
            names = [f"文件 {i+1}/片段.bin" for i in range(4)]
            url, work, version = await release(site, binding, identity, blob, h.hexdigest(), names)
            reader = Receiver(folder/"copies", None)
            inspection = await reader.inspect(dict(url=url))
            key = inspection["item"]["id"]
            reader.remember(dict(id=key))
            assert (await reader.diff(key))["bytes"] == length
            saved = await reader.save(key, dict(hash=version, confirm=True), lambda *a: None)
            assert saved["bytes"] == length and saved["downloaded"] == 1
            assert saved["item"]["latest"]["size"] == 4*length <= MAX_TOTAL
            assert site.store.listing(binding["owner"])["usage"]["storage"] == length
            code = reader.records[key]["credential"]
            print("PASS file bytes", length, "logical bytes", 4*length, "one verified upload and download", flush=True)
            await archive(site, folder, code, work, version, names, length*4)
            print("PASS ZIP streamed and verified", length*4, "content bytes", flush=True)
            empty = folder/"empty.txt"
            empty.touch()
            names = [f"目录 {i//100}/说明 {i:04}.txt" for i in range(count)]
            url, work, version = await release(site, binding, identity, empty, digest(b""), names)
            result = await reader.inspect(dict(url=url))
            assert len(result["files"]) == count
            key = result["item"]["id"]
            reader.remember(dict(id=key))
            await archive(site, folder, reader.records[key]["credential"], work, version, names, 0)
            print("PASS", count, "Unicode paths, signed index, empty-file ZIP entries", flush=True)
        finally:
            await site.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--full", action="store_true", help="Exercise the 1 GiB, 4 GiB and 6000-file limits")
    asyncio.run(run(p.parse_args().full))
