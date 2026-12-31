"""Install the generic client against fresh, unrelated server identities on a temporary AVD."""
import argparse
import asyncio
import hashlib
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
from unittest.mock import patch

from aiohttp import web

from android_device import Emulator, ROOT, release_apk
from android_run import HOST, Scenario, require
from releases import Releases
import server

PACKAGE = "cn.qitai.universal"


class Universal(Scenario):
    challenge_nonces = None

    async def loopback(self, app, ip, port):
        if port == self.hub.port:
            @web.middleware
            async def challenge(request, handler):
                if request.path != "/api/mobile/identity" or self.challenge_nonces is None:
                    return await handler(request)
                data = await request.json()
                require(set(data) == {"nonce"} and not request.headers.get("X-Device"),
                        "身份验证不应发送配对码或旧设备凭据。")
                self.challenge_nonces.append(data["nonce"])
                proof = await handler(request)
                print(f"模拟换机收到第 {len(self.challenge_nonces)} 次身份校验请求，状态 {proof.status}。", flush=True)
                if len(self.challenge_nonces) != 1:
                    return proof
                require(proof.status == 200 and len(proof.body) > 32, "测试用电脑没有生成身份响应。")
                reply = web.StreamResponse(headers={"Content-Type": "application/json",
                                                    "Content-Length": str(len(proof.body))})
                reply.force_close()
                await reply.prepare(request)
                await reply.write(proof.body[:24])
                request.transport.close()
                return reply
            app.middlewares.append(challenge)
        return await super().loopback(app, ip, port)

    async def launch_invite(self, d):
        url = f"qitai-universal://pair?host={HOST}&port={self.hub.port}&code={self.hub.invite['token']}"
        await asyncio.to_thread(d.command, "shell", input_text=f'am start -a android.intent.action.VIEW -d "{url}" -p {PACKAGE}\n')
        await d.check("确认配对", timeout=30)

    async def run_generic(self, d, out, apk, old=False):
        with patch.object(server, "bind", self.loopback):
            try:
                self.hub.mobile.universal = apk
                await self.online()
                await self.wait_network(d)
                fingerprint = self.hub.mobile.releases.identity_fingerprint()
                await self.launch_invite(d)
                with d.recording(out, "universal"):
                    d.mark("首次连接，核对四组电脑指纹")
                    await d.tap("确认配对")
                    await d.tap("取消", "核对电脑指纹", ".*" + fingerprint + ".*")
                    require(not self.hub.state["devices"], "取消前就消耗了配对码。")
                    d.mark("取消后重试，只有确认一致才配对")
                    await d.tap("重新连接")
                    await d.tap("一致，确认配对", ".*" + fingerprint + ".*")
                    await self.exercise_project(d)
                    d.mark("同签名覆盖安装，重开已保存的计数")
                    await self.offline()
                    result = await asyncio.to_thread(d.command, "install", "-r", str(apk), timeout=60)
                    require("Success" in result, "无法覆盖安装统一客户端。")
                    await d.shell(f"am start -n {d.component}")
                    if old:
                        # A paired release with an existing choice keeps it. Only
                        # early clients lack uiSource and need the migration prompt.
                        view = await d.check("启用动态更新？|离线打开 随手计数", timeout=35)
                        if view == "启用动态更新？":
                            d.mark("未选过来源的旧版，核对电脑指纹后启用")
                            await d.tap("信任并启用", "启用动态更新？", ".*" + fingerprint + ".*")
                        else:
                            d.mark("已选择的更新来源保留，无需重复确认")
                    await d.tap("离线打开 随手计数", "电脑未连接.*", timeout=35)
                    await d.check(".*项目 v2", "5")
                    await d.shell("input keyevent 4")
                    # Switch before reconnecting. On API 36.1 the virtual WLAN
                    # can retain stale loopback connections after server restarts.
                    require(d.owned(), "只能切换本次创建的临时模拟器网络。")
                    d.mark("从虚拟 Wi-Fi 切换到模拟蜂窝网络，恢复原配对并核对电脑身份与授权")
                    await d.shell("svc wifi disable")
                    await self.online()
                    await d.tap("设置", "电脑已连接.*", timeout=30)
                    await d.tap("连接诊断.*")
                    await d.tap("关闭", "电脑已连接", ".*电脑签名和设备授权均已通过.*")
                    d.mark("验证原生安装包版本检查")
                    await d.tap("应用更新 · .*")
                    await d.tap("检查 APK 更新")
                    await d.tap("关闭", "当前更新来源暂无更高版本。")
                    await d.shell("input keyevent 4")
                    d.mark("电脑仅发布动态界面 v2，手机在线接收并验证")
                    await self.publish()
                    await d.tap("立即启用", "新版 v2 已下载", timeout=45)
                    for _ in range(160):
                        if self.heartbeats and any(row[0] == 2 for row in self.hub.mobile.versions.values()):
                            break
                        await asyncio.sleep(.2)
                    require(self.heartbeats and any(row[0] == 2 for row in self.hub.mobile.versions.values()),
                            "没有收到签名页面的心跳和启用回执。")
                    require(any(client[0] == "unified" for client in self.hub.mobile.clients.values()),"新版原生回执缺失。")
                    d.mark("回退到内置界面，项目、配对和进度不变")
                    await d.tap("设置", timeout=25)
                    await d.tap("应用更新 · .*")
                    await d.tap("回退版本")
                    await d.tap("回退")
                    await d.tap("打开 随手计数", timeout=26)
                    await d.check(".*项目 v2", "5")
                    await d.shell("input keyevent 4")
                    for _ in range(60):
                        if any(row[0] == 0 for row in self.hub.mobile.versions.values()):
                            break
                        await asyncio.sleep(.2)
                    require(any(row[0] == 0 for row in self.hub.mobile.versions.values()),
                            "未收到回退到内置界面的回执。")
                    d.mark("模拟电脑不返回项目地址，自动使用已下载副本")
                    pending, release = asyncio.Event(), asyncio.Event()
                    original = self.hub.open

                    async def delayed(*args):
                        pending.set()
                        await asyncio.wait_for(release.wait(), timeout=20)
                        return await original(*args)

                    with patch.object(self.hub, "open", delayed):
                        try:
                            await d.tap("打开 随手计数", timeout=20)
                            await asyncio.wait_for(pending.wait(), timeout=6)
                            await d.check("离线 · 随手计数", ".*项目 v2", "5", timeout=11)
                        finally:
                            release.set()
                    await d.shell("input keyevent 4")
                    d.mark("手机项目菜单有访客入口，未授权时说明如何授权")
                    await d.tap("随手计数 的操作", timeout=25)
                    await d.tap("分享体验链接.*")
                    await d.check(".*授权手机.*")
                    await d.tap("关闭")
                    d.mark("从手机项目菜单预览发布范围，返回时无须启动直传")
                    await d.tap("随手计数 的操作", timeout=25)
                    await d.tap("分享项目.*")
                    try:
                        await d.check("核对发送范围", timeout=5)
                    except RuntimeError:
                        await d.tap("分享选中项目")
                    await d.check("核对发送范围", "可导入项目库 · 2 个资源.*")
                    await d.tap("查看全部文件")
                    await d.tap("返回", "index.html", "counter.css")
                    await d.shell("input keyevent 4")
                    await d.check("打开 随手计数")
                    d.mark("换成另一台电脑，截断首次响应，重试后仍拒绝身份不符的配对")
                    await self.wait_network(d)
                    self.challenge_nonces = []
                    self.hub.mobile.releases = Releases(self.work / "other", ROOT / "web")
                    self.hub.invite = dict(code="01234567", token=secrets.token_urlsafe(20),
                                           attempts=8, expires=2**31-1)
                    await self.launch_invite(d)
                    await d.tap("确认配对")
                    await d.check(".*身份与原配对不符.*", timeout=22)
                    require(len(self.challenge_nonces) == len(set(self.challenge_nonces)) == 2,
                            "中断后应只重试一次，并使用新的验证请求。")
                    require(len(self.hub.state["devices"]) == 1 and self.hub.invite["attempts"] == 8,
                            "向其他实例发送了配对码。")
                    await asyncio.sleep(1)
            finally:
                await self.hub.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--candidate", type=Path, help="verified universal APK, separate from the live download")
    parser.add_argument("--previous-apk", type=Path, help="old APK to upgrade from with --candidate")
    args = parser.parse_args()
    if args.previous_apk and not args.candidate:
        parser.error("--previous-apk requires --candidate")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "请提供空的安卓测试输出目录。")
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    with tempfile.TemporaryDirectory(prefix="qitai-android-qa-") as scratch:
        work = Path(scratch).resolve()
        if args.candidate:
            from android.build import recipient_digest
            apk = args.candidate.resolve(strict=True)
            signer = recipient_digest(apk)
            if args.previous_apk and recipient_digest(args.previous_apk) != signer:
                parser.error("Previous APK and candidate must have the same signer")
        elif os.environ.get("QITAI_QA_RELEASE_APK") == "1":
            apk = release_apk()
        else:
            apk = work / "universal.apk"
            subprocess.run([sys.executable, "-B", ROOT / "android/build.py", "--universal",
                            "--data-dir", work / "test-signing", "--out", apk], check=True, timeout=120)
        print("栖台 APK SHA256", hashlib.sha256(apk.read_bytes()).hexdigest(), flush=True)
        previous = os.environ.get("QITAI_QA_PREVIOUS_APK")
        if args.candidate:
            initial = args.previous_apk.resolve(strict=True) if args.previous_apk else apk
        else:
            initial = Path(previous).resolve() if previous and os.environ.get("QITAI_QA_RELEASE_APK") == "1" else apk
        if initial != apk:
            print("先安装上一个通用版，验证跨版本升级", hashlib.sha256(initial.read_bytes()).hexdigest(), flush=True)
        device = Emulator(work, PACKAGE)
        with device.session():
            device.install(initial)
            asyncio.run(Universal(work).run_generic(device, out, apk, initial != apk))
    print("PASS  统一客户端身份、配对、离线冷启动、增量同步、覆盖安装、动态更新和回退、换机保护。")


if __name__ == "__main__":
    main()
