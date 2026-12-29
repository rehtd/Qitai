"""Two new, unpaired Android phones on AndroidWifi. No hub, reverse, forward or HTTP relay."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import monotonic, sleep
from xml.etree import ElementTree

if __package__:
    from .android_device import Emulator, ROOT
else:
    from android_device import Emulator, ROOT
from android import build


def lease(d):
    result = d.command("shell", "ip -4 addr show wlan0", timeout=5)
    for text in re.findall(r"\binet ([0-9.]+/\d+)", result):
        try:
            address = ipaddress.IPv4Interface(text)
        except ValueError:
            continue
        if not (address.ip.is_unspecified or address.ip.is_loopback or address.ip.is_link_local):
            return address
    raise RuntimeError("虚拟 Wi-Fi 未就绪")


def lan(d):
    return str(lease(d).ip)


def wifi_only(d, address):
    # The emulator's LTE interface and Wi-Fi can share one prefix. A late
    # cellular startup can steal the broadcast route even after DHCP completes.
    route = d.command("shell", "settings get global mobile_data; ip -4 route get "
                      + str(address.network.broadcast_address), timeout=5)
    return "1" not in route.splitlines() and re.search(r"\bdev wlan0\b", route) is not None


def wait_for_lan(a, b):
    # Android can finish booting before DHCP, and change the first address
    # while switching from mobile data. Open nearby sharing only once stable.
    if a.port == b.port or not a.owned() or not b.owned():
        raise RuntimeError("双机测试只能使用本次创建的两台临时模拟器。")
    deadline = monotonic() + 90
    previous, consecutive = None, 0
    missing = [0, 0]
    while True:
        pair = []
        for index, phone in enumerate((a, b)):
            try:
                address = lease(phone)
                ready = wifi_only(phone, address)
            except (RuntimeError, subprocess.TimeoutExpired):
                pair.append(None)
                missing[index] += 1
                # A fresh AVD can leave the local-only virtual AP even after
                # DHCP succeeds. Rejoin it explicitly, without a host relay.
                if missing[index] in (3, 15, 30):
                    if not phone.owned():
                        raise RuntimeError("临时模拟器已退出，停止配置测试网络。")
                    print(f"临时模拟器 {index+1} 重新连接 AndroidWifi", flush=True)
                    phone.command("shell", "cmd wifi connect-network AndroidWifi open", timeout=12)
                continue
            missing[index] = 0
            if not ready:
                if not phone.owned():
                    raise RuntimeError("临时模拟器已退出，停止配置测试网络。")
                phone.command("shell", "svc data disable")
            pair.append(str(address.ip) if ready else None)
        if all(pair) and pair[0] != pair[1]:
            consecutive = consecutive + 1 if pair == previous else 1
            if consecutive == 3:
                return tuple(pair)
        else:
            consecutive = 0
        if monotonic() >= deadline:
            if all(pair) and pair[0] == pair[1]:
                raise RuntimeError("两台设备 Wi-Fi 地址相同。请更新 Android Emulator 或配置 QITAI_PEER_EMULATOR。")
            raise RuntimeError("等待两台临时模拟器的 Wi-Fi 地址与广播路由稳定超时，请检查 ADB 和模拟器网络。")
        previous = pair
        sleep(1)


def visible(d):
    dump = d.command("shell", "uiautomator dump /sdcard/peer.xml >/dev/null && cat /sdcard/peer.xml || true")
    if "<?xml" not in dump:
        return []
    nodes = []
    for node in ElementTree.fromstring(dump[dump.index("<?xml"):]).iter("node"):
        if node.get("package") != d.package and "documentsui" not in node.get("package", ""):
            continue
        box = list(map(int, re.findall(r"\d+", node.get("bounds", ""))))
        if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1]:
            continue
        for field in ("text", "content-desc"):
            value = node.get(field, "").strip()
            if value:
                nodes.append((value, box))
    return nodes


def select(d, pattern, *, tap=True, scroll=False, wait=20):
    end = monotonic()+wait
    while monotonic() < end:
        nodes = visible(d)
        for label, (x, y, r, b) in nodes:
            if re.fullmatch(pattern, label, re.S | re.I):
                if tap:
                    d.command("shell", f"input tap {(x+r)//2} {(y+b)//2}")
                return label
        if scroll and nodes:
            d.command("shell", "input swipe 450 1450 450 570 270")
        sleep(.2)
    raise RuntimeError(f"未找到双机测试元素 {pattern}，当前 {len(nodes)} 条")


def fixture(d, folder, version):
    html = folder / "lesson.html"
    html.write_text(f"<!doctype html><meta charset=utf-8><title>Field notes</title>"
                    f"<h1>Offline Field Notes V{version}</h1><p>Two phones on AndroidWifi</p>", "utf-8")
    target = "/sdcard/Download/FieldNotes"
    d.command("shell", f"mkdir -p {target}")
    if version == 1:
        for extra, data in (("about.htm", "<h1>Second page</h1>"), ("README.md", "Not a website asset")):
            (folder/extra).write_text(data, "utf-8")
            d.command("push", str(folder/extra), target+"/"+extra)
        (folder/"routes.txt").write_text("North / East", "utf-8")
        d.command("push", str(folder/"routes.txt"), target+"/routes.txt")
    d.command("push", str(html), target+"/lesson.html")

def collect(sender, receiver):
    rows = visible(sender)
    target = next(s for s, _ in rows if re.fullmatch(r"[\d.]+:\d+ · [a-f0-9]{6}", s))
    pin = next(s.split()[-1] for s, _ in rows if re.fullmatch(r"取件码\s+[0-9]{8}", s))
    assert target.startswith(lan(sender)+":") and lan(sender) != lan(receiver)
    select(receiver, re.escape(target))
    select(receiver, "请查看对方屏幕")
    receiver.command("shell", "input text "+pin+"; input keyevent 4")
    select(receiver, "获取链接")
    select(receiver, "查看分享")
    select(receiver, "导入并保存项目", scroll=True)
    select(receiver, "本机副本 v1", tap=False)
    print("PASS Android transfer", lan(sender), "->", lan(receiver), flush=True)


def device(work):
    d = Emulator(work, build.UNIVERSAL_PACKAGE)
    alternate = os.environ.get("QITAI_PEER_EMULATOR")
    if alternate:
        d.emulator = Path(alternate).resolve(strict=True)
    elif sys.platform == "win32":
        private = Path(os.environ["LOCALAPPDATA"])/"Qitai"/"Tools"/"emulator"/"emulator.exe"
        if private.is_file() and not private.is_symlink():
            d.emulator = private
    return d


def prepare(d, apk):
    d.install(apk)
    d.command("shell", "settings put system screen_off_timeout 3600000; "
              "settings put global animator_duration_scale 0; settings put global window_animation_scale 0; "
              "settings put global transition_animation_scale 0; wm density 310")
    # Keep traffic on the disposable Wi-Fi, including when it has no Internet.
    d.command("shell", "svc data disable; svc wifi enable")
    d.command("shell", "am start -n "+d.component)


def exchange(a, b, folder, out):
    from qa.suite import check_recording
    print("AndroidWifi", *wait_for_lan(a, b), flush=True)
    for d in (a, b):
        select(d, "附近直传", wait=35)
    fixture(a, folder, 1)
    first = out/"sender"
    first.mkdir()
    with a.recording(first, "sender"):
        a.mark("甲机选择多页面项目目录，指定 lesson.html 为首页")
        for label in ["分享项目", "选择项目文件夹", "Download|下载", "FieldNotes",
                      "USE THIS FOLDER|使用此文件夹", "ALLOW|允许", "请选择项目首页", "lesson.html", "开始直传"]:
            select(a, label, scroll=label == "开始直传")
        select(a, "正在直传", tap=False)
        a.mark("临时发送端已启动，未配对电脑")
        sleep(1)
    check_recording(first, "sender")
    with b.recording(out, "peer"):
        b.mark("乙机查找甲机，核对地址与尾号")
        select(b, "查找附近")
        sleep(3)
        collect(a, b)
        b.mark("已导入 3 个资源，甲机只更新选定的入口")
        select(b, "上次下载 3 个文件.*", tap=False)
        fixture(a, folder, 2)
        select(a, "重新读取并发布新版")
        select(a, "确认发布新版")
        select(a, "FieldNotes · v2", tap=False)
        select(b, "查看更新", scroll=True)
        select(b, "改动文件 · 1", tap=False)
        select(b, "确认更新", scroll=True)
        select(b, "上次下载 1 个文件.*", tap=False)
        b.mark("发送方先取消停止，保持直传可用，再明确确认停止")
        select(a, "停止直传")
        select(a, "继续分享")
        select(a, "正在直传", tap=False)
        select(a, "停止直传")
        select(a, "确认停止")
        b.mark("甲机停止分享，乙机离线打开新版")
        select(b, "离线打开")
        select(b, "Offline Field Notes V2", tap=False)
        b.command("shell", "input keyevent 4; sleep 1; input keyevent 4")
        b.mark("乙机把已保存的副本发回甲机")
        select(b, "附近直传")
        select(b, "分享项目")
        select(b, "已保存 · FieldNotes.*")
        select(b, "开始直传", scroll=True)
        select(b, "正在直传", tap=False)
        sleep(1)
    reverse = out/"return"
    reverse.mkdir()
    a.steps = []
    with a.recording(reverse, "return"):
        a.mark("甲机发现乙机并确认导入")
        select(a, "查找附近")
        sleep(3)
        collect(b, a)
        select(b, "停止直传")
        select(b, "确认停止")
        a.mark("乙机关闭发送，甲机打开回传的离线网页")
        select(a, "离线打开")
        select(a, "Offline Field Notes V2", tap=False)
        sleep(1)
    check_recording(reverse, "return")
    print("PASS 双向直传、版本增量与两端离线打开，无配对、无电脑分享站、无端口映射。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("请指定空目录")
    with tempfile.TemporaryDirectory(prefix="qitai-peers-") as tmp:
        root = Path(tmp).resolve()
        if os.environ.get("QITAI_QA_RELEASE_APK") == "1":
            apk = ROOT/"dist"/"Qitai-Universal.apk"
        else:
            apk = root/"universal.apk"
            subprocess.run([sys.executable, "-B", ROOT/"android/build.py", "--universal",
                            "--data-dir", root/"keys", "--out", apk], check=True, timeout=150)
        with device(root/"first").session() as a, device(root/"second").session() as b:
            prepare(a, apk)
            prepare(b, apk)
            exchange(a, b, root, out)


if __name__ == "__main__":
    main()
