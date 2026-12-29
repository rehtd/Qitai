"""Prepare reviewed Vite examples outside the active project library."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


@contextmanager
def checkout(cache: Path, url: str, revision: str):
    """Use a fresh checkout of one pinned commit. The cache retains only public files."""
    cache = cache.resolve()
    if any(cache.iterdir()):
        raise ValueError("准备前端项目需要独立空目录")
    git = shutil.which("git")
    if not git:
        raise RuntimeError("准备前端项目需要 Git")
    with tempfile.TemporaryDirectory(dir=cache, prefix="src-") as work:
        tmp = Path(work).resolve()
        repo = tmp / "repo"
        repo.mkdir()
        env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT") if k in os.environ}
        env.update(HOME=work, USERPROFILE=work, APPDATA=work, LOCALAPPDATA=work, TMP=work, TEMP=work,
                   TMPDIR=work, XDG_CONFIG_HOME=work, XDG_CACHE_HOME=work, GIT_TERMINAL_PROMPT="0",
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, PATH=os.defpath)

        def run(*args):
            return subprocess.run([git, "-c", "credential.helper=", "-c", "core.autocrlf=false",
                                   "-c", "core.longpaths=true", *args], cwd=repo, env=env, check=True,
                                  capture_output=True, text=True, timeout=150).stdout.strip()

        run("init", "--quiet")
        run("fetch", "--depth=1", "--no-tags", url, revision)
        if run("rev-parse", "FETCH_HEAD") != revision:
            raise RuntimeError("下载的前端项目版本与测试清单不一致")
        run("checkout", "--detach", "--quiet", revision)
        yield repo, env


def install_locked(repo: Path, env: dict, production=False):
    """Use the reviewed lock file without npm install hooks or the user's registry settings."""
    node = shutil.which("node")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not node or not npm:
        raise RuntimeError("准备项目需要安装 Node.js 和 npm")
    paths = [str(Path(node).parent), str(Path(npm).parent), os.defpath]
    tmp = repo.parent
    env.update(PATH=os.pathsep.join(paths), CI="1", npm_config_ignore_scripts="true",
               npm_config_cache=str(tmp / "npm-cache"), npm_config_userconfig=str(tmp / "user.npmrc"),
               npm_config_globalconfig=str(tmp / "global.npmrc"))
    lock = json.loads((repo / "package-lock.json").read_text("utf8"))
    for package in lock["packages"].values():
        if "resolved" in package and (not package["resolved"].startswith("https://registry.npmjs.org/")
                                      or not package.get("integrity")):
            raise RuntimeError("前端锁文件含未审核的依赖来源")
    npm_args = [npm]
    if os.name == "nt":
        cli = Path(npm).parent / "node_modules/npm/bin/npm-cli.js"
        if cli.is_file():
            npm_args = [node, str(cli)]
    subprocess.run([*npm_args, "ci", *(["--omit=dev"] if production else []), "--ignore-scripts", "--no-audit", "--no-fund",
                    "--registry=https://registry.npmjs.org"], env=env, cwd=repo, check=True, timeout=420)
    return node


def build_vite(repo: Path, env: dict):
    node = install_locked(repo, env)
    subprocess.run([node, "node_modules/vite/bin/vite.js", "build", "--logLevel", "error"],
                   env=env, cwd=repo, check=True, timeout=240)
