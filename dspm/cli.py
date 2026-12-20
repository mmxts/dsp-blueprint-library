"""命令行入口：python -m dspm.cli <命令> …"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

from . import __version__, auth, paths, sync
from .config import DEFAULT_PORT, get_data_dir
from .migrate import MigrationError, migrate_blueprint_dir
from .server import serve
from .store import Store


def _store(args) -> Store:
    return Store(get_data_dir(getattr(args, "data_dir", None)) / "dspm.db")


def cmd_serve(args) -> int:
    serve(get_data_dir(args.data_dir), host=args.host, port=args.port,
          local_enabled=not args.no_local, auto_sync=not args.no_sync,
          sync_interval=args.sync_interval, open_browser=args.open,
          web_enabled=bool(args.web_ui))
    return 0


def cmd_desktop(args) -> int:
    from .desktop.main import main as desktop_main
    argv = []
    if args.data_dir:
        argv += ["--data-dir", args.data_dir]
    if args.port:
        argv += ["--port", str(args.port)]
    return desktop_main(argv)


def cmd_init_admin(args) -> int:
    store = _store(args)
    username = args.username or input("管理员用户名: ").strip()
    password = args.password or getpass.getpass("密码（至少 6 位）: ")
    if len(password) < 6:
        print("密码至少 6 位。")
        return 2
    if store.get_user_by_username(username):
        print(f"已经有人叫 {username} 了。")
        return 2
    uid = store.create_user(username, auth.hash_password(password),
                            args.display_name or username, role="admin")
    print(f"管理员建好了：{username}（id={uid}）")
    print("现在可以：python -m dspm.cli invite 生成邀请码，然后 serve")
    return 0


def cmd_invite(args) -> int:
    store = _store(args)
    admins = [u for u in store.list_users() if u["role"] == "admin"]
    creator = admins[0]["id"] if admins else None
    code = auth.new_invite_code()
    expires_at = int(time.time()) + args.days * 86400 if args.days else None
    store.create_invite(code, creator, args.note or "", expires_at)
    print(code)
    return 0


def cmd_path(args) -> int:
    d = get_data_dir(args.data_dir)
    loc = sync.get_locations(d)
    loc["game_running"] = paths.is_game_running()
    print(json.dumps(loc, ensure_ascii=False, indent=2))
    return 0


def cmd_sync(args) -> int:
    store = _store(args)
    u = store.get_user_by_username(args.username)
    if not u:
        print(f"没这个人：{args.username}")
        return 2
    rep = sync.sync_subscriptions(store, u["id"], data_dir=get_data_dir(args.data_dir))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


def cmd_migrate(args) -> int:
    d = get_data_dir(args.data_dir)
    loc = sync.get_locations(d)
    game = args.game_dir or loc.get("game_detected")
    if not game:
        print("没找到游戏目录，用 --game-dir 指定。")
        return 2
    try:
        rep = migrate_blueprint_dir(game, args.to, manual_blueprint_dir=loc.get("manual_blueprint_dir") or None,
                                    ignore_running_game=args.ignore_running)
    except MigrationError as exc:
        print("迁移没成：" + str(exc))
        return 1
    print(json.dumps(rep.__dict__, ensure_ascii=False, indent=1))
    # 迁移成功后清掉手动蓝图目录设置
    from .config import load_local_config, save_local_config
    cfg = load_local_config(d)
    if cfg.get("manual_blueprint_dir"):
        cfg["manual_blueprint_dir"] = ""
        save_local_config(d, cfg)
    return 0


def cmd_users(args) -> int:
    store = _store(args)
    for u in store.list_users():
        print(f'{u["id"]:>3}  {u["username"]:<20} {u.get("display_name",""):<20} {u.get("role","")}')
    return 0


def cmd_import_dir(args) -> int:
    """把一个文件夹里的蓝图批量导入。默认记第一个管理员为作者。"""
    from .importer import import_directory

    data_dir = get_data_dir(args.data_dir)
    store = Store(data_dir / "dspm.db")
    author = store.get_user_by_username(args.author) if args.author else None
    if author is None:
        admins = [u for u in store.list_users() if u.get("role") == "admin"]
        author = admins[0] if admins else None
    if author is None:
        print("库里没有管理员，先用 init-admin 建一个，或者用 --author 指定用户。")
        return 2
    report = import_directory(
        store, data_dir / "uploads", args.dir,
        author_id=author["id"],
        author_name=author.get("display_name") or author["username"],
        progress=lambda i, n, k: print(f"  … {i}/{n}，已入库 {k}", flush=True),
    )
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["invalid"] == 0 else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dspm", description="戴森球计划蓝图管理平台")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("serve", help="起 HTTP 服务 + 网页")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=DEFAULT_PORT)
    sp.add_argument("--data-dir", default=None)
    sp.add_argument("--open", action="store_true", help="起来后自动开浏览器")
    sp.add_argument("--no-local", action="store_true", help="关掉本机功能（纯服务端模式）")
    sp.add_argument("--no-sync", action="store_true", help="关掉后台自动同步")
    sp.add_argument("--web-ui", action="store_true", help="调试用：恢复旧网页界面（已退役）")
    sp.add_argument("--sync-interval", type=float, default=20.0)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("desktop", help="打开桌面程序（推荐的用法）")
    sp.add_argument("--data-dir", default=None)
    sp.add_argument("--port", type=int, default=0)
    sp.set_defaults(func=cmd_desktop)

    sp = sub.add_parser("init-admin", help="建一个管理员")
    sp.add_argument("--username")
    sp.add_argument("--password")
    sp.add_argument("--display-name")
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_init_admin)

    sp = sub.add_parser("invite", help="生成一个邀请码")
    sp.add_argument("--note", default="")
    sp.add_argument("--days", type=int, default=0)
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_invite)

    sp = sub.add_parser("path", help="看当前生效的蓝图目录")
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_path)

    sp = sub.add_parser("sync", help="立刻同步一个用户的订阅")
    sp.add_argument("--username", required=True)
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("migrate", help="迁移数据目录并改 path.txt")
    sp.add_argument("--to", required=True)
    sp.add_argument("--game-dir", default=None)
    sp.add_argument("--ignore-running", action="store_true")
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_migrate)

    sp = sub.add_parser("users", help="列用户")
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_users)

    sp = sub.add_parser("import-dir", help="把一个文件夹里的蓝图批量导入")
    sp.add_argument("dir")
    sp.add_argument("--author", default=None)
    sp.add_argument("--data-dir", default=None)
    sp.set_defaults(func=cmd_import_dir)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
