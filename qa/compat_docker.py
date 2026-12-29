"""Run the pinned Memos image only on an explicitly local Linux Docker engine."""
import asyncio
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile

from qa import compat_memos

PROJECT = "Memos · Docker"
URL = compat_memos.URL
REVISION = compat_memos.REVISION
LICENSE = compat_memos.LICENSE
# Multi-architecture OCI index published for neosmemo/memos:26.11.3.
IMAGE = "docker.io/neosmemo/memos@sha256:544d36b5f2a0747addb16e320bd601fddf626e29d71ddcbd371c3443c2636274"


def command(argv, timeout=20):
    try:
        result = subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
            env={k: v for k, v in os.environ.items() if k.upper() not in
                 {"DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_AUTH_CONFIG", "DOCKER_CONFIG",
                  "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}} if "--host" in argv else None,
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError("Docker 操作超时，请检查本机引擎状态") from None
    if result.returncode:
        raise RuntimeError("Docker 操作失败，请检查本机 Linux 引擎、锁定镜像和可用资源")
    return result.stdout.strip()


def local_cli(config):
    exe = shutil.which("docker")
    if not exe:
        raise RuntimeError("未找到 Docker CLI")
    host = os.environ.get("DOCKER_HOST") or command(
        [exe, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
    if not (re.fullmatch(r"unix:///[^/].*", host) or re.fullmatch(r"npipe:////\./pipe/[\w.-]+", host)):
        raise RuntimeError("仅支持本机 Unix 套接字或 Windows 命名管道，拒绝远程引擎")
    # Keep registry credentials and credential helpers out of the public image pull.
    cli = [exe, "--config", str(config), "--host", host]
    if command(cli + ["version", "--format", "{{.Server.Os}}"]) != "linux":
        raise RuntimeError("请使用本机 Linux 容器引擎")
    return cli


def prepare(cache: Path):
    with tempfile.TemporaryDirectory(dir=cache) as config:
        cli = local_cli(config)
        command(cli + ["image", "pull", IMAGE], timeout=300)
        command(cli + ["image", "inspect", "--format", "{{.Id}}", IMAGE])
    (cache / "image.txt").write_text(IMAGE + "\n", encoding="ascii")


async def run(case):
    if (case.cache / "image.txt").read_text("ascii").strip() != IMAGE:
        raise ValueError("缓存中的 Docker 镜像记录不匹配")
    if (case.cache / "vm").is_dir():
        from qa import compat_guest
        return await compat_guest.run(case)
    config = case.tmp / "docker-client"
    config.mkdir()
    cli = await asyncio.to_thread(local_cli, config)

    async def docker(*args):
        return await asyncio.to_thread(command, cli + list(args), 60)

    name = "qitai-qa-memos-" + secrets.token_hex(12)
    port = case.port()
    cid = await docker(
        "container", "create", "--pull=never", "--name", name, "--read-only",
        "--user", "10001:10001", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--tmpfs", "/var/opt/memos:rw,nosuid,nodev,noexec,uid=10001,gid=10001,mode=0700,size=64m",
        "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,mode=1777,size=16m",
        "--publish", f"127.0.0.1:{port}:5230", IMAGE)
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise RuntimeError("Docker 未返回可验证的容器编号")
    try:
        await docker("container", "start", cid)
        if await docker("container", "port", cid, "5230/tcp") != f"127.0.0.1:{port}":
            raise RuntimeError("容器端口绑定异常")
        case.ok("固定摘要镜像离线启动，非特权用户、临时数据、端口仅绑定本机")
        await compat_memos.exercise(case, port)
    finally:
        await docker("container", "rm", "--force", "--volumes", cid)
    case.ok("仅清理本次创建的测试容器和临时存储")
