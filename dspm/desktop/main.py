"""桌面程序入口：起本地服务 → 开 Qt 窗口。"""

from __future__ import annotations

import argparse
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication

from .. import dysonmod
from ..config import get_data_dir
from ..server import create_server
from .api import ApiClient
from .app import MainWindow
from .theme import apply_theme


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
    parser = argparse.ArgumentParser(prog="dspm-desktop", description="戴森球计划蓝图管理平台 · 桌面版")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--port", type=int, default=0, help="本地服务端口，默认自动选空闲端口")
    args = parser.parse_args(argv)

    data_dir = get_data_dir(args.data_dir)
    # 一键应用的协议文件放数据目录里，并通过注册表告诉游戏插件去哪找
    dysonmod.init_protocol_dir(data_dir)

    app = QApplication(sys.argv)
    app.setApplicationName("DSP蓝图库")
    app.setApplicationDisplayName("戴森球计划蓝图管理平台")
    apply_theme(app)

    # 不搞后台定时同步了：只在订阅 / 主动点「立即同步」时同步，软件平时几乎不占 CPU。
    srv = create_server(data_dir, host="127.0.0.1", port=args.port,
                        local_enabled=True, auto_sync=False, sync_interval=20.0)
    threading.Thread(target=srv.serve_forever, daemon=True, name="dspm-local-http").start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    api = ApiClient(base, cookie_path=str(data_dir / "desktop_cookies.txt"))
    win = MainWindow(api, srv.app, data_dir)
    win.show()
    try:
        return app.exec()
    finally:
        try:
            srv.app.stop()
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
