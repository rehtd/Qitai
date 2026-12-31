"""Build and verify a signed Qitai Android package with local SDK tools only."""
import argparse
import base64
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree
import zipfile

ANDROID = Path(__file__).resolve().parent
ROOT = ANDROID.parent
MANIFEST = ANDROID / "AndroidManifest.xml"
_manifest = ElementTree.parse(MANIFEST).getroot()
_android = "{http://schemas.android.com/apk/res/android}"
PACKAGE = _manifest.attrib["package"]
SHELL_VERSION = int(_manifest.attrib[_android + "versionCode"])
SHELL_NAME = _manifest.attrib[_android + "versionName"]
MIN_SDK = int(_manifest.find("uses-sdk").attrib[_android + "minSdkVersion"])
UNIVERSAL_PACKAGE = "cn.qitai.universal"
UNIVERSAL_VERSION = SHELL_NAME
UNIVERSAL_CODE = 14
COMPILE_SDK = 36
EXE = ".exe" if os.name == "nt" else ""


def local_paths(path=ANDROID / "local.properties"):
    """Read optional path overrides, including Android Studio's escaped Windows sdk.dir."""
    result = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key.strip() in {"sdk.dir", "java.home", "studio.dir", "org.json.jar"} and value.strip():
                value = value.strip().replace(r"\:", ":").replace("\\\\", "\\")
                result[key.strip()] = path.parent / Path(value).expanduser()
    return result


def configured(paths, key, *variables):
    for name in variables:
        if os.environ.get(name):
            yield Path(os.environ[name]).expanduser()
    if key in paths:
        yield paths[key]


def studios(paths):
    yield from configured(paths, "studio.dir", "ANDROID_STUDIO")
    if os.name == "nt":
        if os.environ.get("ProgramFiles"):
            yield Path(os.environ["ProgramFiles"]) / "Android/Android Studio"
        if os.environ.get("LOCALAPPDATA"):
            yield Path(os.environ["LOCALAPPDATA"]) / "Programs/Android Studio"
    elif sys.platform == "darwin":
        yield Path("/Applications/Android Studio.app/Contents")
    else:
        yield Path("/opt/android-studio")
        yield Path.home() / "android-studio"


def find_jdk(paths):
    homes = list(configured(paths, "java.home", "JAVA_HOME"))
    javac = shutil.which("javac")
    if javac:
        homes.append(Path(javac).resolve().parents[1])
    for studio in studios(paths):
        homes.extend((studio / "jbr/Contents/Home", studio / "jbr"))
    for home in homes:
        if all((home / "bin" / (tool + EXE)).is_file() for tool in ("javac", "java", "keytool")):
            return home / "bin"
    raise SystemExit("JDK not found. Set JAVA_HOME or java.home in android/local.properties.")


def sdk_roots(paths):
    yield from configured(paths, "sdk.dir", "ANDROID_HOME", "ANDROID_SDK_ROOT")
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        yield local / "Android/Sdk"
    elif sys.platform == "darwin":
        yield Path.home() / "Library/Android/sdk"
    else:
        yield Path.home() / "Android/Sdk"
        yield Path("/opt/android-sdk")
        yield Path("/usr/lib/android-sdk")


def toolchain():
    paths = local_paths()
    jdk = find_jdk(paths)
    for sdk in sdk_roots(paths):
        platform = sdk / f"platforms/android-{COMPILE_SDK}/android.jar"
        if not platform.is_file():
            continue
        versions = [p for p in (sdk / "build-tools").glob("*") if re.fullmatch(r"\d+\.\d+\.\d+", p.name)]
        for tools in sorted(versions, key=lambda p: tuple(map(int, p.name.split("."))), reverse=True):
            if all((tools / name).is_file() for name in ("aapt2" + EXE, "zipalign" + EXE,
                   "lib/d8.jar", "lib/apksigner.jar", "core-lambda-stubs.jar")):
                return jdk, platform, tools
    raise SystemExit(f"Set ANDROID_HOME or sdk.dir in android/local.properties to an SDK with "
                     f"platforms/android-{COMPILE_SDK} and build-tools.")


def run(*cmd, cwd=None):
    # Use executables directly. No batch shell, global environment edits or Gradle downloads.
    subprocess.run(list(map(str, cmd)), check=True, stdin=subprocess.DEVNULL, cwd=cwd)


