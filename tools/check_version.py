"""Check Qitai release metadata without installing dependencies or building artifacts.

Run from a trusted source checkout. Optionally verify a finished universal APK
with --apk dist/Qitai-Universal.apk [--aapt2 PATH]. Signing is checked separately.
"""

import argparse
import ast
from pathlib import Path
import re
import runpy
import subprocess
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
import zlib


ROOT = Path(__file__).resolve().parents[1]
# Independent release targets. Increment each code in its own package's line.
VERSION = "2.5.0"
UNIVERSAL_CODE = 12
MIGRATION_CODE = 11
UNIVERSAL_PACKAGE = "cn.qitai.universal"
MIGRATION_PACKAGE = "cn.qitai.hub"
ANDROID = "{http://schemas.android.com/apk/res/android}"


def server_version(source):
    """Read the release literal without importing the service or opening a library."""
    tree = ast.parse(source)
    values = [node.value for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "VERSION" for t in node.targets)]
    if len(values) != 1 or not isinstance(values[0], ast.Constant):
        raise ValueError("server.py must declare a single literal VERSION")
    return values[0].value


def source_versions():
    # Only the three first-party, stdlib-only build scripts are loaded. Use their
    # actual version readers to catch drift in portable and installer builds.
    server = server_version((ROOT / "server.py").read_text("utf-8"))
    portable = runpy.run_path(str(ROOT / "tools/windows/build.py"))
    setup = runpy.run_path(str(ROOT / "packaging/windows/build_setup.py"))
    android = runpy.run_path(str(ROOT / "android/build.py"))
    manifest = ElementTree.parse(ROOT / "android/AndroidManifest.xml").getroot()
    return {
        "server.py VERSION": (server, VERSION),
        "Windows portable VERSION": (portable["VERSION"], VERSION),
        "Windows installer version()": (setup["version"](), VERSION),
        "Android manifest package": (manifest.get("package"), MIGRATION_PACKAGE),
        "Android manifest versionName": (manifest.get(ANDROID + "versionName"), VERSION),
        "Android manifest versionCode": (manifest.get(ANDROID + "versionCode"), str(MIGRATION_CODE)),
        "Android SHELL_NAME": (android["SHELL_NAME"], VERSION),
        "Android SHELL_VERSION": (android["SHELL_VERSION"], MIGRATION_CODE),
        "Android UNIVERSAL_PACKAGE": (android["UNIVERSAL_PACKAGE"], UNIVERSAL_PACKAGE),
        "Android UNIVERSAL_VERSION": (android["UNIVERSAL_VERSION"], VERSION),
        "Android UNIVERSAL_CODE": (android["UNIVERSAL_CODE"], UNIVERSAL_CODE),
    }


def apk_versions(apk, aapt2):
    # Explicit opt-in only. The default CI source check does not need the SDK.
    apk = Path(apk).resolve(strict=True)
    if not apk.is_file():
        raise ValueError("Not an APK")
    with ZipFile(apk) as package:
        asset = "assets/universal-version.txt"
        if package.namelist().count(asset) != 1:
            raise ValueError("Missing or duplicate version asset")
        with package.open(asset) as stream:
            version = stream.read(64).decode("ascii")
    output = subprocess.run([aapt2, "dump", "badging", str(apk)], check=True,
                            capture_output=True, timeout=45).stdout
    matches = re.findall(rb"(?m)^package: name='([^']+)' versionCode='([0-9]+)' versionName='([^']+)'", output)
    if len(matches) != 1:
        raise ValueError("Ambiguous APK metadata")
    name, code, label = (part.decode("ascii") for part in matches[0])
    return {
        "APK package": (name, UNIVERSAL_PACKAGE),
        "APK versionName": (label, VERSION),
        "APK versionCode": (code, str(UNIVERSAL_CODE)),
        "APK universal-version.txt": (version, VERSION),
    }


def check(apk=None, aapt2="aapt2"):
    try:
        fields = source_versions()
    except (OSError, ValueError, SyntaxError, KeyError, IndexError, TypeError, ElementTree.ParseError):
        return ["Cannot read release metadata from server.py, Windows or Android build scripts/manifest."]
    if apk is not None:
        try:
            fields.update(apk_versions(apk, aapt2))
        except (OSError, ValueError, RuntimeError, EOFError, BadZipFile, zlib.error, subprocess.SubprocessError):
            return ["Cannot verify universal APK. Check its metadata and the --aapt2 path."]
    return [f"{label}: expected {expected}" for label, (actual, expected) in fields.items()
            if type(actual) is not type(expected) or actual != expected]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, help="also check the built universal APK")
    parser.add_argument("--aapt2", default="aapt2", help="Android SDK aapt2 executable (default: PATH)")
    args = parser.parse_args()
    issues = check(args.apk, args.aapt2)
    if issues:
        print("Version check failed.")
        for issue in issues:
            print(issue)
        return 1
    print(f"Version check passed. Qitai {VERSION}, universal code {UNIVERSAL_CODE}, "
          f"migration code {MIGRATION_CODE}." + (" APK verified." if args.apk else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
