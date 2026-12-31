"""Build the Windows x64 runtime + portable ZIP from allowlisted source and pinned artifacts."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DIST = ROOT / "dist"
CACHE = DIST / "windows-cache"
MODULES = """inbox inbox_sources messages brief_sources backups catalog desktop imports library maintenance manifest mobile network offline
compatibility entry_hints operations profiles quality releases server services share_files smart static_apps tunnels share_station
sharing/__init__ sharing/protocol sharing/store sharing/origins sharing/delivery
sharing/station sharing/client sharing/source sharing/nearby sharing/publisher sharing/receiver sharing/center
visitor_http visitors visitor_service visitor_probe phone_visitors migration progress discovery distribution welcome local_ports
official official_quota feedback""".split()
RESOURCES = """
web/feedback-admin/index.html web/feedback-admin/dashboard.js web/feedback-admin/dashboard.css
sharing/assets/index.html sharing/assets/gate.js sharing/assets/gate.css web/exchange.js web/exchange.css web/welcome25.css web/diagnostics25.css
web/inbox.css web/inbox.js web/inbox-bridge.js web/inbox-admin.js web/app.js web/apple.png web/desktop.css web/desktop.js web/harbor.svg web/icon.svg web/index.html
web/manifest.webmanifest web/music.svg web/operations.js web/quality.js web/smart.js web/style.css
web/vendor/qr.js web/guide.js web/migration.js web/qitai-sync.js guest/gate.css guest/gate.js guest/index.html qa/__init__.py qa/__main__.py qa/suite.py
examples/hello/qitai.json examples/hello/public/index.html requirements.txt
""".split()
APK = "dist/Qitai-Universal.apk"
WINDOWS = Path(os.getenv("SystemRoot", r"C:\Windows"))
VERSION = re.search(r'^VERSION = "(\d+\.\d+\.\d+)"$', (ROOT / "server.py").read_text("utf-8"), re.M)[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def regular(path):
    st = path.lstat()
    return stat.S_ISREG(st.st_mode) and not (
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def cached(row, offline):
    """Never run pip or build project dependencies on the build host."""
    url, sha = row["url"], row["sha256"]
    parts = urlsplit(url)
    name = PurePosixPath(parts.path).name
    if (parts.scheme != "https" or parts.netloc not in {"www.python.org", "files.pythonhosted.org"}
            or not re.fullmatch(r"[\w.-]+\.(zip|whl)", name) or not re.fullmatch("[a-f0-9]{64}", sha)):
        raise ValueError("Unexpected entry in tools/windows/lock.json")
    path = CACHE / name
    if not path.exists():
        if offline:
            raise FileNotFoundError(f"Missing pinned dependency: {name}")
        print("Fetching", name)
        with urlopen(url, timeout=90) as stream:
            body = stream.read(48 * 1024**2)
        if hashlib.sha256(body).hexdigest() != sha:
            raise ValueError(f"Download hash mismatch: {name}")
        with path.open("xb") as stream:
            stream.write(body)
    if not regular(path) or digest(path) != sha:
        raise ValueError(f"Cached artifact hash mismatch: {name}")
    return path


def embed(folder, offline):
    """Unpack the reviewed wheel subset. None contain installers, scripts or .pth hooks."""
    CACHE.mkdir(parents=True, exist_ok=True)
    runtime = folder / "runtime"
    locks = json.loads((HERE / "lock.json").read_text("utf-8"))
    licenses = ["CPython and bundled libraries: runtime/LICENSE.txt",
                "QRCode for JavaScript: app/web/vendor/qr.js (MIT notice in header)", ""]
    for row in locks:
        path = cached(row, offline)
        wheel = path.suffix == ".whl"
        target = runtime / "Lib" / "site-packages" if wheel else runtime
        with ZipFile(path) as archive:
            names = archive.namelist()
            for name in names:
                if (name.startswith("/") or ".." in name.split("/") or "\\" in name or ":" in name
                        or name.lower().endswith(".pth") or ".data/" in name
                        or not name.endswith("/") and (target / name).exists()):
                    raise ValueError(f"Unsupported entry: {name}")
            if wheel:
                notices = [n for n in names if "license" in n.lower() or "notice" in n.lower()]
                if not notices:
                    raise ValueError(f"No license found in {path.name}")
                licenses.append(path.name)
                licenses.extend("  runtime/Lib/site-packages/" + n for n in notices)
            archive.extractall(target)
    # The presence of _pth enables isolated mode. No project directories, CWD,
    # environment-provided PYTHONPATH, user site or sitecustomize are imported.
    (runtime / "python314._pth").write_text(
        "python314.zip\n.\nLib/site-packages\n../app\n", encoding="ascii")
    (folder / "THIRD-PARTY.txt").write_text("\n".join(licenses) + "\n", encoding="utf-8")
    shutil.copyfile(HERE / "lock.json", folder / "runtime-sources.json")


def icon(folder):
    # Package the existing application artwork with Windows' PNG-in-ICO format.
    ps = WINDOWS / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {**os.environ, "QITAI_ICON": str(folder / "Qitai.ico"), "QITAI_PNG": str(ROOT / "web/apple.png")}
    subprocess.run([ps, "-NoProfile", "-NonInteractive", "-Command", r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$source = [System.Drawing.Image]::FromFile($env:QITAI_PNG)
$stream = [System.IO.File]::Create($env:QITAI_ICON)
$out = [System.IO.BinaryWriter]::new($stream)
$images = @()
try {
  $sizes = @(16,32,48,256)
  $out.Write([uint16]0)
  $out.Write([uint16]1)
  $out.Write([uint16]$sizes.Length)
  $offset = 6 + 16 * $sizes.Length
  foreach ($size in $sizes) {
    $temp = [System.IO.MemoryStream]::new()
    $image = [System.Drawing.Bitmap]::new($source, $size, $size)
    try {
      $image.Save($temp,[System.Drawing.Imaging.ImageFormat]::Png)
      $images += ,$temp.ToArray()
      $out.Write([byte]($size % 256))
      $out.Write([byte]($size % 256))
      $out.Write([uint16]0)
      $out.Write([uint16]1)
      $out.Write([uint16]32)
      $out.Write([int]$temp.Length)
      $out.Write([int]$offset)
      $offset += $temp.Length
    } finally { $image.Dispose(); $temp.Dispose() }
  }
  foreach ($bytes in $images) { $out.Write([byte[]]$bytes) }
} finally { $out.Dispose(); $source.Dispose() }
"""], env=env, check=True)


