"""远程设置下的个人云备份。使用隔离路径与模拟传输，不打开系统文件选择器。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QFileDialog, QInputDialog, QLineEdit, QMainWindow, QMessageBox,
        QPlainTextEdit, QPushButton, QScrollArea, QTableWidget,
    )
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class CloudUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop import cloud
        from dspm.desktop.app import SettingsPage

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.win = QMainWindow()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.user = {"id": 7, "level": 5, "username": "remote", "display_name": "测试成员"}
        self.win.api = Mock(remote=True, base="https://example.invalid")
        self.win.backend = SimpleNamespace(local_enabled=False)
        self.win.open_login = Mock()
        self.win.level_name_of = lambda _: "普通用户"
        self.page = SettingsPage(self.win)
        self.win.setCentralWidget(self.page)
        self.win.resize(916, 680)
        self.win.show()
        self.page.refresh()
        self.app.processEvents()

        self.items = [{"id": 12, "kind": "factory", "fingerprint": "A" * 32,
                       "name": "样例工厂", "reference": False},
                      {"id": 15, "kind": "mecha", "fingerprint": "B" * 64,
                       "name": "订阅外观", "reference": True}]
        self.entries = self.mock(cloud, "entries", self.items)
        self.backup = self.mock(cloud, "backup", ["样例已备份"])
        self.restore = self.mock(cloud, "restore", ["已保留本机版本"])
        self.delete = self.mock(cloud, "delete", ["已移除选中项"])
        self.question = self.mock(QMessageBox, "question", QMessageBox.No)
        self.files = self.mock(QFileDialog, "getOpenFileNames", ([], ""))
        self.folder = self.mock(QFileDialog, "getExistingDirectory", "")

    def mock(self, owner, name, value):
        context = patch.object(owner, name, return_value=value)
        self.addCleanup(context.stop)
        return context.start()

    def click(self, name):
        from dspm.desktop.tasks import OperationDialog

        button = self.win.findChild(QPushButton, name)
        self.assertIsNotNone(button, name)
        if name == "cloudBackup":
            self.page.findChild(QScrollArea).ensureWidgetVisible(button)
        self.assertTrue(button.isVisible() and button.isEnabled(), name)
        QTest.mouseClick(button, Qt.LeftButton)
        deadline = time.monotonic() + 5
        while any(op.running for op in self.win.findChildren(OperationDialog)):
            self.assertLess(time.monotonic(), deadline, name)
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()

    def open_cloud(self):
        from dspm.desktop.cloud_dialog import CloudDialog

        self.click("cloudBackup")
        self.dialog = self.win.findChild(CloudDialog)
        self.assertTrue(self.dialog.isVisible())
        self.table = self.dialog.findChild(QTableWidget, "cloudEntries")
        self.result = self.dialog.findChild(QPlainTextEdit, "cloudResult")

    def test_only_remote_members_can_open_and_account_switch_closes(self):
        self.open_cloud()
        self.entries.assert_not_called()
        for remote, user in ((True, None), (True, {"id": 9, "level": 6}), (False, {"id": 7, "level": 5})):
            self.win.api.remote = remote
            self.win.user = user
            self.page.refresh()
            self.app.processEvents()
            self.assertIsNone(self.page.findChild(QPushButton, "cloudBackup"))
            self.assertIsNone(self.page._cloud_dialog)
        self.backup.assert_not_called()

    def test_cancel_file_picker_or_refuse_upload_makes_no_request(self):
        self.open_cloud()
        self.click("cloudFiles")
        self.question.assert_not_called()
        self.files.return_value = ([str(self.root / "测试.txt")], "")
        self.click("cloudFiles")
        self.click("cloudLibrary")
        self.assertEqual(self.question.call_count, 2)
        self.assertEqual(self.question.call_args.args[-1], QMessageBox.No)
        self.backup.assert_not_called()
        self.entries.assert_not_called()
        self.question.return_value = QMessageBox.Yes
        self.click("cloudLibrary")
        self.backup.assert_called_once_with(self.win.api, 7, library=True)
        self.assertEqual(self.table.rowCount(), 2)
        self.assertIn("样例已备份", self.result.toPlainText())

    def test_cancel_local_password_and_keep_it_out_of_reports(self):
        self.open_cloud()
        self.folder.return_value = str(self.root)
        self.question.return_value = QMessageBox.Yes
        with patch.object(QInputDialog, "getText", side_effect=[("local", True), ("", False)]):
            self.click("cloudLocal")
        self.backup.assert_not_called()
        with patch.object(QInputDialog, "getText", side_effect=[("local", True), ("sample-secret", True)]) as ask:
            self.click("cloudLocal")
        self.assertIn(QLineEdit.Password, ask.call_args.args)
        self.backup.assert_called_once_with(self.win.api, 7, local=(self.root, "local", "sample-secret"))
        self.assertNotIn("sample-secret", self.result.toPlainText())

    def test_only_confirmed_selected_row_is_restored_or_deleted(self):
        self.open_cloud()
        self.click("cloudRefresh")
        self.entries.assert_called_once_with(self.win.api, 7)
        self.assertEqual(self.table.rowCount(), 2)
        self.assertFalse(self.table.selectedItems())
        self.assertFalse(self.dialog.findChild(QPushButton, "cloudRestore").isEnabled())
        self.assertFalse(self.dialog.findChild(QPushButton, "cloudDelete").isEnabled())
        self.assertEqual(self.table.item(0, 2).text(), "私有原件")
        self.assertEqual(self.table.item(1, 2).text(), "库内引用")
        self.table.selectRow(1)
        self.folder.return_value = str(self.root)
        self.click("cloudRestore")
        self.click("cloudDelete")
        self.restore.assert_not_called()
        self.delete.assert_not_called()
        self.question.return_value = QMessageBox.Yes
        self.click("cloudRestore")
        self.restore.assert_called_once_with(self.win.api, 7, self.items[1:], self.root)
        self.assertIn("已保留本机版本", self.result.toPlainText())
        self.table.selectRow(1)
        self.entries.return_value = self.items[:1]
        self.click("cloudDelete")
        self.delete.assert_called_once_with(self.win.api, 7, self.items[1:])
        self.assertEqual(self.table.rowCount(), 1)

    def test_changed_account_during_confirmation_does_not_delete(self):
        self.open_cloud()
        self.click("cloudRefresh")
        self.table.selectRow(0)

        def switch_account(*args):
            self.win.user = {"id": 77, "level": 5}
            return QMessageBox.Yes

        self.question.side_effect = switch_account
        self.click("cloudDelete")
        self.question.assert_called_once()
        self.delete.assert_not_called()

    def test_account_switch_during_transfer_discards_late_result(self):
        from PySide6.QtCore import QCoreApplication, QEvent

        self.open_cloud()
        self.question.return_value = QMessageBox.Yes
        # 分离工作线程和界面回调，确定性模拟请求在旧窗口销毁之后才返回。
        with patch("dspm.desktop.cloud_dialog.run_operation") as run:
            self.click("cloudLibrary")
        work, finished = run.call_args.args[-2:]

        def switch_account(*args, **kwargs):
            self.win.user = {"id": 77, "username": "other", "level": 5}
            self.page.refresh()
            QCoreApplication.sendPostedEvents(self.dialog, QEvent.DeferredDelete)
            self.app.processEvents()
            return ["上一账号的结果"]

        self.backup.side_effect = switch_account
        response = work(None)
        self.assertIsNone(self.page._cloud_dialog)
        self.entries.assert_not_called()
        self.open_cloud()
        finished(response)
        self.assertEqual(self.table.rowCount(), 0)
        self.assertFalse(self.result.toPlainText())

    def test_failed_refresh_removes_old_selection_and_hides_raw_error(self):
        self.open_cloud()
        self.click("cloudRefresh")
        self.click("cloudSelectAll")
        self.assertTrue(self.dialog.findChild(QPushButton, "cloudDelete").isEnabled())
        self.entries.side_effect = ValueError("sensitive-details")
        self.click("cloudRefresh")
        self.assertEqual(self.table.rowCount(), 0)
        self.assertFalse(self.dialog.findChild(QPushButton, "cloudDelete").isEnabled())
        self.assertNotIn("sensitive-details", self.result.toPlainText())
        self.assertIn("失败", self.result.toPlainText())
