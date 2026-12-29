"""Exercise the native share target, background job and offline copies in an unpaired AVD."""
import argparse
import asyncio
import hashlib
import os
import zipfile
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from xml.etree import ElementTree

from android_device import Emulator, ROOT
from android_run import HOST, require
from library import Library
from sharing.publisher import Publisher
from sharing.station import Station


def build_sender(work):
    """An unprivileged, disposable app for the AVD's real foreground clipboard."""
    from android import build
    jdk, platform, sdk = build.toolchain()
    out = work/"sender"
    out.mkdir()
    java = jdk/("java"+build.EXE)
    (out/"AndroidManifest.xml").write_text("""<manifest xmlns:android="http://schemas.android.com/apk/res/android"
        package="cn.qitai.qa.sender" android:versionCode="1" android:versionName="1">
        <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="35"/>
        <application android:allowBackup="false" android:label="栖台分享测试">
        <activity android:name=".Sender" android:exported="true" android:excludeFromRecents="true" />
        </application></manifest>""", "utf-8")
    (out/"Sender.java").write_text(r"""package cn.qitai.qa.sender;
import android.app.Activity;
import android.content.*;
import android.os.Bundle;
import android.widget.*;
import android.view.Gravity;
public final class Sender extends Activity {
    @Override public void onCreate(Bundle b){
        super.onCreate(b);
        LinearLayout layout=new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(44,40,44,40);
        TextView label=new TextView(this);
        label.setText("朋友发来一个项目\n观察笔记");
        label.setGravity(Gravity.CENTER);
        label.setTextSize(22);
        layout.addView(label,-1,260);
        Button copy=new Button(this);
        copy.setText("复制栖台分享文案");
        copy.setOnClickListener(v->{
            String input=getIntent().getStringExtra("link");
            if(input==null||!input.matches("http://10\\.0\\.2\\.2:[0-9]{4,5}/s/[0-9a-f]{24}#[A-Za-z0-9_-]{43}"))return;
            String text="【栖台分享】\n"+input+"\n复制这段文字，打开栖台查看并导入保存。";
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("栖台测试",text));
            label.setText("复制成功，请打开栖台");
        });
        layout.addView(copy,-1,126);setContentView(layout);
    }
}""", "utf-8")
    def execute(*cmd):
        subprocess.run(cmd, cwd=out, capture_output=True, timeout=45, check=True)
    execute(sdk/("aapt2"+build.EXE),"link","-o","package.apk","--manifest","AndroidManifest.xml","-I",platform)
    execute(jdk/("javac"+build.EXE),"-proc:none","-encoding","UTF-8","-source","8","-target","8",
            "-bootclasspath",os.pathsep.join(map(str,(platform,sdk/"core-lambda-stubs.jar"))),"-d",".","Sender.java")
    execute(java,"-cp",sdk/"lib/d8.jar","com.android.tools.r8.D8","--min-api","26","--lib",platform,
            "--output",".","cn/qitai/qa/sender/Sender.class")
    with zipfile.ZipFile(out/"package.apk","a") as z:
        z.write(out/"classes.dex","classes.dex")
    execute(sdk/("zipalign"+build.EXE),"4","package.apk","aligned.apk")
    key, password = build.signing_files(work/"data",jdk)
    execute(java,"-jar",sdk/"lib/apksigner.jar","sign","--ks",key,"--ks-type","PKCS12","--ks-key-alias","qitai",
            "--ks-pass",f"file:{password}","--v4-signing-enabled","false","--out","sender.apk","aligned.apk")
    return out/"sender.apk"


async def visible(d, label, *, click=True):
    for attempt in range(3):
        try:
            action = d.tap if click else d.check
            await action(label, timeout=3 if attempt < 2 else 6)
            return
        except RuntimeError:
            if attempt == 2:
                raise
            await d.shell("input swipe 460 1420 460 530 350")
            await asyncio.sleep(.5)


async def system_button(d, packages, labels, timeout=18):
    require(d.owned(), "仅可在本次模拟器中操作系统控件。")
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        dump = await asyncio.to_thread(d.command, "shell",
            "uiautomator dump /sdcard/share-ui.xml >/dev/null && cat /sdcard/share-ui.xml || true")
        if "<?xml" in dump:
            for node in ElementTree.fromstring(dump[dump.index("<?xml"):]).iter("node"):
                if node.get("package") not in packages or node.get("enabled") != "true":
                    continue
                if not any(re.fullmatch(pattern, node.get("text") or "", re.I) for pattern in labels):
                    continue
                x, y, r, b = map(int, re.findall(r"\d+", node.get("bounds")))
                if r > x and b > y:
                    await d.shell(f"input tap {(x+r)//2} {(y+b)//2}")
                    return
        await asyncio.sleep(.4)
    raise RuntimeError("未找到本次模拟器上的系统通知或保存按钮。")


