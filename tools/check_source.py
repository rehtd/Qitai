"""Check tracked working-tree files or an unextracted Qitai source ZIP before publication."""

from __future__ import annotations

import argparse
from functools import partial
import hashlib
from pathlib import Path
import re
import stat
import subprocess
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
REQUIRED = {"LICENSE", "README.md", "CONTRIBUTING.md", "SECURITY.md", "PRIVACY.md",
            "requirements.txt", "server.py", "phone_visitors.py", "tools/check_version.py", "web/index.html", "android/build.py",
            "android/AndroidManifest.xml", "android/src/cn/qitai/hub/MainActivity.java"}
# Apache-2.0 text with all whitespace runs collapsed to single spaces.
APACHE = "0ffddef9e48f8a09aed5caf2d44f7ba1c1be2d9b8e0a6f693b1635b2d5566645"
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_ENTRIES = 5000

# Deliberately narrow: new file types must be reviewed before source publication.
TEXT = set("py java md js css html xml txt svg cs bat cmd yml yaml manifest webmanifest".split())
SPECIAL = {"LICENSE", ".gitattributes", ".gitignore", ".dockerignore", "packaging/station/Dockerfile",
           "tools/windows/lock.json", "android/local.properties.example", "examples/hello/qitai.json",
           "examples/messages/brief.json", "examples/messages/chart.json", "examples/messages/task.json"}
IMAGES = {"web/apple.png", "android/res/drawable-nodpi/icon.png"}
BLOCK_DIRS = {"adapters", "build", "dist", "node_modules", "__pycache__", "test-output",
              "uploads", "scratch", "copies", "direct", "manifests", "selections", "venv",
              "tmp", "temp", "backups", "signing", "secrets"}
PRIVATE = re.compile(r"(?i)^(?:passwords?|credentials?|secrets?|tokens?|id_rsa|id_ed25519|"
                     r"buildinfo\.java|desktop\.ini|thumbs\.db)(?:[._-]|$)")
SENSITIVE = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|"
    r"(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)[\w-]{20,}|(?:AKIA|LTAI)[A-Z0-9a-z]{16,}|"
    r"(?i:(?:[a-z]:[\\/]+users[\\/]+|/(?:users|home)/)(?!demo[\\/])[\w.-]+[\\/])")
LITERAL = re.compile(
    r"""(?i)\b(?:password|storepassword|keypassword|client[_-]?secret|api[_-]?key|"""
    r"""access[_-]?token|secret[_-]?key|token)["']?[ \t]*[:=][ \t]*["'][\w.+=:@%/-]{8,}["']""")


def _parts(name):
    parts = name.split("/")
    if (len(name) > 512 or re.search(r'[\\:*?"<>|\x00-\x1f]', name)
            or any(not p or p.endswith((".", " ")) or
                   re.fullmatch(r"(?i)(?:con|nul|prn|aux|com\d|lpt\d)(?:\..*)?", p) for p in parts)):
        raise ValueError
    return parts


def _forbidden(parts):
    return any((p.startswith(".") and p != ".github") or p.casefold() in BLOCK_DIRS
               or p.casefold().endswith(".egg-info") for p in parts)


def _check(files, archive=False):
    """Report only entry numbers, fixed policy names and line numbers, never input text."""
    if not 0 < len(files) <= MAX_ENTRIES:
        raise ValueError
    prefix = ""
    if archive:
        first = _parts(files[0][0].removesuffix("/"))[0]
        if not _forbidden([first]) and all(n.startswith(first + "/") for n, _ in files):
            prefix = first + "/"
    problems = []
    seen = set()
    valid = set()
    total = 0
    for number, (name, opener) in enumerate(files, 1):
        if name == prefix:
            continue
        path = name[len(prefix):].removesuffix("/")
        parts = _parts(path)
        if path.casefold() in seen:
            problems.append(f"#{number} duplicate or case collision")
            continue
        seen.add(path.casefold())
        if opener is None:
            if _forbidden(parts):
                problems.append(f"#{number} private or generated directory")
            continue
        leaf = parts[-1]
        if (_forbidden(parts[:-1]) or PRIVATE.match(leaf) or
                (path not in SPECIAL and path not in IMAGES and
                 (leaf.startswith(".") or Path(leaf).suffix[1:] not in TEXT))):
            problems.append(f"#{number} private, generated or unapproved file")
            continue
        with opener() as stream:
            data = stream.read(MAX_FILE + 1)
        total += len(data)
        if len(data) > MAX_FILE or total > MAX_TOTAL:
            raise ValueError
        if path in IMAGES:
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                problems.append(f"#{number} invalid image")
            continue
        text = data.decode("utf-8-sig")
        if "\0" in text:
            problems.append(f"#{number} binary content")
        if path == "LICENSE" and hashlib.sha256(" ".join(text.split()).encode()).hexdigest() != APACHE:
            problems.append("LICENSE does not match Apache-2.0")
        # Test suites include synthetic login passwords. Check high-confidence patterns everywhere.
        match = SENSITIVE.search(text)
        if not match and "tests" not in parts[:-1]:
            match = LITERAL.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            problems.append(f"#{number} line {line} possible credential or local user path")
        if text.strip():
            valid.add(path)
    return problems + [f"missing or empty {p}" for p in sorted(REQUIRED - valid)]


def _open_local(root, name):
    path = root
    for part in _parts(name):
        path /= part
        info = path.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    return path.open("rb")


def _git(root):
    output = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=root,
                                     stderr=subprocess.DEVNULL, timeout=30)
    files = []
    for record in output.split(b"\0"):
        if not record:
            continue
        meta, raw = record.split(b"\t", 1)
        mode, _, stage = meta.split()
        if mode not in (b"100644", b"100755") or stage != b"0":
            raise ValueError
        name = raw.decode("utf-8")
        files.append((name, partial(_open_local, root, name)))
    return _check(files)


def _zip(archive):
    with zipfile.ZipFile(archive) as package:
        files = []
        for entry in package.infolist():
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (not entry.filename or entry.orig_filename != entry.filename or entry.flag_bits & 1 or
                    entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT or
                    mode not in (0, stat.S_IFDIR if entry.is_dir() else stat.S_IFREG) or
                    entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or
                    entry.file_size > MAX_FILE or (entry.is_dir() and entry.file_size)):
                raise ValueError
            files.append((entry.filename, None if entry.is_dir() else partial(package.open, entry)))
        return _check(files, archive=True)


def check(archive=None, *, root=ROOT):
    try:
        return _git(root) if archive is None else _zip(archive)
    except (OSError, ValueError, RuntimeError, EOFError, subprocess.SubprocessError,
            zipfile.BadZipFile, zlib.error):
        source = "Git working tree" if archive is None else "source ZIP"
        return [f"Cannot safely read {source}. Check format, paths, links, encoding and size limits."]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, help="source ZIP (default: git ls-files)")
    issues = check(parser.parse_args().archive)
    if not issues:
        print("Source check passed.")
        return 0
    print("Source check failed. Numbers follow git ls-files or ZIP entry order, starting at 1.")
    for issue in issues[:30]:
        print(issue)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
