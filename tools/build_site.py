"""Build an allowlisted Pages tree. No checkout metadata or workspace data is published."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
# Only advance when the public tag and its assets actually exist.
PUBLIC_VERSION = "2.7.0"
sys.path.insert(0, str(ROOT))


def verified_feed(path):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from releases import _snapshot as web_bundle
    from android.build import validate_publisher

    config = json.loads((path / "publisher.json").read_bytes())
    _, pin = validate_publisher(config)
    key = serialization.load_der_public_key(base64.b64decode(pin, validate=True))
    raw = (path / "latest.json").read_bytes()
    envelope = json.loads(raw)
    signed = base64.b64decode(envelope["payload"], validate=True)
    key.verify(base64.b64decode(envelope["signature"], validate=True), signed, ec.ECDSA(hashes.SHA256()))
    info = json.loads(signed)
    digest = info["sha256"]
    if info["app"] != "qitai" or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid signed manifest")
    bundle = (path / (digest + ".zip")).read_bytes()
    if (len(bundle) != info["size"] or hashlib.sha256(bundle).hexdigest() != digest
            or bundle != web_bundle(ROOT / "web")):
        raise ValueError("The signed bundle is not the web UI in this checkout")
    return {digest + ".zip": bundle, "latest.json": raw}


# The film lives on gh-pages, outside the source and application bundles.
MEDIA = {
    "qitai-2.5-720p.mp4": "3947ba671fdd8b987148cb6aaabcff56cad8c2a89295b9d88f40acaddd3dc439",
    "qitai-2.5-1080p.mp4": "a6496a04943262d4c4d70dfc034f7292b982631ada7f180e05663b8407faa4a2",
    "qitai-2.5-poster.webp": "e51b0e7a9b6c9fd96fed88eea32f6265032de09121b3671dd28b2037bf323c65",
}


def copy_media(source, target):
    target.mkdir()
    for name, digest in MEDIA.items():
        path = source / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or unexpected media file: {name}")
        dest = target / name
        shutil.copyfile(path, dest)
        checksum = hashlib.sha256()
        with dest.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
        if checksum.hexdigest() != digest:
            dest.unlink()
            raise ValueError(f"Media checksum mismatch: {name}")


def build(output, feed=None, media=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Choose a new empty output directory")
    for name in ("site/index.html", "site/site.css", "site/demo.js", "site/video.js", "web/icon.svg", "web/harbor.svg"):
        path = ROOT / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError("Unexpected asset")
        shutil.copyfile(path, output / path.name)
    if media is not None:
        copy_media(Path(media), output / "media")
    else:
        # A source-only preview needs no network until someone plays the film.
        index = output / "index.html"
        html = index.read_text(encoding="utf8").replace(' poster="media/qitai-2.5-poster.webp"', '')
        html = html.replace('="media/', '="https://rehtd.github.io/Qitai/media/')
        index.write_text(html, encoding="utf8")
    (output / ".nojekyll").touch()
    if feed is not None:
        files = verified_feed(Path(feed))
        (output / "ui").mkdir()
        for name, data in files.items():
            (output / "ui" / name).write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--feed", type=Path)
    parser.add_argument("--media", type=Path, help="Reviewed media directory from gh-pages")
    args = parser.parse_args()
    build(args.out, args.feed, args.media)
