"""Repeatable real-APK test. Start with python -B qa/android_run.py --out <empty-directory>."""
import argparse
import json
import asyncio
import os
from pathlib import Path
import secrets
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from xml.etree import ElementTree

from aiohttp import web
from android_device import Emulator, ROOT, release_apk, build
import server
from releases import WEB_FILES, web_asset

HOST = "10.0.2.2"  # Android Emulator maps this address to the host loopback interface.
TITLE = "随手计数"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def project(site, version):
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text(f"""<!doctype html><html lang="zh-CN">
<meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>{TITLE}</title><link href="counter.css" rel=stylesheet>
<header>日常工具 <span>项目 v{version}</span></header>
<h1>{TITLE}</h1><p>一小步，累积每一天。</p>
<main><h3>本周目标 · {version*10} 次</h3><div id=n></div>
<button onclick="update(1)">记一次</button></main>
<footer>已自动保存在本机</footer>
<script>function update(k) {{
const count=Number(localStorage.getItem("total")||0)+k;
localStorage.setItem("total",count);
document.getElementById("n").textContent=count;
}}update(0)</script>""", "utf-8")
    if version == 1:
        (site / "counter.css").write_text("""
body{margin:0;padding:30px 7vw;background:#e8f6ee;color:#143531;font-family:sans-serif}
header{font-size:14px;font-weight:bold;color:#0b705d}
header span{float:right;background:#d1ede1;border-radius:22px;padding:6px 15px}
h1{font-size:36px;margin:50px 0 2px}
p,footer{font-size:16px;color:#56736c;margin:5px 0 0}
main{margin-top:30px;background:#fff;border-radius:23px;text-align:center;padding:28px 24px}
h3{font-size:17px;color:#24735f;margin:0}
#n{font-size:102px;font-weight:bold;line-height:145px}
button{width:100%;background:#057762;color:white;font-size:21px;font-weight:bold;border:0;
border-radius:14px;padding:20px 0;margin-top:35px}
button:active{background:#005548}
footer{text-align:center;margin-top:22px;font-size:13px}""", "utf-8")


# This is appended ONLY to the temporary, signed v2 fixture. It records short-lived
# disconnect messages between accessibility dumps, without reading credentials or
# invoking any product actions. A final heartbeat reports even a recovered failure.
PROBE = """
;(() => {
  let clicked=0, saveClicks=0, lost=false, checking=false;
  function report(){
    const buttons={};
    for(const b of document.querySelectorAll("button[data-do],button[data-ib]")){
      const key=b.dataset.do || ('ib-'+b.dataset.ib);
      if(!["downloads","download-menu","open-copy","sync-copy","remove-copy","yes-remove-copy","home","open",
          "inbox","ib-save","ib-open","ib-refresh","ib-settings","inbox-native","close"].includes(key))continue;
      if(key==="open" && !b.matches(".project .open"))continue;
      if((key==="home" || key==="downloads" || key==="inbox") && !b.closest(".mobile-nav"))continue;
      const rect=b.getBoundingClientRect(), x=rect.left+rect.width/2, y=rect.top+rect.height/2;
      if(!b.disabled && rect.width && rect.height && b.contains(document.elementFromPoint(x,y))){
        buttons[key]=[x/innerWidth,y/innerHeight];
      }
    }
    const idle=!document.querySelector(".project progress") && !document.querySelector(".project .bad");
    const connected=document.querySelector(".download-status")?.innerText.includes("电脑已连接") || false;
    checking ||= document.querySelector(".download-status")?.innerText.includes("正在复查") || false;
    const empty=document.querySelector(".empty")?.innerText.includes("还没有离线项目") || false;
    const brief=document.querySelector("dialog[open] .in-body")?.innerText.includes("已完成六次记录") || false;
    const starred=brief && !!document.querySelector('dialog[open] [data-ib="save"][aria-pressed="true"]');
    fetch('/api/qa-observe', {method:'POST',body:JSON.stringify({clicked,saveClicks,lost,checking,buttons,connected,settled:idle&&connected,empty,brief,starred,ratio:innerHeight/innerWidth})}).catch(()=>{});
  }
  document.addEventListener('click',event=>{
    if(event.target.closest('[data-do="sync-copy"]')){clicked++;report()}
    if(event.isTrusted&&event.target.closest('[data-ib="save"]')){saveClicks++;report()}
  },true);
  new MutationObserver(()=>{
    if(clicked && /电脑未连接|需要重新配对|电脑暂时无法连接|更新失败/.test(document.querySelector('#shell').textContent)){
      lost=true;report();
    }
  }).observe(document.body,{subtree:true,childList:true,characterData:true});
  setInterval(report,450);
})();
"""


