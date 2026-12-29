"""Export a signed, static HTTPS feed. No uploads or dependency on a user's computer."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from android.build import validate_publisher
from releases import Releases, _atomic


def export(data, web, output, url, notes):
    data, web, output = (Path(p).resolve() for p in (data, web, output))
    if any(a == b or a in b.parents or b in a.parents
           for a, b in ((data, output), (web, data), (web, output))):
        raise ValueError("签名目录、界面源和公开输出目录必须互相独立。")
    if output.exists() and any(output.iterdir()):
        raise ValueError("请使用空的输出目录。")
    if (data/"library.json").exists() or (data/"android").exists():
        raise ValueError("请使用单独的界面发行身份，不能使用个人电脑或安装包签名目录。")
    if not isinstance(notes, str) or len(notes)>500:
        raise ValueError("更新说明过长。")
    releases=Releases(data,web)
    if not releases._versions():
        releases.publish(notes or "首次发行")
    config=dict(url=url.rstrip("/"),publicKey=releases.public_key())
    validate_publisher(config)
    status=releases.status()
    if status["changed"] or status.get("uiGeneration")!=1:
        status=releases.publish(notes)
    output.mkdir(parents=True,exist_ok=True)
    _atomic(output/(status["sha256"]+".zip"), releases.bundle(status["version"]))
    _atomic(output/"publisher.json",json.dumps(config,sort_keys=True).encode())
    _atomic(output/"latest.json",json.dumps(releases.envelope(),sort_keys=True).encode())
    return status


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--url",required=True,help="HTTPS base directory, without credentials")
    parser.add_argument("--notes",default="")
    args=parser.parse_args()
    status=export(args.data_dir,ROOT/"web",args.out,args.url,args.notes)
    print("Signed UI",status["version"],"SHA-256",status["sha256"])
