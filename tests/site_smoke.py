"""Verify the release site without sending any traffic to GitHub."""
from pathlib import Path
import sys
import tempfile
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_site import build, PUBLIC_VERSION
from tools.check_version import VERSION


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        build(tmp)
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("request", lambda req: errors.append("external") if req.url.startswith("http") else None)
            url = (Path(tmp) / "index.html").as_uri()
            page.goto(url + '#video')
            assert page.evaluate("promo.playsInline && promo.paused && !promo.autoplay && promo.preload==='none'")
            expect(page.locator('#play')).to_be_visible()
            page.locator('#chapters').press('Enter')
            expect(page.locator('#timeline button')).to_have_count(10)
            assert page.locator('#timeline button').evaluate_all(
                "els=>els.map(el=>Number(el.dataset.at))") == [0, 18, 31, 39, 47, 62, 70, 78, 92, 102]
            page.click('#chapters')
            expect(page.locator('#timeline')).to_be_hidden()
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                page.reload()
                expected = '720p' if width <= 850 else '1080p'
                expect(page.locator('#quality')).to_have_value(expected)
                box = page.locator('#promo').bounding_box()
                assert box['x'] >= 0 and box['x'] + box['width'] <= width + 1
                assert abs(box['height'] - box['width'] * 9 / 16) < 1
                for option in ('720p', '1080p'):
                    page.select_option('#quality', option)
                    assert page.evaluate("promo.src===save.href && save.hasAttribute('download')")
                    assert page.locator('#save').get_attribute('href').endswith('-' + option + '.mp4')
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
                page.click('a[href="#try"]')
                assert page.url.endswith('#try')
                page.click('[data-demo=count]')
                page.click('#alt')
                page.click('#act')
                expect(page.locator('#value')).to_have_text('1')
                page.click('[data-demo=word]')
                page.click('#act')
                expect(page.locator('#value')).to_have_text('港湾')
                page.click('#act')
                page.click('[data-demo=timer]')
                page.click('#act')
                expect(page.locator('#act')).to_have_text('暂停')
                page.click('#alt')
                for parent in ("nav", "#get", "footer"):
                    link = page.locator(parent + ' a[href="https://feedback.rehtd.top/"]')
                    expect(link).to_be_visible()
                    assert "noreferrer" in link.get_attribute("rel").split()
                page.locator('nav .pill').click()
                assert page.url.endswith('#get')
            downloads = page.locator('#get a[download]').evaluate_all("els=>els.map(el=>el.href)")
            assert tuple(map(int, PUBLIC_VERSION.split("."))) <= tuple(map(int, VERSION.split(".")))
            marker = page.locator("a.edition")
            assert marker.get_attribute("href") == "https://github.com/rehtd/Qitai/releases/tag/v" + PUBLIC_VERSION
            expect(marker).to_contain_text("V" + PUBLIC_VERSION)
            expect(page.locator("#get")).to_contain_text("V" + PUBLIC_VERSION)
            base = "https://github.com/rehtd/Qitai/releases/download/v" + PUBLIC_VERSION + "/"
            assert downloads == [base + name for name in (
                "Qitai-Setup-x64.exe", "Qitai-Windows-x64.zip", "Qitai-Universal.apk")]
            page.dispatch_event('#promo', 'error')
            expect(page.locator('#play-error')).to_be_visible()
            assert page.locator('#promo').evaluate('v=>v.controls')
            assert not errors, errors
            print("PASS video layout and controls, local interactions, versioned downloads and five viewport sizes")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
