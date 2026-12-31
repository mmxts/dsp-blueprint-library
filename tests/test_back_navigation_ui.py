"""详情和个人主页的返回按钮随来源更新，最小窗口仍可完整操作。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class BackNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_return_target_and_hit_area(self):
        from dspm.desktop.app import DetailPage, MainWindow, ProfilePage
        from dspm.desktop.navigation import ReturnPoint

        from dspm.desktop.connections import ConnectionsPage

        for page_type in (DetailPage, ProfilePage, ConnectionsPage):
            window = SimpleNamespace(go_back=Mock(), comparison=Mock(anchor=None), _trail=[])
            page = page_type(window)
            self.addCleanup(page.deleteLater)
            self.addCleanup(page.close)
            page.setAttribute(Qt.WA_DontShowOnScreen, True)
            page.show()
            back = page.back_button
            for width, label in ((916, "蓝图广场"), (1200, "投稿管理"), (916, "举报与反馈")):
                with self.subTest(page=page_type.__name__, width=width, label=label):
                    window._trail = [] if label == "蓝图广场" else [ReturnPoint("profile", label)]
                    page.resize(width, 720)
                    MainWindow._set_back_label(window, page)
                    self.app.processEvents()
                    self.assertEqual(page.width(), width)
                    self.assertEqual(back.text(), f"← 返回{label}")
                    self.assertGreaterEqual(back.width(), max(158, back.sizeHint().width()))
                    self.assertGreaterEqual(back.height(), 42)
                    self.assertTrue(page.rect().contains(back.geometry()))
                    if isinstance(page, DetailPage):
                        self.assertLess(back.geometry().right(), page.favorite_button.x())
                    window.go_back.reset_mock()
                    QTest.mouseClick(back, Qt.LeftButton)
                    window.go_back.assert_called_once_with()
                    window.go_back.reset_mock()
                    QTest.keyClick(back, Qt.Key_Space)
                    window.go_back.assert_called_once_with()
