"""Record a paired phone roaming between two private test endpoints.

Both addresses use the emulator's loopback alias, with distinct ports.
The fixture advertises two route roles; neither a real VPN nor a public
ingress is required. All pairing, identity proofs and UI actions are real.
"""
import argparse
import asyncio
import os
import copy
import json
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from aiohttp import web
from android_device import Emulator, ROOT
from android_run import HOST, Scenario, require, server
from releases import Releases, WEB_FILES, web_asset


# Script included only in the temporary signed test UI. It observes hit-tested
# buttons, library readiness and the offline banner. It never reports tokens,
# device preferences, project contents or message bodies.
OBSERVER = """
;(() => {
  function report(){
    const buttons={};
    for(const b of document.querySelectorAll("button[data-do],button[data-ib]")){
      const key=b.dataset.do || ('ib-'+b.dataset.ib);
      if(!["home","inbox","settings","open","ib-settings","ib-refresh","ib-save",
           "inbox-native","close","route-settings"].includes(key))continue;
      if(key==="open" && !b.matches(".project .open"))continue;
      if(["home","inbox","settings"].includes(key) && !b.closest(".mobile-nav"))continue;
      const rect=b.getBoundingClientRect(), x=rect.left+rect.width/2, y=rect.top+rect.height/2;
      if(!b.disabled && rect.width && rect.height && b.contains(document.elementFromPoint(x,y)))
        buttons[key]=[x/innerWidth,y/innerHeight];
    }
    const offline=!!state && state.disconnected==="offline";
    const online=!!state && !state.disconnected && state.items.length>0;
    const message=document.querySelector("dialog[open] .in-body")?.innerText.includes("外出时的简报") || false;
    fetch('/api/qa-route-view',{method:'POST',body:JSON.stringify({
      buttons,online,offline,message,ratio:innerHeight/innerWidth
    })}).catch(()=>{});
  }
  setInterval(report,400);
})();
"""


def fixture(work):
    # Activate a temporary publisher's observer through the ordinary UI update
    # path. Never edit the APK assets or the production release store.
    folder = work / "route-web"
    for name in WEB_FILES:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(web_asset(ROOT / "web", name))
    with (folder / "app.js").open("a", encoding="utf8") as script:
        script.write(OBSERVER)
    Releases(work / "data", folder).publish("双线路测试")
    if os.environ.get("QITAI_QA_RELEASE_APK") == "1":
        return ROOT/"dist/Qitai-Universal.apk"
    result = subprocess.run([sys.executable, "-B", ROOT / "android/build.py",
                             "--data-dir", work / "public", "--out", work / "demo.apk"],
                            capture_output=True, timeout=150)
    require(not result.returncode, "无法构建临时测试 APK，请检查 JDK、SDK 和源码。")
    return work / "demo.apk"


