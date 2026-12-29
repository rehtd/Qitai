"""React 18 / React Router / IndexedDB. Exercise drawDB as a static SPA."""
import json
from pathlib import Path
import re
import shutil
from zipfile import ZipFile

from playwright.async_api import expect

from .compat_frontend import build_vite, checkout

PROJECT = "drawDB · 数据库设计"
URL = "https://github.com/drawdb-io/drawdb"
REVISION = "b40e1bd4f268c31a53cc4950e30efbab3340f900"
LICENSE = "AGPL-3.0"


def prepare(cache: Path):
    with checkout(cache, URL, REVISION) as (repo, env):
        build_vite(repo, env)
        shutil.copytree(repo / "dist", cache / "dist")
        shutil.copyfile(repo / "LICENSE", cache / "LICENSE")


async def _new(page):
    await page.locator('a[href="/editor"]:visible').first.click()
    await page.get_by_text("SQLite", exact=True).first.click()
    await page.get_by_text("继续", exact=True).first.click()
    await page.get_by_text("Blank canvas", exact=True).first.click()
    await page.get_by_text("创建", exact=True).first.click()
    await expect(page.get_by_text("表 (0)", exact=True)).to_be_visible()


async def _table(page, name):
    await page.get_by_text("添加表", exact=True).first.click()
    await page.get_by_text(re.compile(r"^table_[\w-]+$")).first.click()
    inputs = page.locator('input[placeholder="名称"]')
    await inputs.first.fill(name)
    await inputs.first.press("Tab")
    await expect(page.get_by_text(name, exact=True).first).to_be_visible()
    await expect(page).to_have_url(re.compile(r"/editor/diagrams/[\da-f-]{36}$"))


async def _save(page, name, column=""):
    # The label alone could still describe the previous autosave. Check the committed
    # row via a read-only transaction before reloading the current browser URL.
    await page.wait_for_function("""([name, column]) => new Promise((resolve, reject) => {
        const open = indexedDB.open("drawDB");
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
            const db = open.result;
            const req = db.transaction("diagrams", "readonly").objectStore("diagrams").getAll();
            req.onerror = () => reject(req.error);
            req.onsuccess = () => resolve(req.result.some(row =>
                location.pathname.endsWith("/" + row.diagramId)
                && row.tables.some(t => t.name === name &&
                    (!column || t.fields.some(f => f.name === column && f.type === "TEXT")))));
            db.close();
        };
    })""", arg=[name, column], polling=180)
    address = page.url
    response = await page.reload(wait_until="domcontentloaded")
    assert response and response.status == 200 and response.headers["content-type"].startswith("text/html")
    await expect(page).to_have_url(address)
    await expect(page.get_by_text(name, exact=True).first).to_be_visible()


async def run(case):
    desktop, phone = await case.static(case.cache / "dist", spa=True)
    for page in (desktop, phone):
        await expect(page.locator('a[href="/editor"]:visible').first).to_be_visible()
        # drawDB can use the bundled defaults when its optional config.js is unavailable.
        assert await page.evaluate("async () => (await fetch('/config.js')).status") == 404
    case.ok("接入 React 发布目录，配置脚本按敏感文件策略隔离，保留应用默认配置")

    case.note("drawDB 可选配置脚本和首页 SQL Server 图标命中静态资源保护规则。外部图标、星标、推文和访问统计在离线测试中不可用。")
    await _new(desktop)
    await _table(desktop, "book_reviews")
    await desktop.get_by_text("添加列", exact=True).first.click()
    column = desktop.locator('input[placeholder="名称"]').last
    await column.fill("author_name")
    await column.press("Tab")
    await desktop.get_by_text("类型", exact=True).first.click()
    await desktop.get_by_text("TEXT", exact=True).first.click()
    await expect(desktop.get_by_text("author_name", exact=True)).to_be_visible()
    await expect(desktop.get_by_text(re.compile(r"^TEXT\(")).first).to_be_visible()
    case.ok("新建 SQLite 空白图、添加并重命名表，新增 TEXT 列")
    await _save(desktop, "book_reviews", "author_name")
    await expect(desktop.get_by_text("author_name", exact=True)).to_be_visible()
    await expect(desktop.get_by_text(re.compile(r"^TEXT\(")).first).to_be_visible()
    await case.shot(desktop, "react-diagram")
    case.ok("核对 IndexedDB 已提交的表和字段，刷新多级 SPA 路由后原图恢复")

    await desktop.get_by_text("设置", exact=True).first.hover()
    async with desktop.expect_download() as saved:
        await desktop.get_by_text("导出保存的数据", exact=True).click()
    download = await saved.value
    archive = case.tmp / "drawdb-export.zip"
    await download.save_as(archive)
    with ZipFile(archive) as bundle:
        diagram, = [item for item in bundle.namelist() if item.startswith("diagrams/") and item.endswith(".json")]
        table, = json.loads(bundle.read(diagram))["tables"]
    assert table["name"] == "book_reviews"
    assert any(f["name"] == "author_name" and f["type"] == "TEXT" for f in table["fields"]), "导出丢失 TEXT 列"
    case.ok("通过设置导出 ZIP 备份，核对 JSON 里的表名和字段类型")
    case.note("探索时选完列类型立即按 Ctrl+S 并刷新，曾出现类型为空的情况。本次等待画布和自动保存完成后复核 ZIP。")

    await _new(phone)
    await _table(phone, "mobile_notes")
    await _save(phone, "mobile_notes")
    await expect(phone.get_by_text("book_reviews", exact=True)).to_have_count(0)
    await case.shot(phone, "react-phone")
    case.note("390 像素移动视口下，drawDB 侧栏占据大部分画面。宽屏更适合编辑完整关系图。")
    case.ok("配对手机独立创建表并刷新，未混入电脑端图表")

    guest = await case.guest()
    await _new(guest)
    await _table(guest, "guest_tasks")
    await _save(guest, "guest_tasks")
    await expect(guest.get_by_text("mobile_notes", exact=True)).to_have_count(0)
    await expect(guest.get_by_text("book_reviews", exact=True)).to_have_count(0)
    await case.shot(guest, "react-guest")
    await desktop.reload()
    await expect(desktop.get_by_text("author_name", exact=True)).to_be_visible()
    await expect(desktop.get_by_text("guest_tasks", exact=True)).to_have_count(0)
    case.ok("密码访客可独立保存及刷新设计，电脑端原表与字段保持不变")