def signing_files(data, jdk):
    folder = data / "android"
    key, password = folder / "qitai.p12", folder / "password.txt"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.resolve() != folder or key.is_symlink() or password.is_symlink():
        raise SystemExit("The local signing files must not be symbolic links.")
    if key.is_file() and password.is_file():
        return key, password
    if key.exists() or password.exists():
        raise SystemExit("Incomplete signing identity. Restore both original files in the signing directory.")
    # Keep the secret out of process arguments, output, source code and the APK.
    # Exclusive creation also prevents concurrent builds from replacing a signing identity.
    with password.open("x", encoding="ascii") as stream:
        os.chmod(password, 0o600)
        stream.write(secrets.token_urlsafe(36) + "\n")
    try:
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            tmp = Path(scratch) / "new.p12"
            run(jdk / ("keytool" + EXE), "-genkeypair", "-noprompt", "-keystore", tmp,
                "-storetype", "PKCS12", "-storepass:file", password, "-keypass:file", password,
                "-alias", "qitai", "-keyalg", "RSA", "-keysize", "3072", "-validity", "10000",
                "-dname", "CN=Qitai Local Android")
            os.chmod(tmp, 0o600)
            tmp.rename(key)
    except BaseException:
        if not key.exists():
            password.unlink(missing_ok=True)
        raise
    return key, password


def universal_manifest(work):
    """Distinct launcher and deep link. Resource and source packages remain unchanged."""
    root = ElementTree.parse(MANIFEST).getroot()
    root.set("package", UNIVERSAL_PACKAGE)
    root.set(_android + "versionCode", str(UNIVERSAL_CODE))
    root.set(_android + "versionName", UNIVERSAL_VERSION)
    app = root.find("application")
    app.set(_android + "label", "栖台")
    for child in list(app):
        if child.tag == "provider" or child.get(_android + "name") == ".MoveActivity":
            app.remove(child)
    for component in app:
        name = component.get(_android + "name", "")
        if name.startswith("."):
            component.set(_android + "name", PACKAGE + name)
    for activity in app.findall("activity"):
        if activity.get(_android + "name", "").endswith(".ReceivedActivity"):
            activity.set(_android + "label", "栖台 · 接收分享")
    app.find("activity/intent-filter/data").set(_android + "scheme", "qitai-universal")
    path = work / "AndroidManifest.xml"
    ElementTree.register_namespace("android", _android[1:-1])
    ElementTree.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def recipient_digest(apk):
    """Use an already trusted release APK. The publisher's private key is never needed."""
    apk = Path(apk).resolve(strict=True)
    if not apk.is_file() or apk.suffix.lower() != ".apk":
        raise ValueError("请选择已核对来源的新版栖台 APK。")
    jdk, _, tools = toolchain()
    result = subprocess.run([jdk/("java"+EXE), "-Duser.language=en", "-Duser.country=US", "-jar",
                             tools/"lib/apksigner.jar", "verify", "--print-certs", apk],
                            check=True, capture_output=True, timeout=45)
    matches = re.findall(rb"Signer #\d+ certificate SHA-256 digest: ([0-9A-Fa-f]{64})", result.stdout)
    manifest = subprocess.run([tools/("aapt2"+EXE), "dump", "badging", apk],
                              capture_output=True, check=True, timeout=45).stdout
    package = re.search(rb"package: name='cn\.qitai\.universal' versionCode='(\d+)'", manifest)
    if len(matches) != 1 or not package or int(package[1]) < 8:
        raise ValueError("接收端必须是有效签名的栖台统一客户端 V2.3 或更新版。")
    return matches[0].decode("ascii").lower()


def migration_manifest(work):
    root = ElementTree.parse(MANIFEST).getroot()
    app = root.find("application")
    app.set(_android + "label", "栖台升级助手")
    # The released client alone should receive new Android Sharesheet intents.
    for activity in app.findall("activity"):
        if activity.get(_android+"name") == ".ReceivedActivity":
            activity.set(_android+"exported", "false")
            for entry in activity.findall("intent-filter"):
                activity.remove(entry)
    path = work / "migration-manifest.xml"
    ElementTree.register_namespace("android", _android[1:-1])
    ElementTree.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def validate_publisher(info):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from urllib.parse import urlsplit
    url, pin = info["url"].rstrip("/"), info["publicKey"]
    if (not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~-]+)*", url)
            or len(url) > 512 or urlsplit(url).port == 0 or not urlsplit(url).hostname
            or any(part in (".","..") for part in urlsplit(url).path.split("/"))):
        raise ValueError("需要独立 HTTPS 更新目录")
    key = serialization.load_der_public_key(base64.b64decode(pin, validate=True))
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("发行方公钥格式错误")
    return url, pin


