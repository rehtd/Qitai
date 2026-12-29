"""Official Memos release, launched on loopback with disposable SQLite storage."""
import hashlib
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import tarfile
from urllib.parse import urljoin
from urllib.request import urlopen
from zipfile import ZipFile

PROJECT = "Memos · 原生发行版"
URL = "https://github.com/usememos/memos"
REVISION = "09a874553a767d0b627c430b896809cf4cf8c3e6"
LICENSE = "MIT"
VERSION = "26.11.3"
# Published asset digests at https://github.com/usememos/memos/releases/expanded_assets/26.11.3
DIGESTS = {
    "windows_amd64.zip": "e888cedcaa5460f02f9c5c829ca39a7fdac38459a487360f0c0293bdd64150b1",
    "windows_arm64.zip": "51be390f6f8ea0a84ded265933156480ab8b410856063218ca336d92351531f0",
    "linux_amd64.tar.gz": "971f68a2ecd5ab97a42d058deec8b2e91a52eb43de7d3128b16b7b04fa5b5590",
    "linux_arm64.tar.gz": "96a31f7a22a30b2a1164b3242467fdc1c2f21b0342599b5337b91729a04793e1",
    "darwin_amd64.tar.gz": "086612418537586ee8cecab1f3c162a4c2d6c889b5b9fbfbc0ab780a060fb53d",
    "darwin_arm64.tar.gz": "bfb9a69d71b109bac9d5f4f5240dfe3610ddf35fff02f8fdcceceb0ddaf4d458",
}


def asset(cache):
    system, arch = platform.system().lower(), platform.machine().lower()
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(arch, arch)
    suffix = f"{system}_{arch}" + (".zip" if system == "windows" else ".tar.gz")
    if suffix not in DIGESTS:
        raise RuntimeError("该平台暂无锁定的 Memos 原生发行包")
    return cache / f"memos_{VERSION}_{suffix}", DIGESTS[suffix]


def verify(archive, expected):
    if (not archive.is_file() or archive.is_symlink() or archive.stat().st_size > 40 * 1024**2
            or hashlib.sha256(archive.read_bytes()).hexdigest() != expected):
        raise ValueError("Memos 发行包校验失败，请重新准备")


def prepare(cache: Path):
    archive, expected = asset(cache)
    with urlopen(f"{URL}/releases/download/{VERSION}/{archive.name}", timeout=90) as response:
        with archive.open("xb") as out:
            while chunk := response.read(1024**2):
                if out.tell() + len(chunk) > 40 * 1024**2:
                    raise ValueError("发行包超过预期大小")
                out.write(chunk)
    verify(archive, expected)


def binary(cache, tmp):
    archive, expected = asset(cache)
    verify(archive, expected)
    exe = tmp / ("memos.exe" if os.name == "nt" else "memos")
    # Only stream the verified executable to a fixed name. Never extract arbitrary paths.
    if archive.suffix == ".zip":
        with ZipFile(archive) as package, package.open(exe.name) as src, exe.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    else:
        with tarfile.open(archive, "r:gz") as package:
            member = package.getmember(exe.name)
            if not member.isfile():
                raise ValueError("发行包缺少常规可执行文件")
            with package.extractfile(member) as src, exe.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        exe.chmod(0o700)
    return exe

async def enter(page, username, password, *, initialize=False):
    from playwright.async_api import expect

    await page.locator("input[type=text]").fill(username)
    await page.locator("input[type=password]").fill(password)
    await page.locator("button[type=submit]").click()
    if initialize:
        await page.get_by_role("button", name=re.compile("^(Skip|跳过)$")).click()
    await expect(page.locator("[contenteditable=true]")).to_be_visible(timeout=15000)


async def exercise(case, port):
    """Run the same workflow on either transport using independent browser sessions."""
    from playwright.async_api import expect

    await case.wait_port(port, timeout=60)
    desktop, phone = await case.service(port)
    # Both origins enter the first-run page. Only the owner sets up the new library.
    username = "papercity"
    password = "Qa7-" + secrets.token_hex(16)
    await expect(desktop.locator("button[type=submit]")).to_have_text(re.compile("管理员|[Aa]dmin"))
    await enter(desktop, username, password, initialize=True)
    case.ok("在全新实例创建临时管理员，跳过引导进入笔记首页")
    title = "周末徒步计划"
    note = title + " #山野\n集合地点：山脚公交站\n随身携带水壶和地图"
    updated = "周六八点在南门集合"
    await desktop.get_by_role("textbox").fill(note)
    await desktop.get_by_role("button", name=re.compile("^(Save|保存)$")).click()
    await expect(desktop.locator("button[aria-label^='#山野']")).to_be_visible()
    case.ok("电脑新建带中文标签的私人笔记，标签索引出现")
    await phone.goto(urljoin(phone.url, "/"), wait_until="domcontentloaded")
    await expect(phone.locator("button[type=submit]")).to_have_text(re.compile("登录|Sign in"))
    await expect(phone.locator("body")).not_to_contain_text(title)
    await enter(phone, username, password)
    await expect(phone.locator("body")).to_contain_text(title)
    await phone.reload(wait_until="domcontentloaded")
    await expect(phone.locator("body")).to_contain_text(title)
    case.ok("配对手机需独立登录，刷新后会话和私人笔记仍在")
    await phone.get_by_role("button", name=re.compile("^(More|更多)$")).click()
    await phone.get_by_text(re.compile("^(Edit|编辑)$")).click()
    await expect(phone.locator("[contenteditable=true]")).to_have_count(2)
    editor = phone.locator("[contenteditable=true]").last
    await expect(editor).to_contain_text(title, timeout=15000)
    await editor.fill(note + "\n" + updated)
    await expect(editor).to_contain_text(updated)
    async with phone.expect_response("**/UpdateMemo") as update:
        await phone.get_by_role("button", name=re.compile("^(Update|更新)$")).click()
    if (await update.value).status != 200:
        raise RuntimeError("手机更新笔记失败")
    await expect(phone.locator("[contenteditable=true]")).to_have_count(1, timeout=15000)
    await expect(phone.locator("body")).to_contain_text(updated)
    await case.shot(phone, "mobile-note")
    await desktop.reload(wait_until="domcontentloaded")
    await expect(desktop.locator("body")).to_contain_text(updated)
    await desktop.locator("button[aria-label^='#山野']").click()
    await expect(desktop.locator("body")).to_contain_text(updated)
    case.ok("手机修改集合时间，电脑刷新后可通过标签找回修改结果")
    await case.shot(desktop, "desktop-tag")
    guest = await case.guest()
    await expect(guest.locator("button[type=submit]")).to_have_text(re.compile("登录|Sign in"))
    await expect(guest.locator("body")).not_to_contain_text(title)
    await case.shot(guest, "visitor-login")
    case.ok("体验链接通过授权后仍显示 Memos 登录页，没有沿用主人的登录状态")
    await case.detach()


async def run(case):
    exe = binary(case.cache, case.tmp)
    case.ok("核对官方原生发行包的 SHA-256，仅在临时目录解包")
    data, config = case.tmp / "notes", case.tmp / "config"
    data.mkdir()
    config.mkdir()
    port = case.port()
    argv = [str(exe), "--addr", "127.0.0.1", "--port", str(port), "--data", str(data),
            "--config-dir", str(config), "--config-apply", "off", "--driver", "sqlite"]
    async with case.process(argv, cwd=case.tmp):
        await exercise(case, port)
    case.ok("关闭独立的原生进程")
