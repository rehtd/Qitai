"""Standalone HTML from simonw/tools. No local build or external Gist is needed."""
import hashlib
import json
from urllib.request import urlopen

from qa.compat import check

PROJECT = "JSON 字符串提取 · Simon 工具箱"
URL = "https://github.com/simonw/tools"
REVISION = "d1d2f4265983fe761bfacbbbd808e1bbb8b1fc47"
LICENSE = "Apache-2.0"
ENTRY = "json-string-extractor.html"
SHA256 = {
    ENTRY: "bc31add13c31a117b9ae304012a0e923760eab98657952fe4797703963e3bac1",
    "LICENSE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
}


def verify(name, data):
    check(hashlib.sha256(data).hexdigest() == SHA256[name], f"{name} 的 SHA-256 与上游固定版本不符")


def prepare(cache):
    for name in SHA256:
        url = f"https://raw.githubusercontent.com/simonw/tools/{REVISION}/{name}"
        with urlopen(url, timeout=45) as response:
            data = response.read(1024 * 1024)
        verify(name, data)
        (cache / name).write_bytes(data)


async def run(case):
    from playwright.async_api import expect

    for name in SHA256:
        verify(name, (case.cache / name).read_bytes())
    desktop, phone = await case.static(case.cache / ENTRY, spa=False)
    guest = await case.guest()

    async def extract(page, label, slug):
        field = page.locator("#jsonInput")
        await expect(field).to_have_value("")
        await field.fill("{")
        await expect(page.locator("#error")).to_be_visible()
        long = f"{label}的长段落 · A standalone HTML tool · <Qitai> & JSON"
        lines = f"{label}\n第二行"
        sample = {"ignore": "太短", "items": [{"body": long}, lines, False, 42]}
        await field.fill(json.dumps(sample, ensure_ascii=False))
        await expect(page.locator("#error")).to_be_hidden()
        await expect(page.locator(".string-path")).to_have_text(["items[0].body", "items[1]"])
        values = page.locator(".string-textarea")
        await expect(values.nth(0)).to_have_value(long)
        await expect(values.nth(1)).to_have_value(lines)
        status = await page.evaluate("async () => (await fetch('/unselected-note.txt')).status")
        check(status == 404, f"{label}未隔离同目录其他文件")
        case.ok(f"{label}单页输入纠错、嵌套字段筛选、换行与特殊字符保留，同目录未选文件不可访问")
        await case.shot(page, "tools-" + slug)

    await extract(desktop, "电脑", "desktop")
    await extract(phone, "配对手机", "phone")
    await extract(guest, "访客", "guest")
    case.note("只验证本地 JSON 处理。上游可选的 GitHub Gist 联网加载与系统剪贴板不在此项范围内。")
