"""Optional, explicitly prepared Windows x64 appliance for an isolated Linux Docker test.

Only the service port reaches the host. There is no host mount, engine forwarding,
accelerator, persistent VM disk, network uplink, or installation step.
"""
import asyncio
import ctypes
import hashlib
import io
import os
from pathlib import Path
import queue
import shutil
import socket
import subprocess
import tarfile
import threading
import time

import psutil

from qa import compat_memos

# Exact offline kit, validated before unpacking. See docs/compatibility.md.
FILES = {
    "boot/initramfs-virt": "255d02822102997ba6a01e014bf602a0d6d45b8bca934e4d448f7d3a7540abea",
    "boot/vmlinuz-virt": "1e8ac7aebfab3f0fcb443eae94ad320efbbda51be91b928c32ca1740b44ebe9d",
    "alpine.iso": "157d353f8e54252cad2d9812a0d56bb7fa2231fc154a110e1d180d7480ef8b4f",
    "docker.tgz": "6813af07af22b513006ef8c5a06ce9de8e19342274fdd300999ebd11ef5501d9",
}
QEMU_TREE = "54622cce03107eb17b0c82881957544d78be270503349c60a2c6c006b37d72f8"
TOOLS = ("dockerd", "docker", "docker-init", "docker-proxy", "runc", "containerd", "containerd-shim-runc-v2")


def prepare(cache, kit):
    from qa.compat import content_id

    if os.name != "nt":
        raise RuntimeError("该可选离线环境仅适用于 Windows x64")
    if content_id(kit / "qemu") != QEMU_TREE:
        raise ValueError("QEMU 文件清单与审核版本不符")
    for name, digest in FILES.items():
        sha = hashlib.sha256()
        with (kit / name).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        if sha.hexdigest() != digest:
            raise ValueError("离线组件与审核版本不符 " + name)
    vm = cache / "vm"
    shutil.copytree(kit / "qemu", vm / "qemu")
    (vm / "boot").mkdir()
    for name in FILES:
        if name != "docker.tgz":
            shutil.copyfile(kit / name, vm / name)
    image = kit / "memos.tar"
    if not image.is_file() or image.is_symlink() or not 0 < image.stat().st_size < 256 * 1024**2:
        raise ValueError("请提供官方镜像的 Linux amd64 docker save 归档")
    with tarfile.open(kit / "docker.tgz", "r:gz") as tools, tarfile.open(vm / "payload.tar", "w") as disk:
        for name in TOOLS:
            member = tools.getmember("docker/" + name)
            if not member.isfile():
                raise ValueError("Docker 组件错误")
            info = tarfile.TarInfo("bin/" + name)
            info.size, info.mode = member.size, 0o755
            with tools.extractfile(member) as stream:
                disk.addfile(info, stream)
        # Only the guest Docker daemon loads this archive. Check image ID before running.
        disk.add(image, arcname="memos.tar", recursive=False)
        script = Path(__file__).with_suffix(".txt").read_text("utf-8").encode("utf-8")
        info = tarfile.TarInfo("guest.sh")
        info.size = len(script)
        disk.addfile(info, io.BytesIO(script))


def collect(proc, events):
    while block := proc.stdout.read(512):
        events.put(block)
    events.put(None)


def console(proc, events):
    def wait(marker, timeout):
        limit = time.monotonic() + timeout
        buf = bytearray()
        while time.monotonic() < limit:
            try:
                part = events.get(timeout=1)
            except queue.Empty:
                continue
            if part is None:
                raise RuntimeError("临时 Linux 环境提前退出")
            buf.extend(part)
            if b"GUEST_FAILED" in buf or b"Kernel panic" in buf:
                raise RuntimeError("离线镜像校验或 Docker 启动失败")
            if marker in buf:
                return buf
        raise RuntimeError("等待离线环境超时 " + marker.decode())

    def send(command):
        time.sleep(.4)
        for char in command.encode("ascii") + b"\n":
            proc.stdin.write(bytes([char]))
            time.sleep(.016)

    wait(b"login:", 82)
    send("root")
    wait(b"# ", 18)
    send('mkdir -p /opt/sample; cd /opt/sample; tar xf /dev/vda && echo UN"PACKED" || echo GUEST"_FAILED"')
    wait(b"UNPACKED", 45)
    send('sh /opt/sample/guest.sh || echo GUEST"_FAILED"')
    status = wait(b"SERVICE_STARTED", 85)
    if b"User=10001:10001 RootReadOnly=true Privileged=false Running=true" not in status:
        raise RuntimeError("临时容器隔离检查失败")


async def run(case):
    import aiohttp
    from playwright.async_api import expect

    if os.name != "nt" or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("请在普通用户的 Windows 会话启动离线测试")
    vm, port = case.cache / "vm", case.port()
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE"}}
    env["PATH"] = os.pathsep.join([str(vm / "qemu"), str(Path(env["SYSTEMROOT"]) / "System32")])
    env.update(dict.fromkeys(("HOME", "TMP", "TEMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(case.tmp)))
    cmd = [str(vm / "qemu/qemu-system-x86_64.exe"), "-L", "qemu", "-accel", "tcg,thread=multi",
           "-cpu", "max", "-smp", "2", "-m", "2048", "-nodefaults", "-no-reboot", "-display", "none",
           "-monitor", "none", "-serial", "stdio", "-kernel", "boot/vmlinuz-virt", "-initrd", "boot/initramfs-virt",
           "-append", "modules=loop,squashfs,sd-mod,usb-storage,virtio_pci,virtio_blk,virtio_net quiet console=ttyS0,115200",
           "-drive", "file=alpine.iso,media=cdrom,readonly=on,format=raw,if=ide",
           "-drive", "if=none,id=data,format=raw,readonly=on,file=payload.tar",
           "-device", "virtio-blk-pci,drive=data",
           "-netdev", f"user,id=demo,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:{port}-10.0.2.15:5230",
           "-device", "virtio-net-pci,netdev=demo"]
    events = queue.SimpleQueue()
    with subprocess.Popen(cmd, cwd=vm, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        reader = threading.Thread(target=collect, args=(proc, events), daemon=True)
        reader.start()
        try:
            await asyncio.to_thread(console, proc, events)
            listeners = [tuple(c.laddr) for c in psutil.Process(proc.pid).net_connections(kind="tcp")
                         if c.status == psutil.CONN_LISTEN]
            if listeners != [("127.0.0.1", port)]:
                raise RuntimeError("端口转发范围不正确")
            case.ok("独立 Linux 虚拟机内验证 Docker 镜像 ID、只读根目录和非特权用户")
            case.note("本次使用离线 QEMU 虚拟机中的 Docker，未调用宿主机 Docker Desktop。")
            for _ in range(30):
                try:
                    async with case.client.get(f"http://127.0.0.1:{port}/", timeout=3) as response:
                        if response.status == 200 and response.content_type == "text/html":
                            break
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass
                await asyncio.sleep(.5)
            else:
                raise RuntimeError("容器服务未就绪")
            expect.set_options(timeout=45000)
            await compat_memos.exercise(case, port)
        finally:
            if proc.poll() is None:
                proc.terminate()
            await asyncio.to_thread(proc.wait, timeout=10)
            reader.join(3)
    with socket.socket() as sock:
        sock.settimeout(.5)
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError("端口转发未关闭")
    case.ok("临时机与内存盘已释放，转发端口已关闭")