def test_ports():
    with socket.socket() as first, socket.socket() as second:
        first.bind(("127.0.0.1", 0))
        second.bind(("127.0.0.1", 0))
        return first.getsockname()[1], second.getsockname()[1]


class Scenario:
    def __init__(self, work):
        self.work = work
        self.site = work / "counter"
        project(self.site, 1)
        port, project_port = test_ports()
        self.hub = hub = server.Hub(data=work / "data", port=port)
        hub.mobile.apk = work / "demo.apk"
        item = hub.lib.build(dict(kind="static", name=TITLE, pin=True, shared=True,
                                   path=str(self.site), group="日常工具", icon="chart"), True)
        item["port"] = project_port
        hub.lib.replace(item)
        hub.state["address"] = HOST
        hub.invite = dict(code=f"{secrets.randbelow(10**8):08}", token=secrets.token_urlsafe(20),
                          attempts=8, expires=int(time.time()) + 900)
        self.files = []
        self.manifests = 0
        self.manifest_cuts = 0
        self.manifest_recovered = False
        self.cut_nonce = None
        self.clicks = self.heartbeats = 0
        self.drop_states = 0
        self.lost = False
        self.view = {}
        self.interrupted = self.recovered = 0.0
        self.bind = server.bind
        self.isolated = False
        self.blocked_requests = 0
        self.notice_sync = asyncio.Event()
        self.saved_sync = asyncio.Event()

    async def loopback(self, app, ip, port):
        require(ip == HOST, "拒绝为演示实例开启其他地址。")
        if port == self.hub.port:
            @web.middleware
            async def monitor(request, handler):
                if request.path == "/api/qa-observe":
                    data = await request.json()
                    self.clicks = max(self.clicks, data["clicked"])
                    self.lost |= bool(data["lost"])
                    self.view = data
                    self.heartbeats += 1
                    return web.Response(status=204)
                if self.isolated:
                    self.blocked_requests += 1
                    request.transport.close()
                    return web.Response(status=503)
                if request.path == "/api/state" and self.drop_states and self.clicks:
                    if not self.interrupted:
                        self.interrupted = time.monotonic()
                    self.drop_states -= 1
                    # Drop the original poll and its first retry. Native transfers stay online.
                    request.transport.close()
                    return web.Response(status=503)
                if request.path == "/api/pair":
                    print("已收到临时模拟器的配对请求。", flush=True)
                res = await handler(request)
                if request.path == "/api/pair":
                    print(f"配对请求返回 HTTP {res.status}。", flush=True)
                if res.status == 200:
                    if request.path == "/api/inbox/sync" and b"qa-daily" in (res.body or b""):
                        self.notice_sync.set()
                        if any(m.get("saved") and m.get("source") == "qa-daily"
                               for m in json.loads(res.body)["items"]):
                            self.saved_sync.set()
                    if request.path == "/api/state" and self.interrupted and not self.recovered:
                        self.recovered = time.monotonic()
                    if request.path == "/api/offline/manifest":
                        nonce = (await request.json())["nonce"]
                        if self.manifest_cuts and (not self.cut_nonce or nonce == self.cut_nonce):
                            self.manifest_cuts -= 1
                            self.cut_nonce = nonce
                            data = res.body
                            require(data and len(data) > 32, "清单不完整，无法注入传输中断。")
                            cut = web.StreamResponse(headers={"Content-Type": "application/json",
                                                              "Content-Length": str(len(data))})
                            cut.force_close()
                            await cut.prepare(request)
                            await cut.write(data[:len(data) // 2])
                            request.transport.close()
                            return cut
                        if nonce == self.cut_nonce:
                            self.manifest_recovered = True
                        self.manifests += 1
                    if request.path == "/api/offline/file":
                        self.files.append(((await request.json())["path"], res.content_length))
                return res
            app.middlewares.append(monitor)
        return await self.bind(app, "127.0.0.1", port)

    async def online(self):
        self.hub.managers[HOST] = await self.hub.manager(HOST)

    async def wait_network(self, d):
        # sys.boot_completed can precede virtual-router startup. Never consume a
        # one-time code as a readiness probe. Check the public health endpoint instead.
        require(d.owned(), "仅允许在本次创建的临时 AVD 检查网络。")
        port = self.hub.port
        # Keep stdin alive while toybox nc reads the response. An immediate
        # EOF can close the socket before the emulator has delivered its reply.
        cmd = (f"{{ printf 'GET /health HTTP/1.1\\r\\nHost: {HOST}:{port}\\r\\n"
               f"Connection: close\\r\\n\\r\\n'; sleep 0.4; }} | toybox nc -w 3 {HOST} {port} 2>&1 || true")
        deadline = time.monotonic() + 90
        # During boot an emulator can briefly serve requests on mobile data
        # before switching to its virtual WLAN. Wait through that handover.
        attempt = consecutive = empty = no_http = bad_reply = best = 0
        while time.monotonic() < deadline:
            attempt += 1
            response = await asyncio.to_thread(d.command, "shell", cmd)
            if "200 OK" in response and '"qitai"' in response:
                consecutive += 1
                if consecutive >= 6:
                    print(f"临时模拟器网络就绪，{attempt} 次检查，最后 6 次连续通过。", flush=True)
                    return
            else:
                if not response.strip():
                    empty += 1
                elif "HTTP/" not in response:
                    no_http += 1
                else:
                    bad_reply += 1
                consecutive = 0
            best = max(best, consecutive)
            await asyncio.sleep(1.5)
        raise RuntimeError(f"模拟器健康检查不稳定，{attempt} 次，最长连续通过 {best} 次，"
                           f"空响应 {empty} 次，无 HTTP {no_http} 次，错误响应 {bad_reply} 次。")

    async def offline(self):
        await self.hub.unmount()
        await self.hub.managers.pop(HOST).cleanup()

    async def publish(self):
        releases = self.hub.mobile.releases
        folder = self.work / "signed-web"
        for name in WEB_FILES:
            (folder / name).parent.mkdir(exist_ok=True, parents=True)
            (folder / name).write_bytes(web_asset(releases.web, name))
        with (folder / "app.js").open("a", encoding="utf-8") as script:
            script.write(PROBE)
        with patch.object(releases, "web", folder):
            result = await self.hub.mobile.admin("mobile/publish", {"notes": "模拟器回归测试"})
        require(result["version"] == 2, "测试界面发布版本异常。")

    async def visible(self, *buttons, state=None):
        # A re-created WebView sometimes exposes only the navigation bar in
        # UIAutomator. Read hit-tested geometry from the signed test page.
        beats = self.heartbeats
        until = time.monotonic() + (40 if state == "settled" else 18)
        while time.monotonic() < until:
            view = self.view
            if (self.heartbeats > beats and (not state or view.get(state))
                    and all(key in view.get("buttons", {}) for key in buttons)):
                return view["buttons"]
            await asyncio.sleep(.12)
        raise RuntimeError(f"界面未出现 {'、'.join(buttons)} 或状态 {state}，可见按钮 {list(self.view.get('buttons', {}))}")

    async def tap_web(self, device, key, state=None):
        buttons = await self.visible(key, state=state)
        x, y = buttons[key]
        require(0 < x < 1 and 0 < y < 1, "测试按钮超出屏幕。")
        if self.viewport is None:
            # The dedicated AVD has a 900 by 1800 display, with system bars outside the WebView.
            inset = max(0, round((1800 - self.view["ratio"]*900)/2))
            self.viewport = [0, inset, 900, 1800 - inset]
        left, top, right, bottom = self.viewport
        px = round(left + (right-left)*x)
        py = round(top + (bottom-top)*y)
        await device.shell(f"input tap {px} {py}")
        await asyncio.sleep(.6)

    async def manual(self, device, attempt):
        await self.tap_web(device, "download-menu", "connected")
        self.drop_states = 2 if attempt == 1 else 0
        device.mark("立即检查更新，连续中断两次状态请求" if self.drop_states else "连续两次截断清单，重试时不应重复下载文件")
        self.manifest_cuts = 2 if attempt == 2 else 0
        before = self.manifests
        await self.tap_web(device, "sync-copy")
        # The poll may start up to 5s later and take three timeouts before a
        # separate recovery poll. Retain both forced drops and all assertions.
        limit = time.monotonic() + 36
        while not (self.clicks >= attempt and self.manifests > before and self.recovered):
            require(time.monotonic() < limit, f"等待手动检查超时，点击 {self.clicks}/{attempt}，"
                    f"清单响应 {self.manifests - before}，剩余中断 {self.drop_states}，"
                    f"恢复 {bool(self.recovered)}，待截断清单 {self.manifest_cuts}，"
                    f"同一清单恢复 {self.manifest_recovered}，正在复查 {bool(self.view.get('checking'))}。")
            await asyncio.sleep(.2)
        beats = self.heartbeats
        # Receiving a manifest is not proof that the client finished checking it.
        # Wait for the progress bar to clear, including the initial automatic sync.
        await self.visible("open-copy", "download-menu", state="settled")
        await asyncio.sleep(1)
        await self.visible("open-copy", "download-menu", state="settled")
        require(self.heartbeats > beats, "未收到手动更新后的界面监测结果。")
        if attempt == 1:
            require(self.drop_states == 0 and self.interrupted and self.recovered, "双次状态中断未完整注入。")
            print("独立轮询复查", bool(self.view.get("checking")), "错误提示", self.lost, flush=True)
        if attempt == 2:
            require(self.manifest_cuts == 0 and self.cut_nonce and self.manifest_recovered,
                    "未在连续两次中断后重试同一份清单。")
            print("清单连续中断两次后，重新核验地址并用原随机数取回完整签名清单。", flush=True)
        require(not self.lost, "手动更新时界面曾误报断开连接或更新失败。")
        require(len(self.files) == 3, "手动检查重复下载了未变化的文件。")

    async def exercise_project(self, d):
        await d.tap("打开 随手计数", timeout=45)
        require(len(self.hub.state["devices"]) == 1, "测试设备配对异常。")
        d.mark("在线打开项目，记录两次")
        await d.tap("记一次", ".*项目 v1", "0")
        await d.tap("记一次", "1")
        await d.check("2")
        await d.shell("input keyevent 4")

        d.mark("下载网页和样式表")
        await d.tap("随手计数 的操作")
        await d.tap("下载到手机.*")
        await d.tap("开始下载")
        await d.tap("离线")
        await d.check("离线打开 随手计数", "电脑已连接.*")
        expected = sorted((f.name, f.stat().st_size) for f in self.site.iterdir())
        require(sorted(self.files) == expected, "首次下载文件或大小不正确。")
        print(f"首次下载 {sum(n for _, n in expected)} B，网页与样式表均完整", flush=True)

        d.mark("停掉演示服务并冷启动 App")
        await self.offline()
        await d.shell(f"am force-stop {d.package}; am start -n {d.component}")
        await d.tap("离线打开 随手计数", "电脑未连接.*", timeout=35)
        d.mark("离线读取原计数，继续记到四次")
        await d.tap("记一次", "离线 · 随手计数", ".*项目 v1", "2")
        await d.tap("记一次", "3")
        await d.check("4")

        d.mark("更新首页后恢复演示服务，回到栖台")
        project(self.site, 2)
        await self.online()
        await d.shell("input keyevent 4")
        await d.tap("离线打开 随手计数", "电脑已连接.*", timeout=25)
        await d.tap("记一次", "离线 · 随手计数", ".*项目 v2", "4")
        await d.check("5")
        delta = (self.site / "index.html").stat().st_size
        require(self.files[2:] == [("index.html", delta)], "增量更新应该只传输修改后的首页。")
        print(f"增量只下载 index.html 共 {delta} B，计数 2 → 4 → 5", flush=True)
        await d.shell("input keyevent 4")
        # Back returns before the library resumes and checks the computer.
        # Observe that round trip before callers detach the test HTTP listener
        # or publish an update. Keep the host loop and error checks unchanged.
        await d.check("离线打开 随手计数", "电脑已连接.*", timeout=25)

    @staticmethod
    async def tap_notice(d):
        # Only the disposable emulator's system notification shade is inspected.
        await d.shell("cmd statusbar expand-notifications")
        await asyncio.sleep(.8)
        deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            xml = await asyncio.to_thread(d.command, "shell",
                "uiautomator dump /sdcard/qa-note.xml >/dev/null && cat /sdcard/qa-note.xml || true")
            if "<?xml" in xml:
                for node in ElementTree.fromstring(xml[xml.index("<?xml"):]).iter("node"):
                    if node.get("package") != "com.android.systemui":
                        continue
                    if node.get("text") not in ("栖台有新消息", "点按查看详情"):
                        continue
                    box = list(map(int, re.findall(r"\d+", node.get("bounds", ""))))
                    if len(box) == 4 and box[2] > box[0] and box[3] > box[1]:
                        await d.shell(f"input tap {(box[0]+box[2])//2} {(box[1]+box[3])//2}")
                        return
            await asyncio.sleep(.3)
        raise RuntimeError("通知栏没有出现栖台的隐私提醒。")

    async def close_to_inbox(self, d):
        # Returning from the Android dialog can still consume a touch while
        # the system window animates away. Use Back, as on a physical phone.
        await self.visible("close")
        await asyncio.sleep(.9)
        await d.shell("input keyevent 4")
        await self.visible("ib-refresh")

    async def save_from_notification(self, d, message_id):
        # The WebView can expose the article while SystemUI still owns input.
        # Wait for the device window AND a stable, enabled hit target. One tap only.
        deadline = time.monotonic() + 16
        foreground = 0
        while time.monotonic() < deadline:
            focus = await asyncio.to_thread(d.command, "shell", "dumpsys window | grep mCurrentFocus || true")
            foreground = foreground+1 if d.package in focus else 0
            if foreground >= 2:
                break
            await asyncio.sleep(.3)
        require(foreground >= 2, "通知收起后，测试应用没有重新获得前台窗口。")
        for _ in range(5):
            p = (await self.visible("ib-save", state="brief"))["ib-save"]
            q = (await self.visible("ib-save", state="brief"))["ib-save"]
            if all(abs(a-b)<.003 for a,b in zip(p,q)):
                break
        else:
            raise RuntimeError("消息工具栏仍在移动，停止点击。")
        require(self.view["saveClicks"] == 0 and not self.view["starred"], "消息初始状态异常。")
        d.mark("阅读简报并收藏")
        await self.tap_web(d, "ib-save", "brief")
        try:
            await self.visible("ib-save", state="starred")
        finally:
            saved = (await self.hub.inbox.get(message_id))["saved"]
            print("收藏核对：真实点击", self.view.get("saveClicks"), "界面",
                  self.view.get("starred"), "服务端", saved, flush=True)
        require(self.view["saveClicks"] == 1, "未检测到恰好一次真实收藏点击。")
        require(saved, "电脑没有收到收藏状态。")

    async def exercise_messages(self, d):
        require(d.owned(), "只允许在本次创建的临时模拟器内测试通知。")
        d.mark("进入消息设置，为测试应用开启系统通知")
        await d.shell("input keyevent 4")
        # Android's localized permission prompt varies by API. Grant it only to our test APK,
        # then exercise the application's opt-in setting and tap a real system notification.
        if int(await asyncio.to_thread(d.command, "shell", "getprop ro.build.version.sdk")) >= 33:
            await d.shell(f"pm grant {d.package} android.permission.POST_NOTIFICATIONS")
        await self.tap_web(d, "inbox")
        await self.tap_web(d, "ib-settings")
        await self.tap_web(d, "inbox-native")
        await d.tap("允许系统通知")
        await d.tap("保存")
        await self.close_to_inbox(d)
        handset = int(await asyncio.to_thread(d.command, "shell", "date +%s"))
        print(f"模拟器相对消息服务时差 {handset-int(time.time()):+d} 秒。", flush=True)
        d.mark("测试服务推送简报，打开隐私通知")
        payload = dict(title="随手计数 · 今日简报", format="markdown",
                       summary="项目测试消息", content="## 今日进展\n\n已完成六次记录。")
        item = (await self.hub.inbox.publish("qa-daily", "随手计数", payload))["item"]
        await self.tap_web(d, "ib-refresh")
        # Keep the app in front until its authenticated native sync actually returns
        # the new notification. The WebView's separate list read does not prove this.
        try:
            await asyncio.wait_for(self.notice_sync.wait(), timeout=18)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("已发送简报，原生收件箱未在前台完成同步。") from exc
        await self.tap_notice(d)
        await self.visible("ib-save", state="brief")
        require((await self.hub.inbox.get(item["id"]))["read"], "通知未将简报标为已读。")
        await self.save_from_notification(d, item["id"])
        await self.close_to_inbox(d)
        await self.tap_web(d, "ib-refresh")
        try:
            await asyncio.wait_for(self.saved_sync.wait(), timeout=15)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("原生收件箱未取得最新的收藏状态。") from exc
        await asyncio.sleep(1)
        # Keep only the test observer reachable. All application APIs are unavailable,
        # and the WebView is discarded to rule out a previous in-memory copy.
        d.mark("中断应用接口并冷启动，离线重新打开已收藏的简报")
        self.isolated = True
        self.view = {}
        await d.shell(f"am force-stop {d.package}; am start -n {d.component}")
        await self.tap_web(d, "inbox")
        await self.tap_web(d, "ib-open")
        await self.visible("ib-save", state="starred")
        require(self.blocked_requests, "未观察到断网期间的访问。")
        print("系统通知直达简报，已读和收藏已同步。重启后可从本地缓存阅读。", flush=True)

    async def exercise(self, d):
        d.mark("确认模拟器配对")
        await d.tap("确认配对")
        await d.tap("一致，确认配对",".*"+self.hub.mobile.releases.identity_fingerprint()+".*")
        await self.exercise_project(d)
        # Same full-height library viewport before and after the update banner.
        self.viewport = d.library_bounds
        d.mark("发布并启用签名界面 v2")
        await self.publish()
        await d.tap("立即启用", "新版 v2 已下载", timeout=35)
        # Activation creates a new WebView. Wait for its own observer and native
        # version report before interacting with the replacement page.
        deadline = time.monotonic() + 25
        while not (self.heartbeats and any(v[0] == 2 for v in self.hub.mobile.versions.values())):
            require(time.monotonic() < deadline, "设备未启用新版界面或未上报版本。")
            await asyncio.sleep(.2)
        await self.tap_web(d, "downloads")
        await self.visible("open-copy", "download-menu", state="connected")
        await self.manual(d, 1)
        print(f"连续中断两次状态请求后，服务端在 {self.recovered-self.interrupted:.2f} 秒后成功响应复查", flush=True)
        await self.manual(d, 2)
        print("签名界面 v2 已启用。两次手动检查均收到清单，状态请求中断后恢复，未误报离线。", flush=True)
        d.mark("移除本机副本，重新在线打开")
        await self.tap_web(d, "download-menu", "settled")
        await self.tap_web(d, "remove-copy")
        await self.tap_web(d, "yes-remove-copy")
        await self.tap_web(d, "home", "empty")
        await self.tap_web(d, "open")
        await d.tap("记一次", ".*项目 v2", "5")
        await d.check("6")
        require(not self.lost, "发现界面瞬时连接错误。")
        print("移除副本保留原项目和本机记录，在线打开计数 5 → 6", flush=True)

        await self.exercise_messages(d)

    async def run(self, d, out):
        with patch.object(server, "bind", self.loopback):
            try:
                await self.online()
                await self.wait_network(d)
                url = f"qitai-universal://pair?host={HOST}&port={self.hub.port}&code={self.hub.invite['token']}"
                d.command("shell", input_text=f'am start -a android.intent.action.VIEW -d "{url}" -p {d.package}\n')
                await d.check("确认配对")
                with d.recording(out):
                    try:
                        await self.exercise(d)
                    except Exception:
                        if d.owned():
                            log = d.command("logcat", "-d", "-s", "QitaiOffline:I")
                            retries = re.findall(r"Manifest retry ([1-3]): ([A-Za-z0-9_]{1,80})", log)
                            print("清单重试类型", retries[-6:], "剩余中断", self.manifest_cuts,
                                  "原清单响应", self.manifest_recovered, flush=True)
                            kinds = re.findall(r"Sync failed: ([A-Za-z0-9_]{1,80})", log)
                            if kinds:
                                print("同步异常类型", kinds[-4:], flush=True)
                        raise
            finally:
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
    with tempfile.TemporaryDirectory(prefix="qitai-android-qa-") as scratch:
        work = Path(scratch).resolve()
        device = Emulator(work,build.UNIVERSAL_PACKAGE)
        apk=release_apk()
        if os.environ.get("QITAI_QA_RELEASE_APK") != "1":
            apk=work/"demo.apk"
            print("正在用临时签名构建测试 APK", flush=True)
            cmd = [sys.executable, "-B", ROOT / "android/build.py", "--data-dir", work / "public",
                   "--out", apk]
            build_result = subprocess.run(cmd, capture_output=True, timeout=120)
            require(not build_result.returncode, "测试 APK 构建失败，请检查 Android SDK、JDK 和源码。")
        with device.session():
            device.install(apk)
            asyncio.run(Scenario(work).run(device, out))
    print("PASS  安卓模拟器回归完成，临时 AVD、测试密钥及测试数据已清理。", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(f"安卓测试失败，{exc}")
