"""Desktop JVM interoperability test. No device, real keys, or network required."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from android.build import EXE, SHELL_NAME, SHELL_VERSION, configured, find_jdk, local_paths, studios
from releases import Releases, WEB_FILES


def json_jar(paths):
    # Android supplies org.json on-device. A desktop JVM needs a standalone jar.
    candidates = list(configured(paths, "org.json.jar", "ORG_JSON_JAR"))
    candidates.extend(studio / "plugins/grazie/lib/org.json-json.jar" for studio in studios(paths))
    for jar in candidates:
        if jar.is_file():
            return jar
    raise SystemExit("Set ORG_JSON_JAR or org.json.jar in android/local.properties "
                     "to a jar containing org.json.JSONObject.")


def test_signed_bundles():
    paths = local_paths()
    jdk = find_jdk(paths)
    orgjson = json_jar(paths)
    with tempfile.TemporaryDirectory() as temp:
        tmp = Path(temp)
        web = tmp / "web"
        for name in WEB_FILES:
            (web / name).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / "web" / name, web / name)
        releases = Releases(tmp / "server", web)

        def save(version):
            (tmp / f"{version}.json").write_text(json.dumps(releases.envelope()), encoding="utf-8")
            (tmp / f"{version}.zip").write_bytes(releases.bundle(version))

        save(1)
        (web / "index.html").write_text("<html>更新</html>", encoding="utf-8")
        for version in (2, 3):
            releases.publish("新版")
            save(version)
        (tmp / "foreign.json").write_text(json.dumps(Releases(tmp / "other", web).envelope()), encoding="utf-8")

        (tmp/"other.pub").write_text(Releases(tmp/"other",web).public_key(), encoding="ascii")

        for version in range(4, 8):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as z:
                for name in WEB_FILES:
                    if version == 4 and name == "index.html":
                        continue
                    if version == 5 and name == "index.html":
                        name = "../index.html"
                    z.writestr(name, b"x" * (4194304 if version == 6 and name == "style.css" else 1))
                if version == 7:
                    z.writestr("unexpected.js", b"x")
            # Sign deliberately malformed fixtures with the throwaway test key.
            releases._commit(buf.getvalue(), "格式测试")
            save(version)
        for version in (8, 9):
            releases.publish("恢复")
            save(version)
        info = tmp / "BuildInfo.java"
        info.write_text('package cn.qitai.hub; final class BuildInfo {'
                        f'static final int BUILTIN_VERSION = 1, SHELL_VERSION = {SHELL_VERSION};'
                        f'static final String SHELL_NAME = "{SHELL_NAME}";'
                        f'static final String UPDATE_KEY = "{releases.public_key()}";'
                        '}', encoding="utf-8")
        src = ROOT / "android/src/cn/qitai/hub/BundleStore.java"
        test = Path(__file__).resolve().with_name("BundleStoreTest.java")
        subprocess.run([jdk / ("javac" + EXE), "--release", "8", "-Xlint:-options", "-encoding", "UTF-8", "-cp",
                        orgjson, "-d", tmp, src, test, info, src.with_name("MoveArchive.java"),
                        test.with_name("MoveArchiveTest.java"), src.with_name("UsageEvents.java"),
                        test.with_name("UsageEventsTest.java")], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-cp", str(tmp) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.BundleStoreTest", tmp], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-cp", str(tmp) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.MoveArchiveTest", tmp], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-cp", str(tmp) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.UsageEventsTest"], check=True)


if __name__ == "__main__":
    test_signed_bundles()
