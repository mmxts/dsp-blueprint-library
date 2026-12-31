"""从固定版源码启动原生 Windows 客户端，连接独立的回环服务并订阅真实测试样例。"""

from contextlib import closing
import secrets
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QEvent, QThreadPool, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from dspm.auth import hash_password
from dspm.desktop.api import ApiClient
from dspm.desktop.app import LoginDialog, MainWindow
from dspm.desktop.main import remote_data_dir
from dspm.desktop.theme import apply_theme
from dspm.desktop.widgets import BlueprintCard
from dspm.importer import import_directory
from dspm.server import create_server
from dspm.store import Store


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _click(widget):
    QTest.qWait(60)
    _require(widget.isEnabled() and widget.visibleRegion().contains(widget.rect().center()),
             "操作控件不可用或不可见")
    QTest.mouseClick(widget, Qt.LeftButton)


def _browse(window, password, uid, bid, output):
    unexpected = []
    submitted = None
    deadline = time.monotonic() + 20

    def handle_modal():
        nonlocal password, submitted
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, LoginDialog):
            if dialog is submitted and time.monotonic() < deadline:
                return
            if password and not dialog.remember.isVisible() and not dialog.remember.isChecked():
                dialog.login_username.setText("reader")
                dialog.login_password.setText(password)
                submitted = dialog
                password = None
                QTest.keyClick(dialog.login_password, Qt.Key_Return)
                return
        elif not isinstance(dialog, QMessageBox):
            return
        unexpected.append(True)
        dialog.reject()

    def ready(page, *, subscribed=False):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            QApplication.processEvents()
            _require(not unexpected, "窗口出现非预期提示")
            if (window.stack.currentWidget() is page and not page.request.loading
                    and (not subscribed or (page._bp or {}).get("subscribed"))):
                QTest.qWait(100)
                return
            time.sleep(0.01)
        raise RuntimeError("远程蓝图页面未在时限内完成加载")

    guard = QTimer(window)
    guard.timeout.connect(handle_modal)
    guard.start(100)
    try:
        window.resize(1120, 720)
        window.show()
        _require(not window.user and not window.needs_setup, "远程登录状态异常")
        _click(window.sidebar.user_btn)
        _require(window.user and window.user["id"] == uid and window.api.me()["user"]["id"] == uid,
                 "普通用户登录失败")
        catalog = window.catalog_page
        ready(catalog)
        cards = catalog.scroll.widget().findChildren(BlueprintCard)
        _require(len(cards) == 1 and cards[0].bp["id"] == bid, "未显示导入的样例")
        _require(window.grab().save(str(output / "pr1-catalog.png")), "蓝图广场截图失败")
        _click(cards[0])
        detail = window.detail_page
        ready(detail)
        _require(detail._bp and detail._bp["id"] == bid and detail._bp["price"] == 0
                 and not detail._bp["subscribed"], "样例价格或初始订阅状态错误")
        buttons = [b for b in detail.scroll.widget().findChildren(QPushButton) if b.text() == "订阅这张蓝图"]
        _require(len(buttons) == 1, "未找到唯一订阅按钮")
        detail.scroll.ensureWidgetVisible(buttons[0])
        _click(buttons[0])
        ready(detail, subscribed=True)
        items = window.api.get("/api/me/subscriptions")["items"]
        _require([item["id"] for item in items] == [bid], "订阅清单与样例不符")
        _require(window.grab().save(str(output / "pr1-subscribed.png")), "已订阅详情截图失败")
        _click(window.sidebar.user_btn)
        _require(not window.user and not window.api.me()["user"] and not unexpected, "远程退出失败")
    finally:
        guard.stop()


def exercise(service: Path, fixture: Path, output: Path) -> list[str]:
    _require(sys.platform == "win32", "仅支持 Windows")
    app = QApplication([])
    _require(app.platformName() == "windows", "需要原生 Windows Qt 窗口")
    apply_theme(app)
    service.mkdir(mode=0o700)
    client = service.parent / "handshake-client"
    client.mkdir(mode=0o700)
    samples = service / "samples"
    samples.mkdir()
    shutil.copyfile(fixture, samples / "blueprint1.txt")
    store = Store(service / "dspm.db")
    owner = store.create_user("owner", hash_password(secrets.token_urlsafe()), "样例作者", role="admin")
    password = secrets.token_urlsafe()
    uid = store.create_user("reader", hash_password(password), "测试读者")
    imported = import_directory(store, service / "uploads", samples, author_id=owner, author_name="样例作者")
    _require(imported["imported"] == 1, "测试样例导入失败")
    bid = store.list_blueprints()["items"][0]["id"]
    store.update_blueprint(bid, price=0)
    points = store.get_user(uid)["points"]
    server = create_server(service, host="127.0.0.1", port=0, remote=True, local_enabled=False, auto_sync=False)
    server.daemon_threads = False
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with closing(ApiClient(f"http://127.0.0.1:{server.server_port}", remote=True)) as api:
            backend = SimpleNamespace(local_enabled=False, remote=True, stop=api.close)
            window = MainWindow(api, backend, remote_data_dir(client, api.base))
            try:
                _browse(window, password, uid, bid, output)
                with store.conn() as db:
                    _require(not db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone(), "退出后服务端仍有会话")
                _require(store.is_subscribed(uid, bid) and store.get_user(uid)["points"] == points,
                         "订阅未持久化或免费样例扣分")
            finally:
                window.close()
                drained = QThreadPool.globalInstance().waitForDone(10000)
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.DeferredDelete)
                app.processEvents()
                del window
        _require(drained, "后台请求尚未结束")
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        server.app.stop()
    _require(all(p.is_dir() for p in client.rglob("*")), "远程客户端写入了非预期文件")
    return ["原生窗口登录并浏览远程样例", "免费订阅已保存且未扣分", "退出后服务端会话失效",
            "客户端未写入本机库或登录凭据"]
