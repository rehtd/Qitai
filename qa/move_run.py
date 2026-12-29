"""Migrate an actual paired and populated legacy installation into a fresh app on a throwaway AVD."""
import argparse
import asyncio
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from android_device import Emulator, ROOT, build
from android_run import HOST, Scenario, require
import server

PUBLIC = "cn.qitai.universal"


class Move(Scenario):
    async def run_move(self, d, out, public, helper):
        with patch.object(server, "bind", self.loopback):
            try:
                self.hub.mobile.universal = public
                await self.online()
                await self.wait_network(d)
                url = f"qitai://pair?host={HOST}&port={self.hub.port}&code={self.hub.invite['token']}"
                d.command("shell", input_text=f'am start -a android.intent.action.VIEW -d "{url}" -p {d.package}\n')
                await d.tap("确认配对", timeout=30)
                with d.recording(out, "move"):
                    d.mark("在原应用配对，创建使用记录和离线项目")
                    await self.exercise_project(d)
                    await self.offline()
                    d.mark("停止电脑服务，旧应用覆盖安装升级助手")
                    require(d.owned(), "模拟器标识不匹配")
                    result = await asyncio.to_thread(d.command, "install", "-r", str(helper), timeout=60)
                    require("Success" in result, "升级助手签名不兼容。")
                    await asyncio.to_thread(d.install, public)
                    await d.shell(f"am start -n {d.component}")
                    await d.tap("打开新栖台", timeout=26)
                    d.package = PUBLIC
                    d.mark("新应用发起迁移，两个应用分别确认")
                    await d.tap("从旧版迁移", timeout=24)
                    await d.tap("继续迁移")
                    d.package = build.PACKAGE
                    await d.tap("允许迁移", timeout=18)
                    d.package = PUBLIC
                    await d.tap("进入项目库", "迁移完成", timeout=45)
                    d.mark("离线冷启动，确认旧版项目和进度已复制")
                    await d.tap("离线打开 随手计数", "电脑未连接.*", timeout=35)
                    await d.tap("记一次", ".*项目 v2", "5")
                    await d.check("6")
                    await d.shell("input keyevent 4")
                    await self.online()
                    d.mark("原电脑恢复，无需重新配对，检查两份数据独立")
                    await d.check("电脑已连接.*", timeout=40)
                    require(len(self.hub.state["devices"]) == 1, "迁移不应产生二次配对。")
                    await d.shell(f"am force-stop {PUBLIC}; am start -n {PUBLIC}/{build.PACKAGE}.MainActivity")
                    await d.tap("打开 随手计数", timeout=35)
                    await d.check(".*项目 v2", "6")
                    await d.shell(f"am force-stop {PUBLIC}; am start -n {d.component}")
                    d.package = build.PACKAGE
                    await d.tap("暂用旧版", "已迁移至新栖台", timeout=20)
                    await d.tap("打开 随手计数", timeout=35)
                    await d.check(".*项目 v2", "5")
                    await asyncio.sleep(1)
            except Exception:
                if d.owned():
                    errors=d.command("logcat","-d","-s","AndroidRuntime:E")
                    print("\n".join(x for x in errors.splitlines() if "cn.qitai.hub." in x or "Exception" in x)[-1200:])
                raise
            finally:
                await self.hub.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out=parser.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    require(not any(out.iterdir()),"录屏目录必须为空。")
    with tempfile.TemporaryDirectory(prefix="qitai-move-") as tmp:
        work=Path(tmp).resolve()
        old,public,helper=[work/name for name in ("demo.apk","public.apk","upgrade.apk")]
        def make(data,target,*flags):
            subprocess.run([sys.executable,"-B",ROOT/"android/build.py","--data-dir",data,
                            "--out",target,*flags],check=True,timeout=120)
        make(work/"app",public)
        make(work/"data",old,"--legacy-test")
        make(work/"data",helper,"--legacy-migration",public)
        device=Emulator(work)
        with device.session():
            device.install(old)
            asyncio.run(Move(work).run_move(device,out,public,helper))
    print("PASS  旧包覆盖升级，跨应用迁移，离线进度、配对和原应用均保留。")


if __name__=="__main__":
    main()
