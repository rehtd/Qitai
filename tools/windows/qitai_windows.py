"""Start an isolated installed hub. Imported only by the Windows distribution."""
import argparse
import asyncio
import contextlib
import os
import socket
import sys
import time
import traceback

import desktop


def port_number(value):
    port = int(value)
    if not 1024 <= port <= 65535:
        raise ValueError("管理端口超出范围")
    return port


def choose_port(data, explicit=None):
    """Never borrow a listener, including a source instance reporting /health."""
    last = data / "desktop.port"
    if explicit is not None:
        choices = (port_number(explicit),)
    elif last.is_file():
        choices = (port_number(last.read_text("ascii")),)
    elif (data / "library.json").exists():
        choices = (8787,)
    else:
        # Only a clean install may choose a new browser origin automatically.
        choices = range(8787, 8798)
    for port in choices:
        with socket.socket() as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"管理端口 {choices[0]} 无法使用。请退出占用端口的程序，"
                       "或使用 Qitai.exe --port 端口号 指定可用端口。原程序和数据已保留。")


def show(port):
    try:
        os.startfile(f"http://localhost:{port}/")
    except OSError as exc:
        raise RuntimeError("无法打开默认浏览器，请设置默认浏览器后重新启动栖台。") from exc


def reuse(data, background):
    """Require both a held data lock and the matching server PID/listener."""
    import psutil

    for _ in range(60):
        try:
            pid = int((data / "desktop.pid").read_text("ascii"))
            port = port_number((data / "desktop.port").read_text("ascii"))
            owner = psutil.Process(pid)
            if any(c.laddr == ("127.0.0.1", port) and c.status == psutil.CONN_LISTEN
                   for c in owner.net_connections("tcp4")) and desktop._healthy(port):
                if not background:
                    show(port)
                return
        except (OSError, ValueError, psutil.Error):
            pass
        time.sleep(.15)
    raise RuntimeError("当前用户的栖台正在启动或退出，请稍后重新打开。")


async def run(data, explicit, background):
    from server import Hub

    port = choose_port(data, explicit)
    hub = Hub(data=data, port=port)
    try:
        await hub.start()
        (data / "desktop.port").write_text(str(port), "ascii")
        (data / "desktop.pid").write_text(str(os.getpid()), "ascii")
        if not background:
            show(port)
        print(f"Qitai   http://localhost:{port}/", flush=True)
        await hub.stop.wait()
    finally:
        await hub.close()


def launch():
    import msvcrt

    parser = argparse.ArgumentParser()
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--port", type=port_number)
    args = parser.parse_args()
    data = desktop.DATA
    with (data / "desktop.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return reuse(data, args.background)
        # The OS releases this byte lock when the handle closes, even after a crash.
        (data / "desktop.pid").unlink(missing_ok=True)
        try:
            asyncio.run(run(data, args.port, args.background))
        finally:
            (data / "desktop.pid").unlink(missing_ok=True)


def main():
    if not desktop.BUNDLED:
        raise RuntimeError("请从完整的免环境发行版启动栖台。")
    desktop.DATA.mkdir(parents=True, exist_ok=True)
    with desktop.LOG.open("a", encoding="utf-8") as log:
        try:
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                launch()
        except Exception as exc:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), file=log)
            traceback.print_exc(file=log)
            print(f"{exc}\n请查看日志 {desktop.LOG}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