def launcher(folder):
    icon(folder)
    source = folder.parent / "Launcher.cs"
    text = (HERE / "Launcher.cs").read_text("utf-8")
    source.write_text(text.replace('AssemblyVersion("0.0.0.0")', f'AssemblyVersion("{VERSION}.0")'),
                      encoding="utf-8-sig")
    csc = WINDOWS / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/debug-",
                    "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll", f"/win32icon:{folder / 'Qitai.ico'}",
                    f"/out:{folder / 'Qitai.exe'}", source], check=True)


def application(folder, trial):
    app = folder / "app"
    files = [*(name + ".py" for name in MODULES), *RESOURCES]
    if not trial:
        files.append(APK)
        # The universal artifact has its own package and a built-in UI. Do not
        # accept a substituted private per-instance APK with another name.
        with ZipFile(ROOT / APK) as archive:
            if ("cn.qitai.universal".encode("utf-16le") not in archive.read("AndroidManifest.xml")
                    or b"qitai-universal" not in archive.read("classes.dex")
                    or "assets/builtin.zip" not in archive.namelist()
                    or archive.read("assets/universal-version.txt").decode("ascii").strip() != VERSION
                    or archive.read("assets/qitai-sync.js") != (ROOT / "web/qitai-sync.js").read_bytes()):
                raise ValueError("Expected the universal app, not an instance-specific APK")
    for name in files:
        src, dest = ROOT / name, app / name
        if not regular(src) or src.resolve() != src:
            raise ValueError(f"Source must be a regular file without redirects: {name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    shutil.copyfile(HERE / "qitai_windows.py", app / "qitai_windows.py")
    shutil.copyfile(HERE / "FirstRun.txt", folder / "FirstRun.txt")
    shutil.copyfile(ROOT / "docs/public-service.md", folder / "Public-Service.md")
    shutil.copyfile(HERE / "Qitai-Station.cmd", folder / "Qitai-Station.cmd")
    for name in ("LICENSE", "PRIVACY.md", "SECURITY.md"):
        shutil.copyfile(ROOT / name, folder / name)


def verify(folder):
    check = """
import sys
from pathlib import Path
import aiohttp, cryptography, psutil, desktop, server, qitai_windows, network, share_station
import visitor_probe, official, official_quota
from sharing.station import ASSETS
assert all((ASSETS / name).is_file() for name in ("index.html", "gate.css", "gate.js"))
assert all((desktop.ROOT / "web" / name).is_file() for name in ("exchange.js", "exchange.css"))
from cryptography.hazmat.primitives.asymmetric import ec
assert desktop.BUNDLED and desktop.LAUNCHER.is_file()
assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert all(Path(p).resolve().is_relative_to(desktop.ROOT.parent) for p in sys.path)
assert ec.generate_private_key(ec.SECP256R1()).key_size == 256
assert psutil.Process().pid > 0
print('Embedded runtime', sys.version.split()[0], 'aiohttp', aiohttp.__version__,
      'cryptography', cryptography.__version__, 'psutil', psutil.__version__)
"""
    subprocess.run([folder / "runtime/python.exe", "-B", "-I", "-X", "utf8", "-c", check], check=True)
    for path in folder.rglob("*"):
        if (path.name.lower() in {".state", ".git", "library.json", "profiles.json", "__pycache__", "password.txt"}
                or path.suffix.lower() in {".p12", ".pem", ".kdb", ".log", ".key", ".jks", ".keystore"}
                or path.suffix.lower() == ".apk" and path.relative_to(folder).as_posix() != "app/" + APK):
            raise ValueError(f"Unexpected private input: {path.name}")


def publish(work, output, trial):
    # Use a fresh staging directory. Never merge output with a previous build,
    # which may contain local files manually placed there by the user.
    tree = output / "Qitai"
    if tree.exists():
        if (tree.resolve() != tree or not (tree / "runtime-sources.json").is_file()
                or not (tree / "app/qitai_windows.py").is_file()):
            raise FileExistsError(f"Select an empty build location, leaving {tree} alone")
        prior = output / time.strftime("previous-%Y%m%d-%H%M%S")
        tree.rename(prior)
        print("Previous build kept at", prior)
    (work / "Qitai").rename(tree)
    print("Staged", tree)
    if trial:
        return
    archive = work / "Qitai-Windows-x64.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=7) as bundle:
        for item in sorted(tree.rglob("*")):
            if item.is_file():
                bundle.write(item, item.relative_to(output).as_posix())
    with ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("ZIP CRC verification failed")
    final = DIST / archive.name
    archive.replace(final)
    print("Portable", final, final.stat().st_size, "bytes", digest(final))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use only validated dist/windows-cache files")
    parser.add_argument("--trial", action="store_true", help="Test desktop without embedding an APK or shipping")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Build on Windows x64 with the inbox .NET Framework compiler")
    output = DIST / ("windows-trial" if args.trial else "windows")
    output.mkdir(exist_ok=True, parents=True)
    if output.resolve() != output:
        raise ValueError(f"Build location must be a local directory: {output}")
    with tempfile.TemporaryDirectory(prefix="build-", dir=output) as tmp:
        work = Path(tmp)
        folder = work / "Qitai"
        folder.mkdir()
        application(folder, args.trial)
        embed(folder, args.offline)
        launcher(folder)
        verify(folder)
        publish(work, output, args.trial)


if __name__ == "__main__":
    main()
