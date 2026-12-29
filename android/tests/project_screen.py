"""Opt-in, disposable AVD checks for the Android project surface and scoped downloads."""
import asyncio
import base64
import hashlib
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "qa")]
from universal_run import Universal, Emulator, PACKAGE, require, server

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
TEXT = b"downloaded from a local project\n" * 5000
SITE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>下载测试</title>
<style>button,a{display:block;margin:14px;padding:10px;font:16px sans-serif}</style>
<button onclick="this.innerText='未保存的进度'">修改进度</button>
<button onclick="image()">生成图片</button>
<a href="sample.txt" download="qa-notes.txt">保存文本</a>
<a href="sample.txt" download="invalid.apk">不支持的格式</a>
<script>
function image() {
  const bytes = Uint8Array.from(atob('PAYLOAD'), x=>x.charCodeAt(0));
  const url=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
  const a=document.createElement('a'); a.href=url; a.download='qa-image.png';
  a.click(); URL.revokeObjectURL(url);
}
</script>""".replace("PAYLOAD", PNG)


def save_picker(d):
    require(d.owned(), "只能在临时 AVD 上与系统文件选择器交互。")
    deadline = time.monotonic()+16
    while time.monotonic()<deadline:
        dump = d.command("shell", "uiautomator dump /sdcard/ui.xml >/dev/null && cat /sdcard/ui.xml || true")
        if "<?xml" not in dump:
            continue
        for node in ElementTree.fromstring(dump[dump.index("<?xml"):]).iter("node"):
            if (node.get("package","").endswith(".documentsui") and node.get("text","").lower() in ("保存","save")
                    and node.get("enabled") == "true"):
                left, top, right, bottom = map(int, re.findall(r"\d+", node.get("bounds")))
                d.command("shell", f"input tap {(left+right)//2} {(top+bottom)//2}")
                return
        time.sleep(.3)
    raise RuntimeError("系统选择器未显示保存按钮。")


async def exercise(s, d, apk):
    (s.site / "index.html").write_text(SITE,encoding="utf-8")
    (s.site / "sample.txt").write_bytes(TEXT)
    with patch.object(server, "bind", s.loopback):
        try:
            s.hub.mobile.universal = apk
            await s.online()
            await s.wait_network(d)
            await d.shell(f"am start -n {d.component}")
            await d.tap("连接我的电脑")
            await d.check("查找局域网电脑")
            await s.launch_invite(d)
            await d.tap("确认配对")
            await d.tap("一致，确认配对","核对电脑指纹")
            await d.tap("打开 随手计数",timeout=40)
            await d.tap("修改进度")
            await d.tap("横屏")
            await d.tap("全屏","竖屏","未保存的进度")
            await d.shell("input keyevent 4")
            await d.tap("竖屏","未保存的进度")
            await d.check("横屏","未保存的进度")
            print("PASS 首次配对、横竖屏、全屏退出与未保存内容保留",flush=True)
            await d.tap("生成图片")
            await d.tap("取消","保存到手机？")
            await d.check("未保存的进度")
            for title, name, data in [("生成图片","qa-image.png",base64.b64decode(PNG)),
                                      ("保存文本","qa-notes.txt",TEXT)]:
                await d.tap(title)
                await d.tap("继续保存","保存到手机？")
                await asyncio.to_thread(save_picker,d)
                await d.check("未保存的进度")
                digest = await asyncio.to_thread(d.command,"shell",f"sha256sum /sdcard/Download/{name}")
                require(digest.startswith(hashlib.sha256(data).hexdigest()), "保存后的文件校验失败。")
                print("PASS",name,len(data),flush=True)
            await d.tap("不支持的格式")
            await asyncio.sleep(.7)
            await d.check("未保存的进度")
            require("invalid.apk" not in d.command("shell","ls /sdcard/Download"), "格式过滤失败。")
            print("PASS 未授权类型未自动保存",flush=True)
        finally:
            await s.hub.close()


def main():
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK,signal.default_int_handler)
    with tempfile.TemporaryDirectory(prefix="qitai-project-screen-") as scratch:
        work=Path(scratch).resolve()
        apk=work / "test.apk"
        subprocess.run([sys.executable,"-B",ROOT/"android/build.py","--universal",
                        "--data-dir",work/"sign","--out",apk],check=True,timeout=120)
        device=Emulator(work,PACKAGE)
        with device.session():
            device.install(apk)
            asyncio.run(exercise(Universal(work),device,apk))


if __name__ == "__main__":
    main()
