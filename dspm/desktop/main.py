"""桌面程序入口。标准版可启动本地服务，两个 Beta 版仅连接远程 API。"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
import threading
import traceback
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from .. import auth, dysonmod
from ..config import get_data_dir
from ..paths import is_link_or_junction
from ..server import create_server
from .api import ApiClient, ApiError, normalize_server_url
from .app import MainWindow
from .edition import edition, label
from .library import check_library
from .theme import apply_theme
from .widgets import literal_text


def main(argv=None) -> int:
    try:
        return _main(argv)
    except Exception:
        # 窗口版没控制台，崩了至少留下个日志
        try:
            import tempfile
            Path(tempfile.gettempdir()).joinpath("dspm-desktop-crash.log").write_text(
                traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise


def _main(argv=None) -> int:
    beta = edition() != "standard"
    parser = argparse.ArgumentParser(prog="dspm-desktop", description="戴森球计划蓝图管理平台 · 桌面版")
    parser.add_argument("--data-dir", default=None)
    target = parser.add_mutually_exclusive_group()
    if not beta:
        target.add_argument("--port", type=int, default=0, help="本地服务端口，默认自动选空闲端口")
    target.add_argument("--server", help="只连接指定的 HTTPS 远程服务，回环测试可用 HTTP")
    args = parser.parse_args(argv)

    data_dir = get_data_dir(args.data_dir)
    app = QApplication(sys.argv)
    title = f"DSP蓝图库 · {label()}" if beta else "DSP蓝图库"
    app.setApplicationName(title)
    app.setApplicationDisplayName(title if beta else "戴森球计划蓝图管理平台")
    apply_theme(app)

    if beta or args.server is not None:
        prompt = args.server is None
        address = args.server or ""
        while True:
            if prompt:
                address, accepted = QInputDialog.getText(
                    None, title, "请输入可信的 HTTPS 服务器根地址，回环测试可使用 HTTP。", text=address)
                if not accepted:
                    return 0
                address = address.strip()
            try:
                return _run_remote(app, data_dir, address)
            except (ApiError, OSError, ValueError) as exc:
                QMessageBox.warning(None, title if beta else "无法打开远程蓝图库", literal_text(str(exc)))
                if not prompt:
                    return 1

    previous = None
    while True:
        try:
            if previous is not None:
                check_library(data_dir)
            status, next_data_dir = _run_library(app, data_dir, args.port)
        except (OSError, sqlite3.Error, ValueError) as exc:
            if previous is None:
                raise
            if data_dir == previous:
                QMessageBox.warning(None, "原库也无法打开", f"{exc}\n\n请确认目录可用后再启动。\n{previous}")
                return 1
            QMessageBox.warning(None, "无法切换蓝图库", f"{exc}\n\n将重新打开原库。\n{previous}")
            data_dir = previous  # 回退也必须打开已有的库，不能自动创建空库。
            continue
        if next_data_dir is None:
            return status
        previous, data_dir = data_dir, next_data_dir


def remote_data_dir(root: Path, base: str, beta_instance: str = "") -> Path:
    """同一来源的不同账号仍由 SubmissionDraft 按用户编号分开保存。"""
    identity = normalize_server_url(base)
    if beta_instance:
        identity += "\n" + beta_instance
    name = hashlib.sha256(identity.encode("ascii")).hexdigest()[:32]
    version = edition()
    parent = root.resolve() / ("remote" if version == "standard" else f"remote-beta-{version}")
    profile = parent / name
    for path in (parent, profile, profile / "drafts"):
        if is_link_or_junction(path):
            raise ValueError("远程配置目录不能使用链接或目录联接。")
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    return profile


def _run_remote(app, root: Path, base: str) -> int:
    api = ApiClient(base, remote=True)
    try:
        # 先确认服务类型，连接失败不能退回本机库或显示登录表单。
        info = api.me(timeout=10)
        profile = remote_data_dir(root, api.base, info.get("beta_instance", ""))
        backend = SimpleNamespace(local_enabled=False, remote=True, stop=api.close)
        win = MainWindow(api, backend, profile)
        win.show()
        status = app.exec()
        win.deleteLater()
        return status
    finally:
        api.close()


def _run_library(app, data_dir: Path, port: int) -> tuple[int, Path | None]:
    """切换到恢复副本前先关闭当前服务，客户端、登录状态和本机路径均按库隔离。"""
    # 每次启动及切换库均重新生成，只在同一进程的客户端和服务端之间传递。
    desktop_token = auth.new_token()
    srv = create_server(data_dir, host="127.0.0.1", port=port, desktop_token=desktop_token,
                        local_enabled=True, auto_sync=False, sync_interval=20.0)
    threading.Thread(target=srv.serve_forever, daemon=True, name="dspm-local-http").start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        api = ApiClient(base, cookie_path=str(data_dir / "desktop_cookies.txt"), desktop_token=desktop_token)
        win = MainWindow(api, srv.app, data_dir)
        dysonmod.init_protocol_dir(data_dir)
        win.show()
        status = app.exec()
        win.deleteLater()
        return status, win.next_data_dir
    finally:
        srv.app.stop()
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
