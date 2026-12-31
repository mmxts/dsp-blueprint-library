"""管理端待处理列表使用举报快照，处理操作只发送举报编号及处理结论。"""

import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class DiscussionReportsUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        self.vote = {"id": 19, "case_id": 4, "kind": "vote", "target_id": 12, "revision": 2,
                     "user_id": 12, "user_name": "评审员", "text": "<b>举报时的原文</b>\n第二行",
                     "reporter_id": 9, "reason": "误导", "created_at": 1234567890, "status": "open"}
        self.comment = dict(self.vote, id=17, kind="comment", target_id=3, text="另一条", revision=1)
        self.api = Mock()
        self.api.get.return_value = {"items": [self.vote, self.comment], "next_before": 17}

    def wait(self):
        from dspm.desktop.tasks import OperationDialog

        deadline = time.monotonic() + 5
        while self.dialog.request.loading or any(d.running for d in self.dialog.findChildren(OperationDialog)):
            if time.monotonic() > deadline:
                self.fail("讨论举报加载或操作超时")
            QTest.qWait(5)
        self.app.processEvents()

    def open_dialog(self):
        from dspm.desktop.discussion_reports import DiscussionReports

        self.dialog = DiscussionReports(self.api, 23)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.show()
        self.wait()
        return self.dialog

    def test_entry_available_without_blueprint_reports_and_loads_on_demand(self):
        from dspm.desktop.app import AdminPage

        page = AdminPage(SimpleNamespace(user={"id": 23, "level": 1}, api=self.api))
        self.addCleanup(page.deleteLater)
        tab = page._reports_tab([])
        self.addCleanup(tab.deleteLater)
        self.assertIsNotNone(tab.findChild(QPushButton, "adminDiscussionReports"))
        self.api.get.assert_not_called()

    def test_snapshot_is_plain_text_and_not_left_on_failed_page(self):
        from dspm.desktop.api import ApiError

        d = self.open_dialog()
        self.api.get.assert_called_once_with("/api/admin/discussion-reports")
        self.assertEqual(d.snapshot.toPlainText(), self.vote["text"])
        self.assertTrue(d.reason.isReadOnly() and d.snapshot.isReadOnly())
        self.assertIn("版本 2", d.title.text())
        d.table.selectRow(1)
        self.assertEqual(d.snapshot.toPlainText(), self.comment["text"])
        self.api.get.side_effect = ApiError("请重新登录", 401)
        d.next.click()
        self.wait()
        self.api.get.assert_called_with("/api/admin/discussion-reports?before=17")
        self.assertIn("请重新登录", d.notice.text())
        self.assertFalse(d.snapshot.toPlainText() or d.reason.toPlainText())
        self.assertFalse(d.remove.isEnabled() or d.dismiss.isEnabled())
        self.api.get.side_effect = None
        d.prev.click()
        self.wait()
        self.assertTrue(d.remove.isEnabled())
        self.assertFalse(d.prev.isEnabled())

    def test_resolve_only_selected_snapshot_or_dismiss(self):
        d = self.open_dialog()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            d.remove.click()
        self.api.post.assert_not_called()
        for action, status, rid, message in ((d.remove, "resolved", 19, "已删除或更新"),
                                             (d.dismiss, "dismissed", 17, "已驳回")):
            with self.subTest(status=status), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                    patch.object(QMessageBox, "information") as info:
                self.api.post.return_value = {"status": status, "removed": False}
                remaining = [self.comment] if rid == 19 else []
                self.api.get.return_value = {"items": remaining, "next_before": None}
                action.click()
                self.wait()
                self.api.post.assert_called_with(f"/api/admin/discussion-reports/{rid}/resolve",
                                                 {"expected_user_id": 23, "status": status})
                self.assertIn(message, info.call_args.args[2])
                self.assertEqual(d.table.rowCount(), len(remaining))
        self.assertTrue(d.changed)
        self.assertFalse(d.remove.isEnabled() or d.dismiss.isEnabled())