async def wait_network(d, port):
    query = (f"printf 'GET /v1/status HTTP/1.1\\r\\nHost: {HOST}:{port}\\r\\n"
             f"Connection: close\\r\\n\\r\\n' | toybox nc -w 3 {HOST} {port} 2>/dev/null || true")
    streak = 0
    for _ in range(48):
        result = await asyncio.to_thread(d.command, "shell", query)
        streak = streak+1 if "200 OK" in result and "qitai-station" in result else 0
        if streak >= 4:
            return
        await asyncio.sleep(1)
    raise RuntimeError("模拟器无法连接测试分享站。")


async def copy_text(d, url):
    require(d.owned(), "只允许在本次独立模拟器内写入示例文案。")
    # Use a fresh foreground sender and leave the recipient process alive.
    await d.shell("am force-stop cn.qitai.qa.sender")
    await asyncio.to_thread(d.command, "shell", input_text=(
        f'am start -n cn.qitai.qa.sender/.Sender --es link "{url}"\n'))
    await system_button(d, {"cn.qitai.qa.sender"}, ["复制栖台分享文案"])
    await system_button(d, {"cn.qitai.qa.sender"}, ["复制成功，请打开栖台"])


async def after_pair(d, root, link):
    """A recipient's own unrelated computer never takes ownership of the import."""
    from unittest.mock import patch
    from android_run import Scenario, server
    demo = Scenario(root)
    with patch.object(server, "bind", demo.loopback):
        try:
            await demo.online()
            d.mark("接收者配对自己的电脑，导入项目留在当前手机")
            url = f"qitai-universal://pair?host={HOST}&port={demo.hub.port}&code={demo.hub.invite['token']}"
            await asyncio.to_thread(d.command, "shell", input_text=(
                f'am start -a android.intent.action.VIEW -d "{url}" -p {d.package}\n'))
            await d.tap("确认配对",timeout=20)
            await d.tap("一致，确认配对", ".*"+demo.hub.mobile.releases.identity_fingerprint()+".*")
            await d.check("打开 随手计数",timeout=32)
            d.mark("再次复制后切回已配对的栖台，选择暂不导入")
            await copy_text(d, link)
            await d.shell(f"am start -n {d.component}")
            await d.tap("暂不导入", "识别到栖台分享", "查看分享", timeout=20)
            await d.check("打开 随手计数", timeout=12)
            await visible(d, "离线打开 观察笔记")
            await d.check("观察记录 v1","已记 1")
            require(len(demo.hub.state["items"]) == 1 and not demo.hub.sharing.reader.records,
                    "手机导入的内容不应该同步到私人电脑。")
        finally:
            await demo.hub.close()
    d.mark("电脑也断开 · 手机冷启动仍能打开导入项目")
    await d.shell(f"am force-stop {d.package}; am start -n {d.component}")
    await d.tap("离线打开 观察笔记", "电脑未连接.*", timeout=30)
    await d.check("观察记录 v1","已记 1")


