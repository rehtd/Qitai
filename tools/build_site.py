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


def build(output, feed=None):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Choose a new empty output directory")
    for name in ("site/index.html", "site/site.css", "site/demo.js", "web/icon.svg", "web/harbor.svg"):
        path = ROOT / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError("Unexpected asset")
        shutil.copyfile(path, output / path.name)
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
    args = parser.parse_args()
    build(args.out, args.feed)