class Roaming(Scenario):
    def __init__(self, work):
        super().__init__(work)
        self.viewport = None
        # Share the original library, Inbox, signer, device grants, mobile
        # watcher and project listeners. Each manager checks its own Host and
        # signs its actual URL, so no production address checks are relaxed.
        self.remote = copy.copy(self.hub)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.remote.port = sock.getsockname()[1]
        require(self.remote.port not in (self.hub.port, self.hub.state["items"][0]["port"]),
                "临时线路端口冲突。")
        self.routes = [{"address": f"{HOST}:{manager.port}", "tail": bool(lane)}
                       for lane, manager in enumerate((self.hub, self.remote))]
        self.hub.routes = self.remote.routes = lambda ip: self.routes if ip == HOST else []
        self.mode = ["up", "other"]
        self.other = Releases(work / "other", ROOT / "web")
        self.other.latest_version()
        self.last_view = None
        self.accepted = [0, 0]
        self.proofs = [0, 0]
        self.pairs = 0
        self.unsafe = 0
        self.rejected = asyncio.Event()
        self.background = asyncio.Event()

    async def loopback(self, app, ip, port):
        require(ip == HOST, "测试实例只能在模拟器回环地址启动。")
        if port not in (self.hub.port, self.remote.port):
            return await self.bind(app, "127.0.0.1", port)
        lane = int(port == self.remote.port)

        @web.middleware
        async def observe(request, handler):
            require(request.remote == "127.0.0.1", "测试拒绝外部访问。")
            path = request.path
            if path == "/api/qa-route-view":
                self.view = await request.json()
                self.heartbeats += 1
                self.last_view = lane
                return web.Response(status=204)
            if lane == 1 and not self.proofs[lane] and (request.headers.get("X-Device") or path == "/api/pair"):
                self.unsafe += 1
            if self.mode[lane] in ("down", "cut"):
                if self.mode[lane] == "cut" and request.transport:
                    request.transport.close()
                return web.Response(status=503, headers={"Connection": "close"})
            if self.mode[lane] == "other":
                if path == "/api/mobile/probe":
                    nonce = (await request.json())["nonce"]
                    response = self.other.prove_identity(nonce, f"http://{HOST}:{port}")
                    self.rejected.set()
                    return web.json_response(response)
                return web.Response(status=403)
            response = await handler(request)
            if response.status == 200:
                if path == "/api/pair":
                    self.pairs += 1
                elif path == "/api/mobile/probe":
                    self.proofs[lane] += 1
                elif path == "/api/state":
                    self.accepted[lane] += 1
                elif path == "/api/inbox/sync" and lane == 1:
                    if any(m["source"] == "roaming" for m in json.loads(response.body)["items"]):
                        self.background.set()
            return response

        app.middlewares.append(observe)
        return await self.bind(app, "127.0.0.1", port)

    async def wait_lane(self, lane, before, timeout=32):
        start = time.monotonic()
        beats = self.heartbeats
        while time.monotonic() - start < timeout:
            if (self.heartbeats > beats and self.last_view == lane
                    and self.accepted[lane] > before and self.view.get("online")):
                print(f"线路 {lane + 1} 已授权，界面可用，耗时 {time.monotonic() - start:.1f} 秒。", flush=True)
                return
            await asyncio.sleep(.15)
        raise RuntimeError(f"线路 {lane + 1} 未在预期时间内接管。成功状态请求 {self.accepted}，"
                           f"签名探测 {self.proofs}，离线 {self.view.get('offline')}。")

    async def identity(self, d):
        d.mark("隔离原线路，拒绝另一台电脑的有效签名")
        self.mode[0] = "down"
        try:
            await asyncio.wait_for(self.rejected.wait(), timeout=26)
        except asyncio.TimeoutError as ex:
            raise RuntimeError("未观察到对备用地址的无凭据身份探测。") from ex
        await self.visible("inbox", state="offline")
        await asyncio.sleep(.7)
        require(not self.unsafe and self.last_view == 0, "错误身份收到了设备授权，或界面已错误切换。")
        print("不可用线路和陌生电脑均未被选中，陌生端未收到设备令牌。", flush=True)
        d.mark("原电脑远程线路恢复，自动切换后打开同一项目")
        before = self.accepted[1]
        self.mode[1] = "up"
        await self.wait_lane(1, before)
        require(self.proofs[1] > 0 and not self.unsafe, "授权访问备用地址之前没有先验证对应签名。")
        await self.tap_web(d, "home")
        await self.tap_web(d, "open")
        await d.check("记一次", "1")
        await d.shell("input keyevent 4")
        await self.visible("inbox")
        d.mark("回家后局域网恢复，两条线路均可用时自动回切")
        before = self.accepted[0]
        self.mode[0] = "up"
        await self.wait_lane(0, before)
        require(self.proofs[0] > 0, "未验证恢复的局域网地址。")

    async def choose(self, d, option, state="online"):
        buttons = await self.visible(state=state)
        if "settings" in buttons and "route-settings" not in buttons:
            await self.tap_web(d, "settings")
            buttons = await self.visible("close")
        if "route-settings" not in buttons and "close" in buttons:
            await d.shell("input swipe 450 1290 450 650 450")
            await asyncio.sleep(.7)
        await self.tap_web(d, "route-settings")
        await d.tap(f".*{option}.*")
        await asyncio.sleep(1)

    async def preferences(self, d):
        d.mark("两条线路都可用，在设置中改为远程优先")
        before = self.accepted[1]
        await self.choose(d, "远程优先")
        await self.wait_lane(1, before)
        d.mark("固定当前地址，断开远程线路，验证不会转往局域网")
        await self.choose(d, "仅当前地址")
        before = self.accepted[0]
        probes = self.proofs[0]
        self.mode[1] = "down"
        await self.visible(state="offline")
        await asyncio.sleep(1)
        require(self.last_view == 1 and self.accepted[0] == before and self.proofs[0] == probes,
                "固定地址期间仍然探测或切换到其他地址。")
        d.mark("离线设置中恢复自动选择，返回局域网")
        await self.choose(d, "局域网优先", state="offline")
        await self.wait_lane(0, before)
        self.mode[1] = "up"
        buttons = await self.visible(state="online")
        if "close" in buttons:
            await self.tap_web(d, "close")
        print("远程优先、仅当前地址、自动选择均按策略生效。", flush=True)

    async def notifications(self, d):
        d.mark("允许系统通知，退到桌面")
        if int(await asyncio.to_thread(d.command, "shell", "getprop ro.build.version.sdk")) >= 33:
            await d.shell(f"pm grant {d.package} android.permission.POST_NOTIFICATIONS")
        await self.tap_web(d, "inbox")
        await self.tap_web(d, "ib-settings")
        await self.tap_web(d, "inbox-native")
        await d.tap("允许系统通知")
        await d.tap("保存")
        await self.close_to_inbox(d)
        await d.shell("input keyevent 3")
        await asyncio.sleep(2)
        d.mark("局域网断开，在后台通过远程线路收取新消息")
        self.mode[0] = "cut"
        item = (await self.hub.inbox.publish("roaming", "路由测试",
                dict(title="测试简报", format="markdown", content="## 外出时的简报\n\n后台消息已收到。")))["item"]
        # Ask the OS to run the actual registered periodic job now instead of
        # waiting for the next scheduler window. Do not invoke app methods.
        await d.shell(f"cmd jobscheduler run -f {d.package} 87272")
        try:
            await asyncio.wait_for(self.background.wait(), timeout=22)
        except asyncio.TimeoutError as ex:
            raise RuntimeError("后台消息作业未在远程线路取得测试简报。") from ex
        d.mark("点开隐私通知，确认已读状态回传")
        await self.tap_notice(d)
        await self.visible("ib-save", state="message")
        deadline = time.monotonic() + 10
        while not (await self.hub.inbox.get(item["id"]))["read"]:
            require(time.monotonic() < deadline, "读状态未同步。")
            await asyncio.sleep(.25)
        require(self.last_view == 1, "通知点击后未使用已接管的线路。")
        require(self.pairs == 1 and len(self.hub.state["devices"]) == 1, "切换后配对发生变化。")
        print("后台真实消息作业已切到远程地址。通知点击、已读与原设备授权均已验证。", flush=True)

    async def exercise(self, d):
        require(d.owned(), "仅允许操作当前临时模拟器。")
        d.mark("在局域网配对，在线项目写入一条本机记录")
        await d.tap("确认配对")
        await d.tap("一致，确认配对",".*"+self.hub.mobile.releases.identity_fingerprint()+".*")
        await d.tap("立即启用","新版 v1 已下载",timeout=40)
        await self.wait_lane(0, 0, timeout=40)
        await self.tap_web(d, "open")
        await d.tap("记一次", "0")
        await d.check("1")
        await d.shell("input keyevent 4")
        await self.visible("inbox")
        await self.identity(d)
        await self.preferences(d)
        await self.notifications(d)
        await asyncio.sleep(2)

    async def run(self, d, out):
        remote_runner = None
        with patch.object(server, "bind", self.loopback):
            try:
                await self.online()
                remote_runner = await self.remote.manager(HOST)
                await self.wait_network(d)
                url = f"qitai-universal://pair?host={HOST}&port={self.hub.port}&code={self.hub.invite['token']}"
                d.command("shell", input_text=f'am start -a android.intent.action.VIEW -d "{url}" -p {d.package}\n')
                await d.check("确认配对", timeout=30)
                with d.recording(out, "routes"):
                    await self.exercise(d)
            finally:
                if remote_runner is not None:
                    await remote_runner.cleanup()
                await self.hub.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    require(not any(out.iterdir()), "请提供空的安卓测试输出目录。")
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    with tempfile.TemporaryDirectory(prefix="qitai-route-qa-") as scratch:
        work = Path(scratch)
        apk=fixture(work)
        d = Emulator(work,"cn.qitai.universal")
        with d.session():
            d.install(apk)
            asyncio.run(Roaming(work).run(d, out))
    print("PASS  路由与后台消息专项完成，临时 AVD 和配对数据已清理。", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(f"双线路测试失败，{exc}")
