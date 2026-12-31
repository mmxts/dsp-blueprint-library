"""Windows 双端验证。独立 EXE 验证启动与退出，源码 Qt 窗口验证远程账号权限。"""

import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QThreadPool, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dspm.auth import hash_password
from dspm.desktop.api import ApiClient, ApiError
from dspm.desktop.app import LoginDialog, MainWindow
from dspm.desktop.main import remote_data_dir
from dspm.desktop.theme import apply_theme
from dspm.desktop.widgets import BlueprintCard
from dspm.server import create_server
from dspm.store import Store
from tools.windows_smoke import powershell, require


LABELS = {"user": "Beta 用户端", "admin": "Beta 管理员端"}


def check_client(root, edition):
    # 本次只浏览，不编辑草稿。客户端可以创建空配置目录，但不应落盘任何文件。
    profile = root / f"remote-beta-{edition}"
    require(profile.is_dir() and any(profile.iterdir()), "Missing isolated Beta profile")
    require(all(p.is_dir() for p in root.rglob("*")), "Unexpected local library or saved client data")


def check_exe(exe, edition, base, root):
    exe = exe.resolve(strict=True)
    before = set(exe.parent.rglob("*"))
    powershell(r"""
        $p = Start-Process -FilePath $env:BETA_EXE -PassThru -ArgumentList @(
            '--server', $env:BETA_ORIGIN, '--data-dir', ('"' + $env:BETA_ROOT + '"'))
        try {
            $null = $p.Handle
            for ($i = 0; $i -lt 120; $i++) {
                $p.Refresh()
                if ($p.HasExited) { throw 'Beta ended before startup' }
                if ($p.MainWindowHandle -ne 0 -and $p.MainWindowTitle.StartsWith('DSP') -and
                    $p.MainWindowTitle.Contains($env:BETA_LABEL) -and
                    $p.MainWindowTitle.Contains($env:BETA_ORIGIN) -and $p.Responding) {
                    if (-not $p.CloseMainWindow() -or -not $p.WaitForExit(10000) -or $p.ExitCode -ne 0) {
                        throw 'Beta did not exit normally'
                    }
                    exit 0
                }
                Start-Sleep -Milliseconds 250
            }
            throw 'Missing responsive Beta window with expected edition and origin'
        } finally {
            if (-not $p.HasExited) { $p.Kill(); $null = $p.WaitForExit(5000) }
        }
    """, BETA_EXE=str(exe), BETA_ORIGIN=base, BETA_LABEL=LABELS[edition], BETA_ROOT=str(root))
    check_client(root, edition)
    require(set(exe.parent.rglob("*")) == before, "Beta wrote data into the package")


def check_login(window, edition, role, account):
    uid, password = account
    dlg = LoginDialog(window)
    try:
        dlg.show()
        QTest.qWait(100)
        require(not window.needs_setup and not dlg.remember.isVisible() and not dlg.remember.isChecked(),
                "Unexpected setup or remember option")
        dlg.login_username.setText(role)
        dlg.login_password.setText(password)
        QTest.keyClick(dlg.login_password, Qt.Key_Return)
        if edition == "user" and role == "admin":
            require(dlg.user is None and "管理员端" in dlg.err.text() and not window.api.me()["user"],
                    "User edition did not reject administrator login")
            return
        require(dlg.user and dlg.user["id"] == uid and not dlg.isVisible(), "Beta login failed")
        window.set_user(dlg.user)
    finally:
        dlg.close()
        dlg.deleteLater()


