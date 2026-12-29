"""Exercise real server manifests against the Android store in a disposable desktop JVM."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from android.build import EXE, find_jdk, local_paths
from android.tests.test_bundles import json_jar
from offline import OfflineSource
from profiles import Profiles
from releases import Releases
from static_apps import static_config


def test_signed_projects():
    paths = local_paths()
    jdk = find_jdk(paths)
    orgjson = json_jar(paths)
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        site = work / "site"
        site.mkdir()
        (site / "index.html").write_bytes(b"old")
        (site / "main.js").write_bytes(b"old-script")
        (site / "song.mp3").write_bytes(b"0123456789")
        (site / "empty.txt").write_bytes(b"")
        (site / "文档").mkdir()
        (site / "文档/index.html").write_bytes(b"nested")
        (site / "copy.txt").write_bytes(b"nested")
        (site / "qitai.json").write_text("{}", encoding="utf-8")
        config = static_config(str(site))
        config["spa"] = True
        item = dict(name="离线测试", kind="static", config=config, shared=True,
                    id="0123456789abcdef", port=19102)
        source = OfflineSource(Profiles(work))
        releases = Releases(work / "server", ROOT / "web")
        foreign = Releases(work / "foreign", ROOT / "web")

        def save(name, manifest, signer=releases):
            result = signer.sign_offline(manifest)
            (work / f"{name}.json").write_text(json.dumps(result), encoding="utf-8")

        def snapshot(version):
            manifest = source.manifest(item, str(version) * 32)
            manifest["links"] = {"related.html": "aaaabbbbccccdddd"}
            for row in manifest["files"]:
                _, stream = source.stream(item, row["path"], row["sha256"])
                with stream:
                    (work / row["sha256"]).write_bytes(stream.read())
            save(version, manifest)
            return manifest

        first = snapshot(1)
        save("foreign", first, foreign)
        save("bad-entry", dict(first, entry="absent.html"))
        save("duplicate", dict(first, files=first["files"] * 2))
        save("bad-port", dict(first, port=80))
        save("huge-list", dict(first, files=[first["files"][0]] * 6001))
        for i, changes in enumerate(({"path": "../escape.js"}, {"path": "/absolute"},
                                     {"size": -1}, {"size": 256 * 1024**2 + 1}, {"sha256": "file"},
                                     {"mime": "text/html\r\nx:1"}, {"path": ".state/file.txt"})):
            broken = copy.deepcopy(first)
            broken["files"][0].update(changes)
            save(f"bad-{i}", broken)
        # Test >2 GiB arithmetic and the 4 GiB ceiling with metadata only.
        big = [dict(path=f"{i}.txt", sha256=f"{i:064x}", size=256 * 1024**2, mime="text/plain")
               for i in range(17)]
        save("limit", dict(first, entry="0.txt", files=big[:16]))
        save("over", dict(first, entry="0.txt", files=big))
        (site / "index.html").write_bytes(b"new")
        (site / "main.js").write_bytes(b"new-script")
        (site / "copy.txt").rename(site / "renamed.txt")
        snapshot(2)
        snapshot(3)
        item["name"] = "重命名"
        config["spa"] = False
        snapshot(4)
        single = site / "文档/index.html"
        item["config"] = static_config(str(single))
        item["id"] = "aaaabbbbccccdddd"
        save(5, source.manifest(item, "5" * 32))
        board = work / "map"
        board.mkdir()
        for name, data in (("城市.htm", "map"), ("city.geojson", "{}"), ("model.glb", "mesh"),
                           ("draft.csv", "hidden"), ("cloud.bin", "unselected")):
            (board / name).write_text(data, encoding="utf-8")
        item["id"] = "0123456789abcdef"
        item["config"] = static_config(str(board), startPage="城市.htm",
                                       assetTypes=["glb", "geojson", "csv"], exclude=["draft.csv"])
        item["config"]["spa"] = True
        snapshot(6)
        info = work / "BuildInfo.java"
        info.write_text('package cn.qitai.hub; final class BuildInfo {'
                        f'static final String UPDATE_KEY = "{releases.public_key()}";'
                        '}', encoding="utf-8")
        src = ROOT / "android/src/cn/qitai/hub/OfflineStore.java"
        test = Path(__file__).resolve().with_name("OfflineStoreTest.java")
        subprocess.run([jdk / ("javac" + EXE), "--release", "8", "-Xlint:-options", "-encoding", "UTF-8",
                        "-cp", orgjson, "-d", work, src, test, info], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(work) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.OfflineStoreTest", work], check=True)


        # Compile again without a baked-in release key, as in an installed universal client.
        universal = work / "universal"
        universal.mkdir()
        info.write_text('package cn.qitai.hub; final class BuildInfo {'
                        'static final String UPDATE_KEY = "";'
                        'static final boolean UNIVERSAL = true;'
                        'static final int BUILTIN_VERSION = 1, SHELL_VERSION = 2;'
                        '}', encoding="utf-8")
        for label, instance in (("primary", releases), ("second", foreign)):
            (work / f"{label}-proof.json").write_text(json.dumps(instance.prove_identity("a" * 32)), encoding="utf-8")
            (work / f"{label}-probe.json").write_text(json.dumps(
                instance.prove_identity("a" * 32, "http://192.168.1.2:8787")), encoding="utf-8")
            (work / f"{label}-release.json").write_text(json.dumps(instance.envelope()), encoding="utf-8")
            (work / f"{label}-display.json").write_text(json.dumps(instance.identity_fingerprint()), encoding="utf-8")
        (work / "remote-probe.json").write_text(json.dumps(
            releases.prove_identity("a" * 32, "http://100.83.17.4:8790")), encoding="utf-8")
        (work / "same-ip-probe.json").write_text(json.dumps(
            releases.prove_identity("a" * 32, "http://192.168.1.2:8788")), encoding="utf-8")
        (work / "ui.zip").write_bytes(releases.bundle(1))
        prefs = work / "SharedPreferences.java"
        prefs.write_text("""
            package android.content;
            public interface SharedPreferences {
                boolean contains(String key);
                String getString(String key, String fallback);
                Editor edit();
                interface Editor {
                    Editor putString(String key, String value);
                    Editor remove(String key);
                    void apply();
                }
            }
            """, encoding="utf-8")
        subprocess.run([jdk / ("javac" + EXE), "--release", "8", "-Xlint:-options", "-encoding", "UTF-8",
                        "-cp", orgjson, "-d", universal, src, src.with_name("PairingIdentity.java"),
                        src.with_name("BundleStore.java"), src.with_name("ConnectionHints.java"),
                        src.with_name("InboxStore.java"), test.with_name("InboxStoreTest.java"),
                        src.with_name("Routes.java"), test.with_name("RoutesTest.java"), prefs,
                        src.with_name("ProjectState.java"), test.with_name("ProjectStateTest.java"),
                        src.with_name("DownloadRules.java"), test.with_name("DownloadRulesTest.java"),
                        test.with_name("UniversalTest.java"), info], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(universal),
                        "cn.qitai.hub.DownloadRulesTest"], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(universal) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.InboxStoreTest", work], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(universal) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.UniversalTest", work], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(universal) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.RoutesTest", work], check=True)
        subprocess.run([jdk / ("java" + EXE), "-ea", "-Xmx64m", "-cp", str(universal) + os.pathsep + str(orgjson),
                        "cn.qitai.hub.ProjectStateTest"], check=True)


if __name__ == "__main__":
    test_signed_projects()
