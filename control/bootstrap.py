"""Generate a reviewable Ubuntu bootstrap for a private, forced-command SSH endpoint."""
import argparse
import base64
import gzip
from pathlib import Path
import re
import textwrap

ROOT = Path(__file__).resolve().parents[1]


def bootstrap(public):
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{68}", public):
        raise ValueError("Expected an Ed25519 public key without a comment.")
    payload = {}
    for path in (ROOT / "official_quota.py", ROOT / "control" / "rpc.py"):
        content = gzip.compress(path.read_bytes(), mtime=0)
        payload[path.name] = "\n".join(textwrap.wrap(base64.b64encode(content).decode(), 76))
    sources = "\n".join(f'    "{key}": """\n{value}\n""",' for key, value in payload.items())
    return """sudo /usr/bin/python3 -I - <<'QITAI_PILOT'
import base64, gzip, os, pwd, subprocess, pathlib
assert os.geteuid() == 0
name = 'qitai-pilot'
home = pathlib.Path('/var/lib/qitai-pilot')
if home.exists() or home.is_symlink():
    raise SystemExit('Stop: existing directory. No changes made.')
try:
    pwd.getpwnam(name)
    raise SystemExit('Stop: existing account. No changes made.')
except KeyError:
    pass
os.umask(0o077)
subprocess.run(['/usr/sbin/useradd','--system','--user-group','--no-create-home',
                '--home-dir',str(home),'--shell','/bin/sh',name], check=True)
u = pwd.getpwnam(name)
home.mkdir(mode=0o755)
home.chmod(0o755)
state = home / 'state'
state.mkdir(mode=0o700)
os.chown(state, u.pw_uid, u.pw_gid)
for filename, data in {
""" + sources + """
}.items():
    p = home / filename
    p.write_bytes(gzip.decompress(base64.b64decode(data)))
    p.chmod(0o644)
ssh = home / '.ssh'
ssh.mkdir(mode=0o755)
ssh.chmod(0o755)
auth = ssh / 'authorized_keys'
auth.write_text('restrict,command="/usr/bin/python3 -I -B /var/lib/qitai-pilot/rpc.py" """ + public + """ qitai-pilot-quota\\n')
auth.chmod(0o644)
print('QITAI PILOT READY')
QITAI_PILOT
"""


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("public_key", type=Path)
    args = cli.parse_args()
    print(bootstrap(" ".join(args.public_key.read_text().split()[:2])))
