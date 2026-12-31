"""Optional Quick Tunnel for an already-bound, dedicated project guest listener."""
import asyncio
from contextlib import suppress
import os
from pathlib import Path
import re
import subprocess
import tempfile

_START_TIMEOUT = 25
_STOP_TIMEOUT = 2
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(r"https://([a-z0-9.-]{1,253})(?::(443|8443|10000))?/?", re.ASCII | re.I)
_QUICK = re.compile(rf"(?<![^\s|])(https://{_LABEL}\.trycloudflare\.com)/?(?=$|[\s|])", re.ASCII)
_RESERVED = {
    "localhost", "local", "internal", "invalid", "test", "example", "alt", "onion", "lan", "home",
    "corp", "private", "arpa", "trycloudflare.com",
}


def quick_origin(value):
    """Only an HTTPS origin issued for a temporary tunnel, without a path."""
    return isinstance(value, str) and _QUICK.fullmatch(value) is not None and not value.endswith("/")


def validate_origin(text: str) -> str:
    """Canonicalize a preconfigured guest origin without resolving or contacting it."""
    match = _ORIGIN.fullmatch(text) if isinstance(text, str) else None
    if not match:
        raise ValueError("请填写专用 HTTPS 域名，不要包含路径、账号或参数。")
    host, port = match.groups()
    host = host.lower()
    labels = host.split(".")
    if (len(labels) < 2 or any(not re.fullmatch(_LABEL, part) for part in labels)
            or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}", labels[-1])
            or any(host == name or host.endswith("." + name) for name in _RESERVED)):
        raise ValueError("请填写独立的公网域名，不支持 IP、内网域名或临时隧道域名。")
    return "https://" + host + (":" + port if port and port != "443" else "")


def _executable():
    """Only use a native executable in an absolute PATH entry, never a local batch file."""
    name = "cloudflared.exe" if os.name == "nt" else "cloudflared"
    for directory in os.get_exec_path():
        folder = Path(directory.strip('"'))
        if not folder.is_absolute() or str(folder).startswith(("\\\\", "//")) or folder == Path.cwd():
            continue
        candidate = folder / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def cloudflared_available() -> bool:
    return _executable() is not None


async def _launch(executable, port, work):
    # Explicit empty config and isolated environment avoid picking up an operator's
    # named tunnel, credentials, debugging flags, proxy rules or existing ingress.
    config = Path(work) / "config.yml"
    config.write_text("{}\n", encoding="ascii")
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "LANG", "LC_ALL") if key in os.environ}
    env.update(HOME=work, USERPROFILE=work, TEMP=work, TMP=work, TMPDIR=work)
    authority = f"127.0.0.1:{port}"
    return await asyncio.create_subprocess_exec(
        executable, "tunnel", "--config", str(config), "--no-autoupdate",
        "--metrics", "127.0.0.1:0", "--http-host-header", authority,
        "--url", "http://" + authority,
        cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


async def _stop(process):
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), _STOP_TIMEOUT)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


class QuickTunnel:
    """One owner, one fixed local guest port, one temporary public hostname."""

    def __init__(self, port: int):
        if type(port) is not int or not 21000 <= port <= 31999:
            raise ValueError("只能为栖台分配的独立访客端口开启隧道。")
        self._port = port
        self._process = None
        self._task = None
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()
        self._origin = None

    @property
    def running(self) -> bool:
        return (self._origin is not None and not self._stop.is_set()
                and self._process is not None and self._process.returncode is None)

    async def start(self) -> str:
        if self._task is not None or self._stop.is_set():
            raise ValueError("临时隧道已使用，请重新创建分享。")
        executable = _executable()
        if not executable:
            raise ValueError("未找到 cloudflared，请先安装并加入 PATH，或改用局域网分享。")
        # The owner task stays alive across caller cancellation, including the gap
        # between launching a process and receiving its handle on Windows.
        self._task = asyncio.create_task(self._run(executable))
        try:
            await asyncio.wait_for(self._ready.wait(), _START_TIMEOUT)
        except asyncio.TimeoutError:
            await self.close()
            raise ValueError("创建公网链接超时，请检查网络及 cloudflared 的连接。") from None
        except asyncio.CancelledError:
            await self.close()
            raise
        if not self.running:
            await self.close()
            raise ValueError("无法建立临时公网隧道，请检查 cloudflared 版本和网络。")
        return self._origin

    async def close(self):
        self._stop.set()
        if self._task is not None:
            await asyncio.shield(self._task)

    async def _spawn(self, executable, work):
        return await _launch(executable, self._port, work)

    async def _run(self, executable):
        try:
            with tempfile.TemporaryDirectory(prefix="qitai-tunnel-") as work:
                if self._stop.is_set():
                    return
                process = self._process = await self._spawn(executable, work)
                output = asyncio.create_task(self._consume(process.stdout))
                stop = asyncio.create_task(self._stop.wait())
                try:
                    await asyncio.wait((output, stop), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    self._stop.set()
                    stop.cancel()
                    try:
                        await _stop(process)
                    finally:
                        output.cancel()
                        await asyncio.gather(output, stop, return_exceptions=True)
        except (OSError, NotImplementedError, subprocess.SubprocessError):
            # Never return the CLI's diagnostics, paths, credentials or URLs to a visitor.
            pass
        finally:
            self._stop.set()
            self._ready.set()

    async def _consume(self, stream):
        origin = None
        connected = False
        # Drain continuously, including after registration, without retaining logs.
        while True:
            try:
                raw = await stream.readline()
            except ValueError:  # Oversized line. StreamReader has discarded it.
                continue
            if not raw:
                return
            if self._ready.is_set() or self._stop.is_set():
                continue
            line = raw.decode("utf-8", errors="replace")
            match = _QUICK.search(line)
            if match:
                origin = match[1]
            if "Registered tunnel connection" in line:
                connected = True
            # The provider prints a URL before connecting. Require both signals.
            if connected and origin:
                self._origin = origin
                self._ready.set()
