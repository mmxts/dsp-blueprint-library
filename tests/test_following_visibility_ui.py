"""隐藏、重新进入、恢复显示及切换账号。"""

import os
import time
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class FollowingVisibilityUiTest(unittest.TestCase):
    def test_toggle_and_reopen(self):
        from dspm.desktop.connections import ConnectionsPage
        from dspm.desktop.tasks import OperationDialog

        app = QApplication.instance() or QApplication([])
        win = QMainWindow()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        win.user = {"id": 1}
        win.api = Mock()
        win.go_back = Mock()
        win.level_name_of = lambda _: "会员"
        peer = {"id": 2, "display_name": "作者"}
        shown = {"users": [peer], "hidden": False}
        hidden = {"users": [], "hidden": True}
        win.api.get.side_effect = [shown, hidden, hidden, shown, {"users": []}, hidden, shown]
        page = ConnectionsPage(win)
        win.setCentralWidget(page)
        win.setAttribute(Qt.WA_DontShowOnScreen, True)
        win.resize(916, 650)
        win.show()

        def check(label, cards):
            deadline = time.monotonic() + 5
            while page.request.loading or any(d.running for d in win.findChildren(OperationDialog)):
                if time.monotonic() > deadline:
                    self.fail("关注列表未就绪")
                QTest.qWait(5)
            app.processEvents()
            self.assertEqual(page.visibility.isVisible(), bool(label))
            if label:
                self.assertEqual(page.visibility.text(), label)
            self.assertEqual(len(page.scroll.widget().findChildren(QPushButton)), cards)

        page.load("following")
        check("隐藏关注列表", 1)
        QTest.mouseClick(page.visibility, Qt.LeftButton)
        check("显示关注列表", 0)
        win.api.post.assert_called_once_with("/api/me/following-visibility",
                                              {"expected_user_id": 1, "hidden": True})
        page.load("following")
        check("显示关注列表", 0)
        QTest.mouseClick(page.visibility, Qt.LeftButton)
        check("隐藏关注列表", 1)
        win.api.post.assert_called_with("/api/me/following-visibility",
                                         {"expected_user_id": 1, "hidden": False})
        page.reset_account()
        check("", 0)
        win.user = {"id": 2}
        page.load("followers")
        check("", 0)
        win.user = {"id": 3, "level": 6}
        page.load("following")
        check("", 0)
        page.load("following")
        check("", 1)
        self.assertEqual(win.api.post.call_count, 2)
