"""Opt-in GitHub projects. Preparation is separate from offline QA execution."""
import argparse
import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import AsyncMock, patch
from urllib.parse import urljoin, urlsplit

import aiohttp
from aiohttp.test_utils import unused_port

from qa.suite import COMPAT, ROOT, clean

CASES = tuple(COMPAT)
CACHE = ROOT / "test-output" / "compat-cache"
PHONE, LOCAL = "127.0.0.2", "127.0.0.1"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def recipe(key):
    check(key in CASES, "未知项目")
    mod = import_module("qa.compat_" + key)
    check(re.fullmatch(r"[a-f0-9]{40}", mod.REVISION), "必须锁定提交")
    check(re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+", mod.URL), "项目来源无效")
    return mod


def receipt(mod):
    return dict(project=mod.PROJECT, revision=mod.REVISION, url=mod.URL,
                license=mod.LICENSE, format=1)


def folder(key, mod):
    return CACHE / (key + "-" + mod.REVISION[:12])


def content_id(path):
    # Detect partial copies and changed dependencies before starting a cached application.
    # A local receipt is a consistency check, not a trust boundary against the local user.
    digest = hashlib.sha256()
    for item in sorted(path.rglob("*")):
        relative = item.relative_to(path).as_posix()
        if relative == ".prepared.json":
            continue
        if item.is_symlink():
            # venv and npm may create executable links on Unix.
            data = os.readlink(item).encode("utf-8")
            tag = b"L" + hashlib.sha256(data).digest()
        elif item.is_file():
            file_hash = hashlib.sha256()
            with item.open("rb") as file:
                for block in iter(lambda: file.read(1024 * 1024), b""):
                    file_hash.update(block)
            tag = b"F" + file_hash.digest()
        else:
            continue
        digest.update(relative.encode("utf-8") + b"\0" + tag)
    return digest.hexdigest()


def record(target, mod):
    data = dict(**receipt(mod), content=content_id(target))
    with (target / ".prepared.json").open("x", encoding="utf-8") as dst:
        json.dump(data, dst)


def verified(key, mod):
    path = folder(key, mod)
    marker = path / ".prepared.json"
    message = f"未准备或版本不匹配，请运行 python -B -m qa.compat --prepare --case {key}"
    check(path.resolve() == path and marker.is_file() and not marker.is_symlink(), message)
    try:
        data = json.loads(marker.read_text("utf-8"))
    except ValueError:
        raise ValueError("兼容性缓存记录损坏，请先移开对应的缓存目录再准备") from None
    check(isinstance(data, dict) and all(data.get(k) == v for k, v in receipt(mod).items()),
          "缓存版本不符，请先移开对应的缓存目录再准备")
    check(data.get("content") == content_id(path), "缓存已变化，请先移开对应的缓存目录再准备")
    return path


def prepare(key, mod, kit=None):
    target = folder(key, mod)
    if target.exists():
        verified(key, mod)
        check(not kit or (target / "vm").is_dir(), "已有宿主机模式缓存，请移开后再切换")
        print(mod.PROJECT, "复用已准备的资源")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    check(target.resolve() == target, "缓存不能重定向到其他目录")
    target.mkdir()
    try:
        if kit:
            from qa import compat_guest
            compat_guest.prepare(target, kit)
            (target / "image.txt").write_text(mod.IMAGE + "\n", encoding="ascii")
        else:
            mod.prepare(target)
        record(target, mod)
    except BaseException:
        # Only remove the new, uncommitted directory created above.
        shutil.rmtree(target)
        raise


class Case:
    def __init__(self, mod, cache, tmp, out, browser, hub, client):
        self.mod, self.cache, self.tmp, self.out = mod, cache, tmp, out
        self.browser, self.hub, self.client = browser, hub, client
        self.pages, self.steps, self.images, self.notes = [], [], [], []
        self.key = self.guest_id = self.process_handle = None
        self.token = ""
        self.finished = False

    def note(self, label):
        self.notes.append(label)
        print("NOTE", label, flush=True)

    def ok(self, label):
        self.steps.append(label)
        print("PASS", label, flush=True)

    async def shot(self, page, name):
        check(re.fullmatch(r"[a-zA-Z0-9_-]+", name), "截图名称无效")
        file = name + ".png"
        await page.screenshot(path=self.out / file, animations="disabled")
        self.images.append(file)

    port = staticmethod(unused_port)

    async def wait_port(self, port, timeout=45):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            if self.process_handle and self.process_handle.poll() is not None:
                raise RuntimeError(f"样例服务提前退出 ({self.process_handle.returncode})")
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(LOCAL, port), 1)
                writer.close()
                await writer.wait_closed()
                return
            except (OSError, asyncio.TimeoutError):
                await asyncio.sleep(.25)
        raise RuntimeError("样例服务未在预期时间内启动")

    @asynccontextmanager
    async def process(self, argv, cwd, env=None):
        clean_env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "LANG", "TZ", "PATHEXT"}}
        clean_env.update(dict.fromkeys(("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
                                        "LOCALAPPDATA", "APPDATA", "XDG_CACHE_HOME"), str(self.tmp)))
        clean_env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        clean_env.update(env or {})
        child = self.process_handle = subprocess.Popen(
            argv, cwd=cwd, env=clean_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    await asyncio.to_thread(child.wait, timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    await asyncio.to_thread(child.wait)
            self.process_handle = None

    async def api(self, action, data=None, phone=False, status=200):
        base = f"http://{PHONE if phone else LOCAL}:{self.hub.port}"
        headers = {"X-Qitai": "1", "Origin": base, "X-Device": self.token if phone else ""}
        async with self.client.post(base + "/api/" + action, json=data or {}, headers=headers) as res:
            if res.status != status:
                detail = (await res.json()).get("error", "") if res.content_type == "application/json" else ""
                raise RuntimeError(f"{action} HTTP {res.status} {detail[:150]}")
            if action == "offline/file":
                return await res.read()
            if res.content_type == "application/json":
                return await res.json()

    async def setup(self):
        check(not any(self.hub.state[k] for k in ("items", "devices", "address")), "初始库不为空")
        await self.api("share", {"ip": PHONE})
        invite = await self.api("invite")
        self.token = (await self.api("pair", {"code": invite["token"]}, True))["token"]
        self.ok("空库启动，使用一次性邀请独立配对")

    async def page(self, url, mobile):
        target = urlsplit(url)
        check(target.hostname in (LOCAL, PHONE, "localhost") and target.scheme == "http", "仅允许本机测试")

        async def local_only(route):
            actual = urlsplit(route.request.url)
            if actual.scheme == target.scheme and actual.netloc == target.netloc:
                await route.continue_()
            else:
                await route.abort()

        ctx = await self.browser.new_context(
            viewport=dict(width=390, height=844) if mobile else dict(width=1320, height=830),
            is_mobile=mobile, has_touch=mobile, locale="zh-CN", service_workers="block")
        self.pages.append(ctx)
        await ctx.route("**/*", local_only)

        async def local_socket(ws):
            address = urlsplit(ws.url)
            if address.scheme == "ws" and address.netloc == target.netloc:
                ws.connect_to_server()
            else:
                await ws.close()

        await ctx.route_web_socket("**/*", local_socket)
        page = await ctx.new_page()
        page.set_default_timeout(15000)
        await page.goto(url, wait_until="domcontentloaded")
        return page

    async def service(self, port, path="/"):
        self.upstream = port
        return await self.attach("service", str(port), path, url=str(port))

    async def static(self, root, spa=True):
        self.upstream = None
        # Use a disposable copy so a real delta can be tested without changing the upstream build.
        dest = self.tmp / "演示 发布目录"
        single = root.is_file()
        if single:
            dest.mkdir()
            (dest / "unselected-note.txt").write_text("not selected", encoding="utf-8")
            self.entry = root = shutil.copyfile(root, dest / root.name)
        else:
            root = shutil.copytree(root, dest)
            self.entry = root / "index.html"
        self.before = self.entry.read_bytes()
        result = await self.attach("static", str(root), "/", path=str(root), spa=spa)
        await self.offline(single=single)
        return result

    async def attach(self, kind, raw, entry, **config):
        rows = (await self.api("smart/inspect", {"value": raw}))["rows"]
        check(any(row["kind"] == kind for row in rows), "未识别项目类型")
        if kind == "service":
            check(not rows[0]["shared"], "展示端口未默认收起")
        item = (await self.api("save", dict(kind=kind, name=self.mod.PROJECT,
                                            shared=False, projectPort=self.port(), **config)))["item"]
        self.key = item["id"]
        ref = {"id": self.key}
        check(not (await self.api("state", phone=True))["items"], "私有项目可见")
        self.ok("自动识别并接入，验证私有状态下配对设备不可见")
        name = self.mod.PROJECT + " · 示例"
        await self.api("save", dict(**ref, name=name, group="外部项目", shared=True))
        await self.api("pin", dict(**ref, pin=True))
        items = (await self.api("state", phone=True))["items"]
        check(len(items) == 1 and items[0]["id"] == self.key and items[0]["pin"]
              and items[0]["name"] == name and items[0]["group"] == "外部项目"
              and not {"config", "script", "path"} & items[0].keys(), "管理变更同步或隔离异常")
        self.ok("重命名、分组、置顶和共享生效，配对列表不含本地配置")
        home = (await self.api("open", ref))["url"]
        link = (await self.api("open", ref, phone=True))["url"]
        async with self.client.get(urljoin(link, "/"), allow_redirects=False) as res:
            check(res.status == 401, "项目端口缺少访问保护")
        desktop = await self.page(home, False)
        phone = await self.page(link, True)
        check("__qitai_enter" not in phone.url, "项目票据未生效")
        if entry != "/":
            for page in (desktop, phone):
                await page.goto(urljoin(page.url, entry), wait_until="domcontentloaded")
        self.ok("电脑与配对手机分别打开，匿名访问配对端口被拒绝")
        return desktop, phone

    async def offline(self, single=False):
        async def listing():
            nonce = secrets.token_hex(16)
            response = await self.api("offline/manifest", dict(id=self.key, nonce=nonce), True)
            manifest = json.loads(base64.b64decode(response["payload"], validate=True))
            check(response["signature"] and manifest["nonce"] == nonce and manifest["id"] == self.key,
                  "离线清单与请求不匹配")
            return manifest["files"]

        files = await listing()
        check(files and files == await listing(), "无变更时清单不一致")
        if single:
            check([row["path"] for row in files] == [self.entry.name], "单页离线清单必须仅包含选定文件")
        for row in files:
            data = await self.api("offline/file", dict(id=self.key, path=row["path"],
                                                       sha256=row["sha256"]), True)
            check(len(data) == row["size"] and hashlib.sha256(data).hexdigest() == row["sha256"],
                  "离线文件与清单不匹配")
        self.ok(f"逐个下载并校验 {len(files)} 个离线文件，重复同步无增量")
        changed = self.before + b"\n<!-- compatibility revision 2 -->\n"
        self.entry.write_bytes(changed)
        try:
            updated = await listing()
            delta = [row for row in updated if row not in files]
            check(len(updated) == len(files) and len(delta) == 1 and delta[0]["path"] == self.entry.name,
                  "单文件更新产生了不必要的增量")
            patch_data = await self.api("offline/file", dict(id=self.key, path=self.entry.name,
                                                            sha256=delta[0]["sha256"]), True)
            check(patch_data == changed, "增量更新内容不一致")
        finally:
            self.entry.write_bytes(self.before)
        check(await listing() == files, "回退后清单未恢复")
        self.ok("临时副本只改入口文件，增量仅下载这一项，回退后清单恢复")

    async def guest(self, path="/"):
        from playwright.async_api import expect

        meta = await self.api("visitor/preview", dict(id=self.key))
        password = secrets.token_urlsafe(16)
        row = (await self.api("visitor/create", dict(id=self.key, mode="direct", ip=LOCAL,
            preview=meta["preview"], ttl=300, password=password, limit=1,
            path=path, serviceConfirmed=True)))["item"]
        self.guest_id = row["id"]
        page = await self.page(row["url"], True)
        btn = page.get_by_role("button", name="打开项目")
        await page.locator("[name=password]").fill("wrong-demo")
        await btn.click()
        await expect(page.locator("#error")).to_contain_text("密码不正确")
        check((await self.api("visitor/list"))["items"][0]["count"] == 0, "错误密码占用了名额")
        await page.locator("[name=password]").fill(password)
        await btn.click()
        await page.wait_for_url(lambda url: not urlsplit(url).path.startswith("/_qitai"),
                                wait_until="domcontentloaded")
        check((await self.api("visitor/list"))["items"][0]["count"] == 1, "访客计数错误")
        self.ok("限时访客链接拒绝错误密码，正确授权后占用一个名额")
        return page

    async def detach(self):
        if self.finished:
            return
        check(self.key and self.guest_id, "未完成接入和访客验证")
        await self.close_pages()
        await self.api("visitor/revoke", dict(id=self.guest_id))
        check(not self.hub.visitors.live, "访客链接未撤销")
        await self.api("pin", dict(id=self.key, pin=False))
        await self.api("save", dict(id=self.key, shared=False))
        check(not (await self.api("state", phone=True))["items"] and not self.hub.grants,
              "取消共享后仍保留授权")
        await self.api("remove", dict(id=self.key))
        check(not self.hub.state["items"], "移除后仍有项目")
        if self.upstream:
            await self.wait_port(self.upstream, timeout=3)
        else:
            check(self.before == self.entry.read_bytes(), "移除时更改了项目入口")
        self.finished = True
        self.ok("撤销访客、取消置顶与共享、移除项目，原服务或静态入口仍在")

    async def close_pages(self):
        while self.pages:
            await self.pages.pop().close()


async def exercise(mod, cache, out):
    import server
    from playwright.async_api import async_playwright

    check(__debug__, "测试不能在优化模式下运行")
    os.environ["QITAI_TEST_RUN"] = "1"
    with tempfile.TemporaryDirectory(prefix="qitai-compat-") as temp, \
            patch.object(server, "addresses", return_value=[dict(ip=PHONE, label="测试")]):
        tmp = Path(temp).resolve()
        hub = server.Hub(data=tmp / ".state", port=unused_port())
        # No real interface discovery, multicast announcements, public tunnels or personal data.
        hub.discovery.bind = AsyncMock()
        await hub.start()
        try:
            async with aiohttp.ClientSession() as client, async_playwright() as engine:
                browser = await engine.chromium.launch(args=["--disable-background-networking"])
                case = Case(mod, cache, tmp, out, browser, hub, client)
                try:
                    await case.setup()
                    await mod.run(case)
                    await case.detach()
                    check(case.images, "用例缺少截图")
                finally:
                    await case.close_pages()
                    await browser.close()
                    result = dict(**receipt(mod), steps=case.steps, notes=case.notes,
                                  images=case.images, finished=case.finished)
                    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False), "utf-8")
        finally:
            await hub.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--local", action="store_true", help="仅准备或列出无需 Docker 的项目")
    parser.add_argument("--vm-kit", type=Path, help="仅在显式准备 Docker 时使用离线 Windows 测试环境")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--list", action="store_true")
    modes.add_argument("--prepare", action="store_true")
    modes.add_argument("--out", type=Path)
    args = parser.parse_args()
    if not args.list and not args.prepare and not (args.out and args.case):
        parser.error("选择 --list、--prepare 或 --case 项目 --out 输出目录")
    if args.vm_kit and not (args.case == "docker" and args.prepare):
        parser.error("--vm-kit 只能与 --prepare --case docker 一起使用")
    if args.local and args.case:
        parser.error("--local 不能与 --case 同用")
    failed = False
    for key in ([args.case] if args.case else CASES):
        if args.local and key == "docker":
            continue
        try:
            mod = recipe(key)
            print(key, mod.URL, mod.REVISION, mod.LICENSE, flush=True)
            if args.prepare:
                prepare(key, mod, args.vm_kit)
            elif args.out:
                cache = verified(key, mod)
                args.out.mkdir(exist_ok=True, parents=True)
                check(not any(args.out.iterdir()), "需要空的证据目录")
                asyncio.run(exercise(mod, cache, args.out))
        except Exception as exc:
            failed = True
            import traceback
            frame = traceback.extract_tb(exc.__traceback__)
            location = next((f for f in reversed(frame) if Path(f.filename).name.startswith("compat")), frame[-1])
            print("FAIL", key, Path(location.filename).name, location.lineno, type(exc).__name__,
                  clean(str(exc)).split("\n")[0][:280], flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
