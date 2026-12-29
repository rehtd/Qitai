"""Exercise the upstream rembg HTTP API on CPU with a synthetic input."""
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import ProxyHandler, build_opener

PROJECT = "rembg"
URL = "https://github.com/danielgatis/rembg"
REVISION = "9983c96b79c7a16dce60ca694b3561ebfe163f47"
LICENSE = "MIT"
_MODEL = "u2netp.onnx"
_MODEL_SHA = "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8"


def _python(cache):
    return cache / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _model(path):
    if not path.is_file() or path.stat().st_size != 4574861 or hashlib.sha256(path.read_bytes()).hexdigest() != _MODEL_SHA:
        raise RuntimeError("U2NETP 模型缺失或校验失败，请重新准备 AI 测试缓存。")


def prepare(cache: Path):
    """Explicit download step only. Keep Git, pip and all user directories private."""
    if sys.version_info[:2] not in {(3, 12), (3, 13), (3, 14)}:
        raise RuntimeError("rembg 兼容测试需要 Python 3.12 至 3.14 和对应的二进制依赖。")
    cache = cache.resolve()
    if any(cache.iterdir()):
        raise ValueError("AI 测试准备需要空目录。")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE"}}
    home = cache / "setup"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMPDIR", "TMP", "TEMP", "XDG_CACHE_HOME"):
        env[key] = str(home)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               PIP_CONFIG_FILE=os.devnull, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")

    def command(*args, output=False):
        call = subprocess.run(args, cwd=cache, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if output else None, check=True, timeout=600)
        if output:
            return call.stdout.decode("ascii").strip()

    git = ("git", "-c", "credential.helper=", "-c", "core.autocrlf=false")
    command(*git, "clone", "--depth=1", "--no-checkout", URL + ".git", "repo")
    git += ("-C", "repo")
    if command(*git, "rev-parse", "HEAD", output=True) != REVISION:
        command(*git, "fetch", "--depth=1", "origin", REVISION)
    command(*git, "checkout", "--detach", REVISION)
    if command(*git, "rev-parse", "HEAD", output=True) != REVISION:
        raise RuntimeError("rembg 检出版本与测试版本不符。")
    request = build_opener(ProxyHandler({}))
    with request.open(f"{URL}/releases/download/v0.0.0/{_MODEL}", timeout=90) as response:
        (cache / _MODEL).write_bytes(response.read(4574862))
    _model(cache / _MODEL)
    command(sys.executable, "-I", "-B", "-m", "venv", "venv")
    command(str(_python(cache)), "-I", "-B", "-m", "pip", "--disable-pip-version-check", "install",
            "--index-url", "https://pypi.org/simple", "--require-hashes", "--only-binary=:all:",
            "--no-cache-dir", "--no-compile", "-r", str(Path(__file__).resolve().with_suffix(".txt")))


# Run the unmodified entry point with isolated Python imports. The upstream
# server also supports URL input and on-demand models. Fail such downloads in
# this local-only test, even if a future change omits the multipart model field.
_LOCAL_ONLY = """
import os, runpy, sys

def offline(event, args):
    if event in ("urllib.Request", "socket.sendto"):
        raise PermissionError("network client disabled during local inference")
    if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
        raise PermissionError("external name resolution disabled")
    # Windows asyncio builds socketpair() from a temporary loopback listener.
    if event in ("socket.connect", "socket.bind") and isinstance(args[1], tuple) and args[1][0] != "127.0.0.1":
        raise PermissionError("loopback only")

sys.addaudithook(offline)
sys.argv.pop(0)
sys.path.insert(0, os.path.dirname(sys.argv[0]))
runpy.run_path(sys.argv[0], run_name="__main__")
"""

# A fixed canvas fixture has no user content. Check alpha in both the subject
# and the background so an unchanged PNG or empty mask cannot pass.
_SAMPLE = """() => {
    const c = document.createElement('canvas');
    c.width = c.height = 192;
    const g = c.getContext('2d');
    g.fillStyle = '#fafafa';
    g.fillRect(0, 0, 192, 192);
    g.fillStyle = '#d84315';
    g.beginPath();
    g.arc(96, 96, 53, 0, Math.PI * 2);
    g.fill();
    return c.toDataURL('image/png').split(',')[1];
}"""

_INFER = """async input => {
    const file = new Blob([Uint8Array.from(atob(input), c => c.charCodeAt(0))], {type:'image/png'});
    const body = new FormData();
    body.append('model', 'u2netp');
    body.append('file', file, 'sample.png');
    const r = await fetch('/api/remove', {
        method:'POST', body, mode:'same-origin', redirect:'error', signal:AbortSignal.timeout(60000)
    });
    if (r.status !== 200 || !r.headers.get('content-type')?.startsWith('image/png'))
        throw new Error('rembg POST /api/remove HTTP ' + r.status);
    const blob = await r.blob();
    const result = await createImageBitmap(blob);
    if (result.width !== 192 || result.height !== 192) throw new Error('unexpected PNG size');
    const c = document.createElement('canvas');
    c.width = c.height = 192;
    const g = c.getContext('2d');
    g.drawImage(result, 0, 0);
    result.close();
    const data = g.getImageData(0, 0, 192, 192).data;
    const alpha = (x, y) => data[(192*y+x)*4+3];
    const center = alpha(96, 96);
    const corners = Math.max(alpha(4, 4), alpha(4, 187), alpha(187, 4), alpha(187, 187));
    const png = await new Promise(resolve => {
        const file = new FileReader();
        file.onload = () => resolve(file.result.split(',')[1]);
        file.readAsDataURL(blob);
    });
    return {center, corners, png};
}"""


async def run(case):
    cache = case.cache.resolve()
    tmp = case.tmp.resolve()
    _model(cache / _MODEL)
    shutil.copyfile(cache / _MODEL, tmp / _MODEL)
    port = case.port()
    args = [str(_python(cache)), "-I", "-B", "-c", _LOCAL_ONLY,
            str(cache / "repo/rembg.py"), "s", "--no-ui", "--host", "127.0.0.1", "--port", str(port),
            "--threads", "1", "--max-sessions", "1"]
    env = dict(U2NET_HOME=str(tmp), NUMBA_DISABLE_JIT="1", NUMBA_NUM_THREADS="1",
               NUMBA_CACHE_DIR=str(tmp / "jit"), OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               OTEL_SDK_DISABLED="true")
    async with case.process(args, cwd=tmp, env=env):
        await case.wait_port(port, timeout=90)
        # The --no-ui root returns 404. Use the real schema instead of Swagger's remote CDN assets.
        path = "/openapi.json"
        desktop, phone = await case.service(port, path=path)
        guest = await case.guest(path=path)
        sample = await desktop.evaluate(_SAMPLE)
        (case.out / "input.png").write_bytes(base64.b64decode(sample))
        baseline = None
        for label, page in (("电脑", desktop), ("配对手机", phone), ("访客", guest)):
            result = await page.evaluate(_INFER, sample)
            if result["center"] < 230 or result["corners"] > 25:
                raise RuntimeError(f"{label}抠图结果未能区分前景和背景。")
            image = base64.b64decode(result["png"])
            if baseline is None:
                baseline = image
                (case.out / "cutout.png").write_bytes(image)
            elif image != baseline:
                raise RuntimeError(f"{label}收到的 PNG 与电脑直连结果不一致。")
            case.ok(f"{label}通过 multipart 上传合成图，U2NETP 返回 192×192 透明 PNG")
        case.images.extend(["input.png", "cutout.png"])
        case.ok("手机与访客的推理结果与电脑直连逐字节相同")
        await case.detach()
