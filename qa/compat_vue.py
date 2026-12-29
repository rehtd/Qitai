"""Vue 3 / Pinia. Test the published dashboard without running its development server."""
from pathlib import Path
import re
import shutil

from playwright.async_api import TimeoutError as PlaywrightTimeoutError, expect

from .compat_frontend import checkout

PROJECT = "专注与习惯 · tomatoClock"
URL = "https://github.com/pythontryer/tomatoClock"
REVISION = "f1c0e1535fc59bdb17161ccb7972409e33bd2e03"
LICENSE = "MIT"


def prepare(cache: Path):
    with checkout(cache, URL, REVISION) as (repo, _):
        # The upstream GitHub Pages build is already part of this commit.
        shutil.copytree(repo / "docs", cache / "dist")
        shutil.copyfile(repo / "LICENSE", cache / "LICENSE")


async def _task(page, title, estimate):
    tasks = page.locator(".tasks")
    await tasks.locator(".add input").first.fill(title)
    await tasks.locator(".est-add").fill(str(estimate))
    await tasks.locator(".add button").click()
    await expect(tasks.locator(".name")).to_have_text(title)
    await expect(tasks.locator(".est-text")).to_contain_text(f"0/{estimate}")


async def run(case):
    desktop, phone = await case.static(case.cache / "dist", spa=True)
    for page in (desktop, phone):
        await expect(page.locator(".time")).to_have_text("25:00")
        await expect(page.locator(".tasks .empty")).to_be_visible()
    case.ok("Vue 发布目录在电脑和配对手机上直接加载，初始任务列表为空")

    await _task(desktop, "整理读书笔记", 2)
    tasks = desktop.locator(".tasks")
    await tasks.locator(".estimate").click()
    await tasks.locator(".est-input").fill("3")
    await tasks.locator(".est-input").press("Enter")
    await expect(tasks.locator(".est-text")).to_contain_text("0/3")
    await tasks.locator(".bind").click()
    await expect(tasks.locator(".active-hint")).to_contain_text("整理读书笔记")
    case.ok("新增任务、修改预计番茄数并绑定到计时器")

    habit = desktop.locator(".habits")
    await habit.locator(".add input").first.fill("读书")
    await habit.locator(".add button[type=submit]").click()
    await habit.locator('[aria-label="重命名习惯"]').click()
    await habit.locator(".edit-input").fill("每日阅读 20 分钟")
    await habit.get_by_role("button", name="保存", exact=True).click()
    await expect(habit.locator(".hname")).to_have_text("每日阅读 20 分钟")
    await habit.locator(".list .check").click()
    await expect(habit.locator(".count")).to_contain_text("1/1")
    await expect(habit.locator(".check")).to_have_attribute("aria-pressed", "true")
    await case.shot(desktop, "vue-tasks")
    case.ok("新建并重命名每日习惯，打卡后计数变为 1/1")

    await desktop.locator(".intention input").fill("梳理第三章")
    await desktop.get_by_role("button", name="开始", exact=True).click()
    await expect(desktop.locator(".time")).to_have_text(re.compile(r"24:\d{2}"))
    await desktop.get_by_role("button", name="暂停", exact=True).click()
    await expect(desktop.get_by_role("button", name="开始", exact=True)).to_be_visible()
    await desktop.get_by_role("button", name="重置", exact=True).click()
    await expect(desktop.locator(".time")).to_have_text("25:00")
    await desktop.get_by_role("button", name="短休", exact=True).click()
    await expect(desktop.locator(".time")).to_have_text("05:00")
    await desktop.get_by_role("button", name="专注", exact=True).click()
    await expect(desktop.locator(".time")).to_have_text("25:00")
    case.ok("实际倒计时、暂停与重置，切换短休及专注时长")

    await desktop.locator(".bottom-nav a").filter(has_text="统计").click()
    await expect(desktop).to_have_url(re.compile(r"#/stats$"))
    await expect(desktop.locator(".stats")).to_contain_text("整理读书笔记")
    await desktop.locator(".stats input[type=number]").fill("15")
    await desktop.get_by_role("button", name="补记专注", exact=True).click()
    await expect(desktop.locator(".stats")).to_contain_text("15分")
    await desktop.reload()
    await expect(desktop.locator(".stats")).to_contain_text("15分")
    await expect(desktop.locator(".stats")).to_contain_text("整理读书笔记")
    await case.shot(desktop, "vue-stats")
    case.ok("统计页补记 15 分钟，刷新哈希路由后保留统计和任务")

    await phone.reload()
    await expect(phone.locator(".tasks .empty")).to_be_visible()
    await _task(phone, "手机专注练习", 1)
    await phone.locator(".tasks .list input[type=checkbox]").check()
    await phone.locator(".theme-toggle").click()
    await expect(phone.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    await phone.reload()
    await expect(phone.locator(".tasks .list input[type=checkbox]")).to_be_checked()
    await expect(phone.locator(".tasks .name")).to_have_text("手机专注练习")
    await expect(phone.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    await phone.locator(".tasks").scroll_into_view_if_needed()
    await case.shot(phone, "vue-phone")
    case.ok("手机单独创建并勾选任务，刷新后完成状态和深色主题保留")

    await desktop.locator(".bottom-nav a").filter(has_text="专注").click()
    await expect(tasks.locator(".name")).to_have_text("整理读书笔记")
    await expect(habit.locator(".check")).to_have_attribute("aria-pressed", "true")
    await expect(desktop.locator("html")).not_to_have_class(re.compile(r"\bdark\b"))
    # Exercise keyboard access because the upstream task row overflows at 390 px.
    remove = phone.get_by_role("button", name="删除任务")
    try:
        await remove.tap(timeout=1800)
        method = "触控"
    except PlaywrightTimeoutError:
        case.note("Vue 上游页面在 390 像素宽度下任务行溢出，删除按钮未能触控。单独验证键盘操作。")
        await remove.focus()
        await expect(remove).to_be_focused()
        await remove.press("Enter")
        method = "键盘"
    await expect(phone.locator(".tasks .empty")).to_be_visible()
    await desktop.reload()
    await expect(tasks.locator(".name")).to_have_text("整理读书笔记")
    case.ok(f"移动浏览器通过{method}删除任务未改变电脑任务、主题或习惯记录")

    guest = await case.guest()
    await expect(guest.locator(".tasks .empty")).to_be_visible()
    await expect(guest.locator(".habits .empty")).to_be_visible()
    await guest.get_by_role("button", name="长休", exact=True).click()
    await expect(guest.locator(".time")).to_have_text("15:00")
    await guest.reload()
    await expect(guest.locator(".tasks .empty")).to_be_visible()
    await expect(desktop.locator(".time")).to_have_text("25:00")
    await case.shot(guest, "vue-guest")
    case.ok("访客可独立切换长休，刷新后仍无作者的任务与习惯数据")
