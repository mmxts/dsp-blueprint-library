"""两个 Beta 发行版共用界面时，管理入口同时受发行版和账号权限限制。"""

import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class BetaUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import app

        cls.ui = app
        cls.app = QApplication.instance() or QApplication([])

    def window(self, edition, user=None):
        version = patch.object(sys, "_dspm_edition", edition, create=True)
        version.start()
        self.addCleanup(version.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        api = Mock(remote=True, base="https://library.example.org", allow_registration=False, session_warning="")
        api.me.return_value = {"user": user, "needs_setup": True}
        api.get.return_value = {"levels": [], "invites": [], "users": [], "reports": []}
        backend = SimpleNamespace(remote=True, local_enabled=False, stop=api.close)
        win = self.ui.MainWindow(api, backend, tmp.name)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.setAttribute(Qt.WA_DontShowOnScreen)
        win.resize(1120, 720)
        win.show()
        self.app.processEvents()
        self.assertFalse(win.needs_setup)
        self.assertTrue(win.windowTitle().startswith("DSP"))
        self.assertIn(api.base, win.windowTitle())
        return win

    def check_badge(self, win, text):
        self.assertIn(text, win.windowTitle())
        badge = win.sidebar.findChild(QLabel, "betaEdition")
        self.assertTrue(badge.isVisible())
        self.assertEqual(badge.text(), text)

    def test_user_edition_has_no_admin_button_or_window_even_with_stale_role(self):
        win = self.window("user", {"id": 8, "level": 1})
        self.check_badge(win, "Beta 用户端")
        self.assertIsNone(win.user)
        win.api.logout.assert_called_once_with()
        win.set_user({"id": 7, "username": "reader", "level": 5})
        self.assertEqual(win.user["id"], 7)
        self.assertIsNone(win.sidebar.admin_btn)
        self.assertFalse(any("进入管理端" in b.text() for b in win.findChildren(QPushButton)))
        # 模拟缓存角色变更，直接调用入口也不能打开管理窗口或标签管理。
        win.user["level"] = 2
        win.sidebar.refresh_user()
        win.api.get.reset_mock()
        win.open_admin_window()
        win.catalog_page.open_view_manager()
        self.assertIsNone(win._admin_window)
        with self.assertRaises(PermissionError):
            self.ui.AdminWindow(win)
        win.api.get.assert_not_called()

    def test_user_edition_signs_out_on_admin_promotion(self):
        win = self.window("user")
        for role in ({"level": 2}, {"level": 5, "role": "admin"}):
            with self.subTest(role=role):
                win.api.logout.reset_mock()
                win.set_user({"id": 7, "username": "reader", "level": 5})
                win.set_user({"id": 7, "username": "reader", **role})
                win.api.logout.assert_called_once_with()
                self.assertIsNone(win.user)
                self.assertEqual(win.current_key, "catalog")
                self.assertIn("Beta 管理员端", win.statusBar().currentMessage())

    def test_admin_edition_rechecks_permissions_when_same_account_changes_level(self):
        win = self.window("admin")
        self.check_badge(win, "Beta 管理员端")
        reader = {"id": 7, "username": "reader", "level": 5}
        win.set_user(reader)
        self.assertTrue(win.sidebar.admin_btn.isHidden())
        with patch.object(QMessageBox, "information"):
            win.open_admin_window()
        self.assertIsNone(win._admin_window)
        win.set_user(dict(reader, level=2))
        self.assertTrue(win.sidebar.admin_btn.isVisible())
        win.sidebar.admin_btn.click()
        self.assertTrue(win._admin_window.isVisible())
        self.assertIn("Beta 管理员端", win._admin_window.windowTitle())
        win.set_user(reader)
        self.assertIsNone(win._admin_window)
        self.assertTrue(win.sidebar.admin_btn.isHidden())

    def test_standard_edition_keeps_title_and_admin_access(self):
        win = self.window("standard")
        self.assertEqual(win.windowTitle(), "DSP 蓝图库 · 戴森球计划蓝图管理平台 · 测试版 · " + win.api.base)
        self.assertIsNone(win.sidebar.findChild(QLabel, "betaEdition"))
        win.set_user({"id": 1, "username": "owner", "level": 1})
        self.assertTrue(win.sidebar.admin_btn.isVisible())
        win.sidebar.admin_btn.click()
        self.assertEqual(win._admin_window.windowTitle(), "DSP 蓝图库 · 管理端（仅管理员）")
        win.api.logout.assert_not_called()