def publisher_config(path):
    if not path:
        return "", ""
    import json
    return validate_publisher(json.loads(Path(path).read_text("utf-8")))


def generate(generated, assets, data, *, universal=False, recipient=None, publisher=None, publisher_floor=0):
    # Publisher counters are independent of both the APK and paired desktop.
    if (type(publisher_floor) is not int or not 0 <= publisher_floor < 2**31 - UNIVERSAL_CODE
            or publisher_floor and not (universal and publisher)):
        raise ValueError("发行方版本下限需要正确的版本计数和公开发行目录。")
    sys.path.insert(0, str(ROOT))
    from releases import Releases, _snapshot
    if universal:
        # No server state or local release keys may enter this public build.
        public = ""
        version = UNIVERSAL_CODE
        (assets / "universal-version.txt").write_text(UNIVERSAL_VERSION, encoding="ascii")
        bundle = _snapshot(ROOT / "web")
    else:
        rel = Releases(data, ROOT / "web")
        public = rel.public_key()
        if not base64.b64decode(public, validate=True):
            raise ValueError("Empty release verification key")
        version = rel.status()["version"]
        if type(version) is not int or not 0 <= version < 2**31:
            raise ValueError("Invalid published version")
        bundle = rel.bundle(version)
    (assets / "builtin.zip").write_bytes(bundle)
    shutil.copyfile(ROOT / "web/qitai-sync.js", assets / "qitai-sync.js")
    package = generated.joinpath(*PACKAGE.split("."))
    package.mkdir(exist_ok=True, parents=True)
    target = recipient_digest(recipient) if recipient and not universal else ""
    feed, signer = publisher_config(publisher if universal else None)
    (package / "BuildInfo.java").write_text(
        f'package {PACKAGE};\n'
        'final class BuildInfo {\n'
        f'    static final String MOVE_CERT = "{target}";\n'
        f'    static final String FEED = "{feed}";\n'
        f'    static final String FEED_KEY = "{signer}";\n'
        f'    static final int FEED_FLOOR = {publisher_floor};\n'
        f'    static final boolean UNIVERSAL = {str(universal).lower()};\n'
        f'    static final String SHELL_NAME = "{SHELL_NAME}";\n'
        f'    static final String UNIVERSAL_VERSION = "{UNIVERSAL_VERSION}";\n'
        f'    static final String UPDATE_KEY = "{public}";\n'
        f'    static final int BUILTIN_VERSION = {version};\n'
        f'    static final int SHELL_VERSION = {SHELL_VERSION};\n'
        '}\n', encoding="ascii")
    return version, bundle