def check_roles(edition, base, root, accounts, output, passed):
    api = ApiClient(base, remote=True)
    profile = remote_data_dir(root, base, api.me(timeout=10)["beta_instance"])
    backend = SimpleNamespace(local_enabled=False, remote=True, stop=api.close)
    window = MainWindow(api, backend, profile)
    try:
        window.resize(1120, 720)
        window.show()
        badge = window.sidebar.findChild(QLabel, "betaEdition")
        require(badge and badge.text() == LABELS[edition] and badge.isVisible(), "Missing edition badge")
        button = window.sidebar.admin_btn
        if edition == "user":
            buttons = window.sidebar.findChildren(QPushButton)
            require(button is None and not any("进入管理端" in b.text() for b in buttons), "Admin entry in user edition")
            check_login(window, edition, "admin", accounts["admin"])
            passed.append("user-rejects-admin-login")
        else:
            require(button and not button.isVisible(), "Invalid signed-out admin entry")
        for role in (["member"] if edition == "user" else ["member", "admin"]):
            check_login(window, edition, role, accounts[role])
            window.show_page("catalog")
            deadline = time.monotonic() + 12
            while window.catalog_page.request.loading:
                require(time.monotonic() < deadline, "Remote catalog timeout")
                QTest.qWait(20)
            QTest.qWait(100)
            cards = window.catalog_page.scroll.widget().findChildren(BlueprintCard)
            require(len(cards) == 1 and cards[0].bp["title"] == "灰测样例", "Wrong remote catalog")
            require(bool(button and button.isVisible()) == (role == "admin"), "Wrong admin entry visibility")
            check_client(root, edition)
            name = f"beta-{edition}-{role}"
            require(window.grab().save(str(output / f"{name}.png")), "Cannot save Beta screenshot")
            passed.append(name)
            if edition == "admin" and role == "member":
                # 管理员端允许发出请求，检查实际 HTTP 错误正文，避免把客户端拦截当成服务端鉴权。
                try:
                    api.get("/api/admin/users")
                except ApiError as exc:
                    require(exc.status == 403 and exc.data.get("error"), "Expected server HTTP 403")
                else:
                    raise RuntimeError("Member received administrative data")
                passed.append("server-rejects-member-403")
            elif role == "admin":
                QTest.mouseClick(button, Qt.LeftButton)
                require(window._admin_window and window._admin_window.isVisible(), "Cannot open admin panel")
                deadline = time.monotonic() + 12
                while window._admin_window.page.bp_request.loading:
                    require(time.monotonic() < deadline, "Admin catalog timeout")
                    QTest.qWait(20)
                passed.append("admin-opens-panel")
            window.logout()
            require(not api.me()["user"] and not window._admin_window and not (button and button.isVisible()),
                    "Session or admin entry survived logout")
    finally:
        window.close()
        require(QThreadPool.globalInstance().waitForDone(10000), "Pending Beta background task")
        window.deleteLater()
    check_client(root, edition)


def exercise(args, root, report):
    data = root / "service"
    db = Store(data / "dspm.db")
    accounts = {}
    for role, display in (("member", "灰测用户"), ("admin", "灰测管理员")):
        password = secrets.token_urlsafe()
        uid = db.create_user(role, hash_password(password), display, role=role)
        accounts[role] = uid, password
    owner = accounts["admin"][0]
    db.insert_blueprint({"fingerprint": "f" * 64, "title": "灰测样例", "author_id": owner,
                         "uploader_id": owner, "author_name": "灰测管理员"})
    until = int(time.time()) + 600
    db.set_setting("beta_until", str(until))
    server = create_server(data, host="127.0.0.1", port=0, remote=True,
                           auto_sync=False, local_enabled=False, beta_until=until)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        for edition, exe in (("user", args.user), ("admin", args.admin)):
            check_exe(exe, edition, base, root / f"packaged-{edition}")
            report["packaged_start_exit"].append(edition)
            with patch.object(sys, "_dspm_edition", edition, create=True):
                check_roles(edition, base, root / f"source-{edition}", accounts, args.output, report["source_qt"])
            with db.conn() as connection:
                require(not connection.execute("SELECT 1 FROM sessions LIMIT 1").fetchone(), "Live Beta session")
    finally:
        server.app.stop()
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("--user", "--admin", "--output"):
        parser.add_argument(option, type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Beta smoke requires Windows")
    args.output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    require(app.platformName() == "windows", "Expected Windows native Qt")
    apply_theme(app)
    app.setQuitOnLastWindowClosed(False)
    report = {"packaged_start_exit": [], "source_qt": [], "complete": False}
    unexpected = []

    def dismiss_error():
        dialog = app.activeModalWidget()
        if isinstance(dialog, QMessageBox):
            unexpected.append(True)
            dialog.reject()

    guard = QTimer(app)
    guard.timeout.connect(dismiss_error)
    guard.start(100)
    try:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            os.environ.update(DSPM_DATA=str(root / "unused"), DSP_GAME_DIR=str(root / "game"), DSPM_UPDATE_URL="")
            exercise(args, root, report)
            require(not unexpected and not (root / "unused").exists(), "Unexpected dialog or local data")
        report["complete"] = True
    finally:
        guard.stop()
        (args.output / "beta-checks.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
