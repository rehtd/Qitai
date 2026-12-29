"""Install the optional, offline-capable example on a desktop user's request."""

from pathlib import Path

from library import describe, storage_key


# This relative path is part of the Windows runtime. Point to the exact file,
# not its directory or a client-provided path. Upgrades keep the same origin.
DEMO = Path(__file__).resolve().parent / "examples/hello/public/index.html"


def add_demo(lib):
    """Caller holds the hub lock. Retries must preserve user edits and grants."""
    try:
        ready = DEMO.resolve(strict=True) == DEMO and DEMO.is_file() and DEMO.stat().st_nlink == 1
    except (OSError, RuntimeError):
        ready = False
    if not ready:
        raise ValueError("找不到内置示例，请解压完整安装包或重新安装栖台。")

    for item in lib.state["items"]:
        if item["kind"] == "static" and storage_key(item) == DEMO:
            return {"item": describe(item, True), "created": False}

    next_port = lib.state["nextPort"]
    item = lib.build(dict(kind="static", path=str(DEMO), name="随手计数",
                          desc="试试加一、减一和清零，安卓 App 可下载离线使用",
                          group="示例", icon="chart", color="teal", shared=False), True)
    try:
        lib.replace(item)
    except Exception:
        # A failed library write must not leave a phantom demo on the next retry.
        lib.state["nextPort"] = next_port
        if item in lib.state["items"]:
            lib.state["items"].remove(item)
        raise
    return {"item": describe(item, True), "created": True}
