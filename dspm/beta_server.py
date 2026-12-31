"""一次性灰测服务。只在本次创建的私有临时目录中发放账号、建库和回收数据。"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import weakref
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path

from . import auth, server
from .importer import import_directory
from .store import Store, StoreError


def _restrict_folder(root):
    # Python 3.11 在 Windows 上可能忽略 mode=0700。写入任何数据前限制继承权限。
    if os.name == "nt":
        system = Path(os.environ["SystemRoot"]) / "System32"
        info = subprocess.check_output([system / "whoami.exe", "/user", "/fo", "csv", "/nh"], timeout=10)
        sid = re.search(rb'"(S-1-[0-9-]+)"\s*$', info)
        if not sid:
            raise OSError("无法确认当前 Windows 用户。")
        subprocess.run([system / "icacls.exe", root, "/inheritance:r", "/grant:r",
                        "*" + sid[1].decode("ascii") + ":(OI)(CI)F"],
                       check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _issue(store, directory, index, until):
    name = "beta_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(24)
    role = "admin" if index == 0 else "member"
    label = "灰测管理员" if not index else f"灰测{index:03d}"
    uid = store.create_user(name, auth.hash_password(password), label, role=role, require_empty=not index)
    filename = "admin.json" if not index else f"user-{index:03d}.json"
    with (directory / filename).open("x", encoding="utf-8") as f:
        json.dump({"username": name, "password": password, "role": role, "expires_at": until}, f)
    return uid


def _samples(root, store, admin):
    fixtures = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    samples = root / "samples"
    samples.mkdir()
    for name in ("blueprint1.txt", "blueprint2.txt", "blueprint3.txt",
                 "blueprint_dyson.txt", "blueprint_mecha.mecha"):
        path = fixtures / name
        if not path.is_file() or path.resolve() != path:
            raise ValueError("缺少项目测试样例。")
        shutil.copyfile(path, samples / name)
    result = import_directory(store, root / "service" / "uploads", samples,
                              author_id=admin, author_name="灰测样例")
    if result["imported"] != 5:
        raise ValueError("导入测试样例失败。")
    with store.conn() as c:
        c.execute("UPDATE blueprints SET price=0")


@contextmanager
def _trial(minutes, count, port, samples=False):
    if not 1 <= minutes <= 10080 or not 1 <= count <= 100 or not 0 <= port <= 65535:
        raise ValueError("灰测时长限 1～10080 分钟，普通账号限 1～100 个，端口范围 0～65535。")
    temp = tempfile.TemporaryDirectory(prefix="dspm-beta-")
    root = Path(temp.name).resolve()
    try:
        _restrict_folder(root)
        credentials = root / "credentials"
        credentials.mkdir()
        data = root / "service"
        store = Store(data / "dspm.db")
        until = int(time.time()) + minutes * 60
        deadline = time.monotonic() + minutes * 60
        store.set_setting("beta_until", str(until))
        admin = _issue(store, credentials, 0, until)
        for index in range(1, count + 1):
            _issue(store, credentials, index, until)
        if samples:
            _samples(root, store, admin)
        srv = server.create_server(data, host="127.0.0.1", port=port, remote=True,
                                   allow_registration=False, beta_until=until)
        # 停机时唤醒读写中的套接字，等所有请求结束后再撤销会话、回收临时目录。
        sockets = weakref.WeakSet()
        verify = srv.verify_request

        def track(conn, address):
            sockets.add(conn)
            return time.time() < until and time.monotonic() < deadline and verify(conn, address)

        srv.verify_request = track
        srv.daemon_threads = False
        try:
            yield srv, credentials, deadline
        finally:
            srv.app.stop()
            for conn in list(sockets):
                with suppress(OSError):
                    conn.shutdown(socket.SHUT_RDWR)
            srv.server_close()
            with store.conn() as c:
                c.execute("DELETE FROM sessions")
                c.execute("UPDATE settings SET value='1' WHERE key='beta_until'")
            # 即使将来新增业务表约束导致账号清除失败，也不能回滚会话撤销。
            with store.conn() as c:
                c.execute("DELETE FROM users")
    finally:
        try:
            temp.cleanup()
        except OSError:
            print(f"灰测临时目录清理未完成，请停止相关进程并核查残留文件：{root}", file=sys.stderr)
            raise


def _serve(srv, deadline):
    while True:
        remaining = min(srv.app.beta_until - time.time(), deadline - time.monotonic())
        if remaining <= 0:
            return
        srv.timeout = min(0.25, remaining)
        srv.handle_request()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=120, help="灰测时长（分钟）")
    parser.add_argument("--count", type=int, default=10, help="普通账号数量，另发一个管理员账号")
    parser.add_argument("--port", type=int, default=8765, help="回环监听端口")
    parser.add_argument("--samples", action="store_true", help="导入项目自带五个免费样例")
    args = parser.parse_args(argv)
    try:
        with _trial(args.minutes, args.count, args.port, args.samples) as (srv, directory, deadline):
            expiry = datetime.fromtimestamp(srv.app.beta_until).astimezone().isoformat()
            print(f"灰测入口 http://127.0.0.1:{srv.server_port}  到期时间 {expiry}", flush=True)
            print(f"一次性账号文件位于 {directory}，请只私下交付各自的文件。", flush=True)
            _serve(srv, deadline)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, StoreError, sqlite3.Error, subprocess.SubprocessError):
        print("灰测服务未能正常运行，请检查参数、端口、临时目录权限和样例。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