def build(data, out, *, universal=False, recipient=None, publisher=None, publisher_floor=0):
    if universal and (data.resolve() == (ROOT / ".state").resolve()
                      or out.resolve() == (ROOT / "dist/Qitai.apk").resolve()):
        raise SystemExit("Use a separate signing directory and APK for universal builds.")
    if recipient:
        required = (data/"android/qitai.p12", data/"android/password.txt", data/"mobile/signing-key.pem")
        if not all(x.is_file() and not x.is_symlink() for x in required):
            raise SystemExit("迁移助手需要旧版原始签名和电脑身份。缺失时请先恢复备份。")
        if out.resolve() == Path(recipient).resolve():
            raise SystemExit("迁移助手不能覆盖正式客户端。")
    if out.suffix.lower() != ".apk":
        raise SystemExit("--out must name an .apk file")
    jdk, platform, tools = toolchain()
    java = jdk / ("java" + EXE)
    aapt = tools / ("aapt2" + EXE)
    align = tools / ("zipalign" + EXE)
    signer = tools / "lib/apksigner.jar"
    out.parent.mkdir(exist_ok=True, parents=True)
    data.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="qitai-", dir=out.parent) as scratch:
        work = Path(scratch)
        assets, gen, classes, dex = (work / d for d in ("assets", "gen", "classes", "dex"))
        for folder in (assets, gen, classes, dex):
            folder.mkdir()
        version, bundle = generate(gen, assets, data, universal=universal, recipient=recipient,
                                   publisher=publisher, publisher_floor=publisher_floor)
        manifest = universal_manifest(work) if universal else migration_manifest(work) if recipient else MANIFEST
        resources, unsigned = work / "resources.zip", work / "unsigned.apk"
        aligned, signed = work / "aligned.apk", work / "signed.apk"
        # Some Windows SDK tools misread non-ASCII absolute asset paths. Keep their
        # input and output names relative to the scratch directory, including on CI.
        if manifest.parent != work:
            shutil.copyfile(manifest, work / manifest.name)
        shutil.copytree(ANDROID / "res", work / "res")
        sdk_jar = platform
        if os.name == "nt" and not str(platform).isascii():
            shutil.copyfile(platform, work / platform.name)
            sdk_jar = platform.name
        run(aapt, "compile", "--dir", "res", "-o", resources.name, cwd=work)
        run(aapt, "link", "-o", unsigned.name, "--manifest", manifest.name, "--custom-package", PACKAGE,
            "-I", sdk_jar, "--java", gen.name, "-A", assets.name, "-0", "zip", resources.name, cwd=work)
        sources = sorted((ANDROID / "src").rglob("*.java")) + sorted(gen.rglob("*.java"))
        boot = os.pathsep.join(map(str, (platform, tools / "core-lambda-stubs.jar")))
        run(jdk / ("javac" + EXE), "-g:source,lines", "-encoding", "UTF-8", "-proc:none",
            "-source", "8", "-target", "8", "-Xlint:-options", "-bootclasspath", boot,
            "-classpath", classes, "-d", classes, *sources)
        archive = work / "classes.jar"
        with zipfile.ZipFile(archive, "w") as jar:
            for compiled in sorted(classes.rglob("*.class")):
                jar.write(compiled, compiled.relative_to(classes).as_posix())
        run(java, "-cp", tools / "lib/d8.jar", "com.android.tools.r8.D8", "--release",
            "--min-api", MIN_SDK, "--lib", platform, "--output", dex, archive)
        with zipfile.ZipFile(unsigned, "a") as apk:
            for classes_dex in sorted(dex.glob("classes*.dex")):
                apk.write(classes_dex, classes_dex.name)
        run(align, "4", unsigned.name, aligned.name, cwd=work)
        key, password = signing_files(data, jdk)
        run(java, "-jar", signer, "sign", "--ks", key, "--ks-type", "PKCS12",
            "--ks-key-alias", "qitai", "--ks-pass", f"file:{password}",
            "--v1-signing-enabled", "false", "--v2-signing-enabled", "true",
            "--v3-signing-enabled", "true", "--v4-signing-enabled", "false", "--out", signed, aligned)
        run(java, "-jar", signer, "verify", "--verbose", signed)
        run(align, "-c", "4", signed.name, cwd=work)
        with zipfile.ZipFile(signed) as apk:
            expected = {"assets/builtin.zip": bundle,
                        "assets/qitai-sync.js": (ROOT / "web/qitai-sync.js").read_bytes()}
            if universal:
                expected["assets/universal-version.txt"] = UNIVERSAL_VERSION.encode("ascii")
            if ("classes.dex" not in apk.namelist()
                    or sorted(n for n in apk.namelist() if n.startswith("assets/")) != sorted(expected)
                    or any(apk.read(name) != content for name, content in expected.items())):
                raise ValueError("APK contents do not match the published bundle")
        os.replace(signed, out)
        label = (f"Qitai Universal {UNIVERSAL_VERSION}" if universal
                 else f"Qitai shell {SHELL_VERSION}, built-in release {version}")
        print(f"{label}: {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--universal", action="store_true",
                        help="Build the standalone public client without any server identity")
    parser.add_argument("--data-dir", type=Path,
                        help="Signing identity directory (also release store for server-specific builds)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--legacy-migration", type=Path, metavar="TRUSTED_PUBLIC_APK",
                        help="One-time old package upgrade. Pin the intended public recipient.")
    parser.add_argument("--publisher", type=Path, help="Optional HTTPS publisher URL and public key JSON")
    parser.add_argument("--publisher-floor", type=int, default=0,
                        help="Ignore publisher UI versions up to and including this counter (not APK versionCode)")
    parser.add_argument("--legacy-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.publisher_floor and not args.publisher:
        parser.error("--publisher-floor requires --publisher")
    if (args.universal or args.publisher) and (args.legacy_migration or args.legacy_test):
        parser.error("Incompatible targets")
    args.universal = not (args.legacy_migration or args.legacy_test)
    data = args.data_dir or ROOT / (".universal-signing" if args.universal else ".state")
    out = args.out or ROOT / "dist" / ("Qitai-Universal.apk" if args.universal else "Qitai.apk")
    build(data.resolve(), out.resolve(), universal=args.universal, recipient=args.legacy_migration,
          publisher=args.publisher, publisher_floor=args.publisher_floor)