async def run(d, out, root):
    project = root/"atlas"
    project.mkdir()
    (project/"index.html").write_text("<!doctype html>", "utf-8")
    (project/"main.js").write_text("""let n=Number(localStorage.getItem('n')||0);
        let b=document.getElementById('record');
        b.onclick=()=>{localStorage.setItem('n',++n);show()};
        function show(){document.getElementById('value').textContent='已记 '+n}show();
        const audio=document.getElementById('audio');
        const result=document.getElementById('result');
        audio.onclick=async()=>{
          let stream;
          try {
            stream=await navigator.mediaDevices.getUserMedia({audio:true});
            const recorder=new MediaRecorder(stream);
            recorder.ondataavailable=event=>{
              result.textContent=event.data.size>0?'录音已生成':'录音为空';
            };
            recorder.onstop=()=>stream.getTracks().forEach(track=>track.stop());
            recorder.start();
            setTimeout(()=>recorder.stop(),800);
          } catch(e) {
            if(stream)stream.getTracks().forEach(track=>track.stop());
            result.textContent=e.name==='NotAllowedError'?'本次已拒绝':e.name;
          }
        };""", "utf-8")
    payload = "中文附件 · 仅用于本次测试".encode()
    (project/"notes.txt").write_bytes(payload)
    station = await Station(root/"station", port=0).start()
    author = Publisher(root/"publisher", Library(root/"lib"), lambda: [])
    item = author.lib.build(dict(name="观察笔记", kind="static", path=str(project), shared=False), True)
    author.lib.replace(item)
    local, guest = station.url, f"http://{HOST}:{station.port}"
    sid = (await author.bind(dict(url=local, code=station.store.invite("demo"), confirm=True)))["id"]

    async def release(v, work=None):
        html = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
            <style>body{{padding:25px;background:#f0f7f4;color:#165647}}button{{font-size:18px;color:white;
            background:#086858;border:none;padding:15px 28px;border-radius:10px}}</style>
            <h1>观察记录 v{v}</h1><p id="value"></p><button id="record">记一次</button>
            <p><button id="audio">录一句</button></p><p id="result"></p><script src="main.js"></script>"""
        (project/"index.html").write_text(html, encoding="utf-8")
        station.url = local
        try:
            progress = lambda *a: None
            draft = await author.review(dict(work=work, project=item["id"], title="观察笔记", author="演示作者",
                                              license="仅供演示"), progress)
            rows = draft["manifest"]["files"]
            require(len(rows) == 3, "分享清单不完整。")
            return await author.publish(dict(draft=draft["draft"], site=sid, indices=list(range(len(rows))),
                            confirm=True, policy=dict(download=True, follow=True)), progress)
        finally:
            # Both names point exclusively at the test machine's loopback listener.
            station.url = guest

    # The entry must exist before the project is opened by the phone.
    try:
        first = await release(1)
        url = first["url"].replace(local,guest)
        await wait_network(d, station.port)
        if int(await asyncio.to_thread(d.command, "shell", "getprop ro.build.version.sdk")) >= 33:
            await d.shell(f"pm grant {d.package} android.permission.POST_NOTIFICATIONS")
        await d.shell("settings put global window_animation_scale 0.35")
        await d.shell(f"am start -n {d.component}")
        await d.check("连接栖台", timeout=25)
        with d.recording(out, "sharing-android"):
            d.mark("未配对也能接收 · 从系统分享菜单传入链接")
            await visible(d, "我收到的 · 接收分享链接")
            await d.check("接收分享链接")
            await d.shell("input keyevent 4")
            await asyncio.to_thread(d.command, "shell", input_text=(
                f'am start -a android.intent.action.SEND -t text/plain --es android.intent.extra.TEXT "{url}" -p {d.package}\n'))
            await d.check("验证链接")
            with station.store.db() as db:
                require(not db.execute("SELECT 1 FROM visitors").fetchone(), "确认前不应获取访问名额。")
            d.mark("另一款应用 · 复制整段栖台分享文案")
            require(d.owned(), "仅允许在独立临时模拟器中测试复制。")
            await d.shell(f"am force-stop {d.package}")
            await copy_text(d, url)
            d.mark("启动未配对的栖台 · 自动询问是否导入，尚未连接站点")
            await d.shell(f"am start -n {d.component}")
            await d.check("识别到栖台分享","查看分享",timeout=24)
            with station.store.db() as db:
                require(not db.execute("SELECT 1 FROM visitors").fetchone(), "剪贴板识别不得自动访问分享站。")
            d.mark("明确查看后核对来源，选择订阅")
            await d.tap("查看分享")
            await visible(d,"订阅新版提醒")
            d.mark("一键导入并保存项目，未自动运行")
            await visible(d,"导入并保存项目")
            await d.check("本机副本 v1","上次下载 3 个文件.*")
            with station.store.db() as db:
                require(db.execute("SELECT count(*) FROM visitors").fetchone()[0]==1,"首次导入应只占用一个访问名额。")
            d.mark("冷启动 · 不重复弹窗，从自己的首页打开独立副本")
            await d.shell(f"am force-stop {d.package}; am start -n {d.component}")
            await d.tap("离线打开 观察笔记 · v1","连接栖台",timeout=24)
            await d.tap("记一次", "观察记录 v1", "已记 0")
            await d.check("已记 1")
            await d.shell("input keyevent 4")
            await d.check("离线打开 观察笔记 · v1")
            await d.shell("input keyevent 3")
            d.mark("作者更新一个文件 · 系统后台作业检查已订阅版本")
            second = await release(2, first["work"])
            require(second["uploaded"] == 1 and first["url"] == second["url"], "增量发布不符合预期。")
            await author.close()
            await d.shell(f"cmd jobscheduler run -f {d.package} 87273")
            for _ in range(35):
                notices = await asyncio.to_thread(d.command, "shell", "cmd notification list")
                if "share-" in notices and d.package in notices:
                    break
                await asyncio.sleep(.6)
            else:
                raise RuntimeError("未收到已订阅作品的更新提醒。")
            d.mark("从系统通知进入 · 保存前仍是 v1")
            await d.shell("cmd statusbar expand-notifications")
            await system_button(d, {"com.android.systemui"}, ["收藏的分享有更新", "新版本 v2.*"])
            await d.check("观察笔记 · v2", "本机副本 v1")
            await visible(d, "查看更新")
            d.mark("确认变化清单，只接收一个变化文件")
            await d.tap("确认更新", "改动文件 · 1")
            await d.check("本机副本 v2", "上次下载 1 个文件.*")
            await station.close()
            d.mark("关闭作者电脑和分享站，离线版进度保留")
            await d.tap("离线打开")
            await d.check("观察记录 v2", "已记 1")
            d.mark("拒绝录音后仍可阅读，项目再次申请需重新确认")
            await d.tap("录一句")
            await d.tap("不允许", "允许项目使用麦克风？")
            await d.check("本次已拒绝", "已记 1")
            await d.tap("录一句")
            d.mark("同意本次授权，使用模拟麦克风生成本机音频")
            await d.tap("本次允许")
            await system_button(d, {"com.android.permissioncontroller", "com.google.android.permissioncontroller",
                                    "com.android.packageinstaller", "com.google.android.packageinstaller"},
                                ["While using the app", "Only this time", "Allow only while using the app",
                                 "仅在使用该应用时允许", "使用应用时允许", "允许", "Allow", "仅限这一次"])
            await d.check("录音已生成", "已记 1", timeout=16)
            await d.shell("input keyevent 4")
            d.mark("离线读取中文附件，使用安卓文件选择器另存")
            await visible(d, "文件与导出")
            await d.tap("notes.txt.*")
            await d.tap("预览")
            await d.check("中文附件 · 仅用于本次测试")
            await d.shell("input keyevent 4")
            await d.tap("notes.txt.*")
            await d.tap("导出文件")
            await system_button(d, {"com.android.documentsui", "com.google.android.documentsui"}, ["SAVE", "保存"])
            await d.check("文件已导出")
            result = await asyncio.to_thread(d.command, "shell", "sha256sum /sdcard/Download/notes.txt || true")
            require(hashlib.sha256(payload).hexdigest() in result, "导出文件摘要不一致。")
            await d.shell("input keyevent 4")
            d.mark("切换本地历史版本，确认旧版和进度都在")
            await visible(d, "管理本机版本")
            await d.tap("切换到 v1")
            await d.tap("离线打开", "本机副本 v1")
            await d.check("观察记录 v1", "已记 1")
            await after_pair(d, root, url)
            await asyncio.sleep(1.2)
    finally:
        await author.close()
        await station.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "请使用空的测试输出目录。")
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    with tempfile.TemporaryDirectory(prefix="qitai-share-qa-") as tmp:
        work = Path(tmp).resolve()
        d = Emulator(work,"cn.qitai.universal")
        d.virtual_mic = True
        apk = ROOT/"dist/Qitai-Universal.apk"
        if os.environ.get("QITAI_QA_RELEASE_APK") != "1":
            apk = work/"demo.apk"
            result = subprocess.run([sys.executable, "-B", ROOT/"android/build.py", "--data-dir",
                    work/"public", "--out", apk], capture_output=True, timeout=120)
            require(not result.returncode, "测试 APK 构建失败，请检查 SDK、JDK 和源码。")
        sender = build_sender(work)
        with d.session():
            d.install(sender)
            d.install(apk)
            asyncio.run(run(d, out, work))
    print("PASS 安卓分享 · 接收、收藏、提醒、增量更新、离线进度、导出和回退。")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"安卓分享测试失败，{exc}")
