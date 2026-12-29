"""Verify real project transfers and signed Android offers across both runtimes."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from android.build import EXE, find_jdk, local_paths
from android.tests.test_bundles import json_jar
from library import Library
from sharing.publisher import Publisher
from sharing.protocol import digest, verify
from sharing.delivery import Content
from unittest.mock import patch
from aiohttp import web
from sharing.station import Station


async def exercise():
    jdk = find_jdk(local_paths())
    jar = json_jar(local_paths())
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        client = ROOT/"android/src/cn/qitai/hub"
        subprocess.run([jdk/("javac"+EXE), "-encoding", "UTF-8", "-cp", jar, "-d", base,
                        client/"ShareProtocol.java", client/"ShareStore.java", client/"DirectOffer.java",
                        ROOT/"android/tests/ShareTest.java"],
                       check=True, timeout=45)
        site = await Station(base/"station", port=0).start()
        author = Publisher(base/"author", Library(base/"library"), lambda: [])
        link = base/"link.txt"
        demo = base/"project"
        demo.mkdir()
        (demo/"index.html").write_bytes(b"Hello")
        (demo/"a.js").write_bytes(b"start")
        (demo/"中文.txt").write_bytes(b"Hello")
        project = author.lib.build(dict(name="跨平台", path=str(demo), kind="static", shared=False), True)
        author.lib.replace(project)
        source = dict(project=project["id"], title="跨平台", author="作者")
        progress = lambda *args: None

        async def run(operation):
            command = [jdk/("java"+EXE), "-ea", "-Dfile.encoding=UTF-8", "-cp", os.pathsep.join(map(str, [base, jar])),
                       "cn.qitai.hub.ShareTest", operation, link, base]
            result = await asyncio.to_thread(subprocess.run, command, timeout=40)
            assert result.returncode == 0

        try:
            sid = (await author.bind(dict(url=site.url, code=site.store.invite("qa"), confirm=True)))["id"]
            review = await author.review(source, progress)
            opts = dict(site=sid, confirm=True, indices=[0, 1, 2],
                        policy=dict(password="password1", follow=True, download=True, slots=1))
            first = await author.publish(dict(opts, draft=review["draft"]), progress)
            link.write_text(first["url"], encoding="ascii")
            attempts = []
            first_blob = []
            send = Content.send

            async def interrupted(content, request, row, **options):
                if not first_blob:
                    first_blob.append(row["sha256"])
                if row["sha256"] != first_blob[0] and not attempts:
                    attempts.append(row["path"])
                    response = web.StreamResponse(headers={"Content-Length": str(row["size"])})
                    await response.prepare(request)
                    await response.write(content.path(row).read_bytes()[:2])
                    request.transport.close()
                    return response
                if request.headers.get("Range") and row["path"] == attempts[0]:
                    attempts.append(request.headers["Range"])
                return await send(content, request, row, **options)

            with patch.object(Content, "send", interrupted):
                await run("start")
            assert "bytes=2-" in attempts, attempts
            # The same Android sender must work with the desktop verifier.
            # A file named index.html only becomes a project by explicit choice.
            for name, kind, entry, count in (("single", "web", "练习.HTM", 1),
                                             ("multi", "web", "français.html", 3),
                                             ("ordinary", "files", "", 1)):
                offer = json.loads((base / (name+".json")).read_text("utf-8"))
                info, checksum = verify(offer["package"], offer["work"])
                assert checksum == offer["hash"] and info["kind"] == kind and info["entry"] == entry
                assert len(info["files"]) == count
                assert all(row["sha256"] == digest(b"<h1>Demo</h1>") for row in info["files"])
            print("PASS Android to desktop signed projects, custom entry and non-project file")
            await author.manage(dict(work=first["work"], action="renew", ttl=0))
            await run("renew")
            (demo/"a.js").write_bytes(b"after")
            review = await author.review(dict(source, work=first["work"]), progress)
            await author.publish(dict(opts, draft=review["draft"]), progress)
            await run("update")
            await author.manage(dict(work=first["work"], action="revoke", confirm=True))
            await run("stop")
            await site.close()
            await run("offline")
        finally:
            await author.close()
            await site.close()


if __name__ == "__main__":
    asyncio.run(exercise())
