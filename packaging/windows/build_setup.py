"""Build the per-user Windows installer. Requires no additional Python packages."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUNDLE = ROOT / "dist/windows/Qitai"
OUTPUT = ROOT / "dist/Qitai-Setup-x64.exe"
INVENTORY = ".qitai-installed"
REMOVE = "Uninstall.exe"


def version():
    source = (ROOT / "server.py").read_text(encoding="utf-8")
    return re.search(r'^VERSION\s*=\s*"(\d+\.\d+\.\d+)"', source, re.M)[1]


def check_file(path, name):
    # Never dereference directory junctions under an externally supplied staging tree.
    attrs = getattr(path.lstat(), "st_file_attributes", 0)
    if path.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Link in staging tree: {name}")
    if path.name.lower() in {".state", ".git", ".env", "__pycache__", "library.json",
                              "profiles.json", "password.txt", "signing-key.pem", "local.properties",
                              "uninstall.exe", INVENTORY} or path.suffix.lower() in {
                              ".p12", ".jks", ".keystore", ".key", ".pfx", ".pyc", ".bak", ".pem", ".log"}:
        raise ValueError(f"Unexpected local file: {name}")
    # The desktop only ships the official client modules. Never package an
    # operator's credential directory or the independently deployed controller.
    if name.casefold() in {"control", "official", "app/control", "app/official"}:
        raise ValueError(f"Unexpected server data in desktop package: {name}")
    if path.suffix.lower() == ".apk" and name != "app/dist/Qitai-Universal.apk":
        raise ValueError(f"Unexpected APK: {name}")
    if name != "." and any(part.endswith((" ", ".")) or
                           any(c in part for c in '\\:\n\r*?"<>|') or part in ("", ".", "..")
                           for part in name.split("/")):
        raise ValueError(f"Unsafe package name: {name}")


def entries(source, root=None):
    root = root or source
    check_file(source, source.relative_to(root).as_posix())
    for path in sorted(source.iterdir()):
        name = path.relative_to(root).as_posix()
        check_file(path, name)
        if path.is_dir():
            yield from entries(path, root)
        elif path.is_file():
            yield name, path
        else:
            raise ValueError(f"Invalid package entry: {name}")


def compile_exe(work, out, source, release, archive=None, *, qa=False):
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.is_file():
        raise RuntimeError("Install Windows .NET Framework 4.8 with the x64 C# compiler.")
    args = [str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
            "/codepage:65001", "/warnaserror+", "/out:" + str(out),
            "/r:System.IO.Compression.dll", "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll", "/win32manifest:" + str(HERE / "setup.manifest")]
    icon = source / "Qitai.ico"
    if icon.is_file():
        args.append("/win32icon:" + str(icon))
    digest = ""
    if qa:
        args.append("/define:ISOLATED")
    if archive:
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        args.append("/resource:" + str(archive) + ",Qitai.Payload")
    else:
        args.append("/define:REMOVE")
    generated = work / "Build.cs"
    generated.write_text(
        f'[assembly: System.Reflection.AssemblyVersion("{release}.0")]\n'
        f'[assembly: System.Reflection.AssemblyFileVersion("{release}.0")]\n'
        '[assembly: System.Reflection.AssemblyProduct("Qitai")]\n'
        f'internal static class Build {{ public const string Version="{release}", Digest="{digest}"; }}\n',
        encoding="utf-8",
    )
    args.extend([str(HERE / "Setup.cs"), str(generated)])
    subprocess.run(args, check=True, cwd=work)


def build(source, output, *, qa=False, release=None):
    release = release or version()
    if output.suffix.lower() != ".exe":
        raise ValueError("Installer output must be an EXE")
    if not re.fullmatch(r"\d+\.\d+\.\d+", release):
        raise ValueError("Invalid release version")
    files = list(entries(source))
    if not (source / "Qitai.exe").is_file() or not (source / "app").is_dir() or not (source / "runtime").is_dir():
        raise ValueError("Build dist/windows/Qitai first")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Output must be outside the application tree")
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="qitai-build-") as tmp:
        work = Path(tmp).resolve()
        uninstaller = work / REMOVE
        compile_exe(work, uninstaller, source, release, qa=qa)
        payload = work / "payload.zip"
        manifest = ["Qitai-Install/1 " + release]
        names = set()
        with ZipFile(payload, "w") as z:
            for name, path in files + [(REMOVE, uninstaller)]:
                if name.casefold() in names:
                    raise ValueError(f"Duplicate file: {name}")
                names.add(name.casefold())
                body = path.read_bytes()
                z.writestr(ZipInfo(name), body, compress_type=ZIP_DEFLATED)
                manifest.append(hashlib.sha256(body).hexdigest() + " " + name)
            z.writestr(ZipInfo(INVENTORY), "\n".join(manifest).encode("utf-8"))
        setup = work / "Qitai-Setup-x64.exe"
        compile_exe(work, setup, source, release, payload, qa=qa)
        os.replace(setup, output)
    print(f"{output} · v{release} · {len(names)} files · {output.stat().st_size:,} bytes")
    print("SHA256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=BUNDLE)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    opts = parser.parse_args()
    build(opts.source.absolute(), opts.out.absolute())
