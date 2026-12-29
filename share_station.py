"""Optional, stand-alone hosting. Start with 'python share_station.py --help'."""
import argparse
import asyncio
import os
from pathlib import Path
import signal

from sharing.protocol import MIB
from sharing.station import Station
from sharing.store import StationStore


async def serve(root, args):
    endpoint = Station(root, host=args.bind, port=args.port, public_url=args.public_url,
                       apps_domain=args.apps_domain, quota=args.quota_mib*MIB,
                       total=args.total_mib*MIB, traffic=args.traffic_mib*MIB, daily=args.daily_mib*MIB)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    if os.name != "nt":
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stop.set)
    try:
        await endpoint.start()
        print("栖台分享站", endpoint.url, "·", "文件和静态项目" if endpoint.runnable else "仅文件", flush=True)
        await stop.wait()
    finally:
        await endpoint.close()


def main():
    cli = argparse.ArgumentParser(description="栖台独立分享站。仅由站点管理员在受信任的终端操作。")
    cli.add_argument("--data", type=Path, default=Path(os.getenv("QITAI_STATION_DATA", ".station")),
                     help="站点私有数据目录，与栖台的 .state 分开。")
    sub = cli.add_subparsers(dest="action", required=True)
    run = sub.add_parser("serve", help="启动独立分享服务")
    run.add_argument("--bind", default="127.0.0.1", help="默认只在本机监听。公网请放在 HTTPS 反向代理后。")
    run.add_argument("--port", type=int, default=9686)
    run.add_argument("--public-url", default="", help="公网 HTTPS 根地址，代理需保留 Host")
    run.add_argument("--apps-domain", default="", help="静态网页独立通配域名的后缀，例如 apps.example.org")
    run.add_argument("--quota-mib", type=int, default=8192, help="每位作者的存储上限")
    run.add_argument("--total-mib", type=int, default=32768, help="站点存储总限额")
    run.add_argument("--traffic-mib", type=int, default=16384, help="每位作者每天可分发的文件体积")
    run.add_argument("--daily-mib", type=int, default=65536, help="全站每日可分发的文件体积")
    invite = sub.add_parser("invite", help="生成仅可使用一次的作者绑定码")
    invite.add_argument("--name", default="个人分享站")
    invite.add_argument("--seconds", type=int, default=900)
    sub.add_parser("owners", help="列出作者编号和启用状态")
    sub.add_parser("reports", help="查看待复核的版本和作者编号")
    disable = sub.add_parser("disable", help="禁用作者凭据，并停止其所有链接")
    disable.add_argument("id", help="要禁用的作者编号")
    remove = sub.add_parser("remove", help="删除该作者的指定托管版本和链接")
    remove.add_argument("owner", help="作者编号")
    remove.add_argument("work", help="分享编号")
    remove.add_argument("--confirm", action="store_true", required=True)
    args = cli.parse_args()
    root = args.data.expanduser().resolve()
    if ".state" in {s.lower() for s in root.parts} or (root / "library.json").exists():
        cli.error("请选择独立的分享站数据目录。")
    if args.action == "serve":
        asyncio.run(serve(root, args))
    else:
        store = StationStore(root)
        if args.action == "invite":
            print("作者绑定码（仅此一次显示，请私下交付）", store.invite(args.name, args.seconds))
        elif args.action == "owners":
            with store.db() as db:
                for row in db.execute("SELECT id,label,active FROM owners ORDER BY rowid"):
                    print(row["id"], row["label"], "启用" if row["active"] else "禁用")
        elif args.action == "reports":
            with store.db() as db:
                for row in db.execute("""SELECT w.owner,w.id,v.revision,r.ts FROM reports r
                        JOIN works w ON w.id=r.work JOIN versions v ON v.work=w.id AND v.hash=r.version
                        ORDER BY r.ts DESC"""):
                    print(row["owner"], row["id"], "v"+str(row["revision"]), row["ts"])
        elif args.action == "disable":
            store.disable(args.id)
            print("已停用。")
        elif args.action == "remove":
            store.manage(args.owner, args.work, {"action": "delete", "confirm": args.confirm}, admin=True)
            print("已删除托管副本。")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
