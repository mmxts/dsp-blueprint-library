"""供 windows_smoke.py 调用。两个独立 Windows 客户端通过回环服务器换机。"""

import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QThreadPool, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget,
)

from dspm.desktop.api import ApiClient
from dspm.desktop.app import MainWindow
from dspm.desktop.cloud_dialog import CloudDialog
from dspm.desktop.main import remote_data_dir
from dspm.desktop.tasks import OperationDialog


def _click(parent, name):
    control = parent.findChild(QPushButton, name)
    if control is None or not control.isVisible() or not control.isEnabled():
        raise RuntimeError(f"Unavailable cloud control: {name}")
    if name == "cloudBackup":
        parent.findChild(QScrollArea).ensureWidgetVisible(control)
    QTest.qWait(50)
    center = control.rect().center()
    if not control.visibleRegion().contains(center):
        raise RuntimeError(f"Clipped cloud control: {name}")
    QTest.mouseClick(control, Qt.LeftButton)
    deadline = time.monotonic() + 15
    while any(op.running for op in parent.findChildren(OperationDialog)):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Cloud operation timed out: {name}")
        QApplication.processEvents()
        time.sleep(0.005)
    QTest.qWait(80)


@contextmanager
def _client(root, base, username, password):
    api = ApiClient(base, remote=True)
    data = remote_data_dir(root, base)
    window = None
    try:
        api.login(username, password)
        backend = SimpleNamespace(local_enabled=False, remote=True, stop=api.close)
        window = MainWindow(api, backend, data)
        window.resize(1120, 720)
        window.show()
        window.show_page("settings")
        QTest.qWait(100)
        _click(window.settings_page, "cloudBackup")
        dialog = window.findChild(CloudDialog)
        if dialog is None or not dialog.isVisible():
            raise RuntimeError("Missing cloud dialog")
        try:
            yield dialog, dialog.findChild(QTableWidget, "cloudEntries")
        finally:
            dialog.close()
    finally:
        if window is not None:
            window.close()
            QThreadPool.globalInstance().waitForDone(10000)
        api.close()
    if (data / "dspm.db").exists() or list(data.glob("*cookies*")):
        raise RuntimeError("Unexpected local library or cookie")


def exercise_cloud(root, base, username, password, output, checks):
    def capture(dialog, name):
        # 验证记录仅包含窗口中的测试样例，不截取登录框或系统文件选择器。
        report = dialog.findChild(QPlainTextEdit, "cloudResult").toPlainText()
        if (len(report.splitlines()) != 2 or password in report or str(root) in report
                or "失败" in report or "跳过" in report):
            raise RuntimeError("Missing or unsafe cloud report")
        if name == "10-cloud-repeat" and report.count("已有") != 2:
            raise RuntimeError("Repeat restore did not identify both local files")
        if not dialog.grab().save(str(output / (name + ".png"))):
            raise RuntimeError("Cloud screenshot failed")
        checks.append(name)

    def sample(n):
        path = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / f"blueprint{n}.txt"
        return path.read_text(encoding="utf-8-sig").strip().encode("utf-8")

    first, second = root / "client-a", root / "client-b"
    source, dest = first / "个人蓝图", second / "个人蓝图"
    source.mkdir(parents=True)
    dest.mkdir(parents=True)
    one, two, three = map(sample, (1, 2, 3))
    (source / "一号工厂.txt").write_bytes(one)
    (source / "二号工厂.txt").write_bytes(two)
    (dest / "一号工厂.txt").write_bytes(three)
    (dest / "本机另存.txt").write_bytes(two)

    # 只替代系统文件选择与确认提示，按钮、后台任务、网络请求和文件操作均实际执行。
    with _client(first, base, username, password) as (dialog, table):
        files = [str(p) for p in source.glob("*.txt")]
        with (patch.object(QFileDialog, "getOpenFileNames", return_value=(files, "")),
              patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)):
            _click(dialog, "cloudFiles")
        if table.rowCount() != 2:
            raise RuntimeError("Client A did not back up both selected files")
        capture(dialog, "10-cloud-backup")

    with _client(second, base, username, password) as (dialog, table):
        _click(dialog, "cloudRefresh")
        if table.rowCount() != 2:
            raise RuntimeError("Client B did not receive the cloud inventory")
        expected = {"一号工厂.txt": three, "本机另存.txt": two, "一号工厂 (2).txt": one}
        for attempt in ("restore", "repeat"):
            _click(dialog, "cloudSelectAll")
            with (patch.object(QFileDialog, "getExistingDirectory", return_value=str(dest)),
                  patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as confirmation):
                _click(dialog, "cloudRestore")
                confirmation.assert_called_once()
            if {p.name: p.read_bytes() for p in dest.iterdir()} != expected:
                raise RuntimeError("Restore changed existing files, lost data or created duplicates")
            capture(dialog, f"10-cloud-{attempt}")
    checks.append("cloud-two-clients-preserve-conflicts-and-deduplicate")
