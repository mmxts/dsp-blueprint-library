"""评审规则在没有案件时也能查阅。"""

import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class ReviewRulesUiTest(unittest.TestCase):
    def test_read_rules_without_a_case(self):
        from dspm.desktop.app import ArbitrationPage

        qt = QApplication.instance() or QApplication([])
        window = Mock(user=None)
        window.api.get.return_value = {"cases": []}
        page = ArbitrationPage(window)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.setAttribute(Qt.WA_DontShowOnScreen)
        page.resize(916, 680)
        page.refresh()
        page.show()
        qt.processEvents()

        entry, = [b for b in page.findChildren(QPushButton) if b.text() == "评审规则"]
        self.assertTrue(entry.isVisible() and entry.isEnabled())
        with patch.object(QMessageBox, "information") as show_rules:
            QTest.mouseClick(entry, Qt.LeftButton)
        show_rules.assert_called_once()
        parent, title, body = show_rules.call_args.args
        self.assertIs(parent, page)
        self.assertEqual(title, "评审规则")
        for phrase in ("文明交流", "禁止辱骂", "参与争吵", "可能导致账号被封禁",
                       "48 小时", "11 人", "提前结案", "无人投票则流局", "讨论不计票"):
            self.assertIn(phrase, body)
        window.api.post.assert_not_called()
