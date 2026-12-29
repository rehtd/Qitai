"""Verify the release site without sending any traffic to GitHub."""
from pathlib import Path
import sys
import tempfile
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_site import build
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
            page.goto((Path(tmp) / "index.html").as_uri())
            for width in (320, 390, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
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
                page.locator('nav .pill').click()
                assert page.url.endswith('#get')
            downloads = page.locator('a[download]').evaluate_all("els=>els.map(el=>el.href)")
            base = "https://github.com/rehtd/Qitai/releases/download/v" + VERSION + "/"
            assert downloads == [base + name for name in (
                "Qitai-Setup-x64.exe", "Qitai-Windows-x64.zip", "Qitai-Universal.apk")]
            assert not errors, errors
            print("PASS public preview, local interactions, versioned downloads and five viewport sizes")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
