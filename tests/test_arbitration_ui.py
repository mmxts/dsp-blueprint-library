"""用合成案件验证裁决庭的选择、权限和讨论。无需网络或蓝图原件。"""

import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QDialog, QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    )
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class ArbitrationUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.qt = QApplication.instance() or QApplication([])
        apply_theme(cls.qt)

    def setUp(self):
        from dspm.desktop.app import ArbitrationPage

        self.win = QMainWindow()
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.user = {"id": 3, "level": 5}
        self.win.level_name_of = lambda user: "普通用户"
        self.win.open_login = Mock()
        self.win.open_detail = Mock()
        self.win.open_profile = Mock()
        self.win.api = Mock()
        self.case = {"id": 12, "status": "voting", "blueprint_id": 7, "new_blueprint_id": 8,
                     "blueprint_title": "抽水站", "author_id": 1, "reporter_id": 2, "report_detail": "<b>说明</b>",
                     "appeal_text": "请复核设置", "votes": [], "comment_count": 0}
        self.other = dict(self.case, id=15, blueprint_id=9, new_blueprint_id=None)
        self.cases = [self.other, self.case]
        self.win.api.get.return_value = {"cases": self.cases}
        self.page = ArbitrationPage(self.win)
        self.win.show_page = lambda key: self.page.refresh()
        self.win.setCentralWidget(self.page)
        self.win.resize(916, 680)
        self.win.show()
        self.page.open_case(12)
        self.qt.processEvents()

    def actions(self):
        return {b.text(): b for b in self.page.findChildren(QPushButton) if b.isVisible() and b.isEnabled()}

    def reason(self):
        return next(field for field in self.page.findChildren(QLineEdit)
                    if field.accessibleName() == "投票理由")

    def click(self, name):
        target = self.actions()[name]
        self.page.scroll.ensureWidgetVisible(target)
        self.qt.processEvents()
        QTest.mouseClick(target, Qt.LeftButton)
        self.qt.processEvents()

    def test_direct_link_stays_on_specified_case_and_never_falls_back_to_another(self):
        self.assertEqual(self.page.case_id, 12)
        self.assertEqual(self.page.scroll.horizontalScrollBar().maximum(), 0)
        self.click("查看被举报的蓝图")
        self.win.open_detail.assert_called_once_with(7)
        self.click("上一案")
        self.assertEqual(self.page.case_id, 15)
        self.assertNotIn("查看作者的新版本", self.actions())
        self.page.open_case(999)
        self.qt.processEvents()
        self.assertIsNone(self.page.case_id)
        self.assertNotIn("举报成立", self.actions())
        self.assertNotIn("查看被举报的蓝图", self.actions())

    def test_parties_guests_and_decided_cases_have_no_ballot(self):
        for user, can_discuss in ((None, False), ({"id": 7, "level": 6}, False),
                                  ({"id": 1, "level": 5}, True), ({"id": 2, "level": 5}, True)):
            self.win.user = user
            self.page.open_case(12)
            self.qt.processEvents()
            self.assertNotIn("举报成立", self.actions())
            self.assertEqual("发表讨论" in self.actions(), can_discuss)
            if user is None:
                self.assertIn("登录 / 注册", self.actions())
        self.case.update(status="decided", result="ok")
        self.win.user = {"id": 5, "level": 2}
        self.page.open_case(12)
        self.qt.processEvents()
        for name in ("举报成立", "发表讨论", "管理员：立即按现有票数结案"):
            self.assertNotIn(name, self.actions())
        self.win.api.post.assert_not_called()

    def test_remote_guest_sees_the_available_login_action_without_loading_cases(self):
        self.win.user = None
        self.win.api.remote = True
        self.win.api.base = "https://example.invalid"
        self.win.api.get.reset_mock()
        for allowed, label in ((False, "登录"), (True, "登录 / 注册")):
            self.win.api.allow_registration = allowed
            self.page.refresh()
            self.qt.processEvents()
            self.assertEqual({"登录", "登录 / 注册"} & self.actions().keys(), {label})
            self.assertNotIn("查看被举报的蓝图", self.actions())
        self.win.api.get.assert_not_called()
        self.win.user = {"id": 3, "level": 5}
        self.page.refresh()
        self.qt.processEvents()
        self.assertTrue(self.page.filter.isEnabled())
        self.assertTrue(self.page.selector.isEnabled())
        self.assertFalse(self.page.prev.isEnabled())
        self.assertTrue(self.page.next.isEnabled())
        self.assertIn("查看被举报的蓝图", self.actions())

    def test_related_filter_ignores_missing_voter_ids_and_null_vote_lists(self):
        self.other["votes"] = None
        self.case["votes"] = [{"vote": 1}, {"user_id": 3, "vote": -1, "comment": "我的理由"}]
        self.page.refresh()
        self.page.filter.setCurrentText("与我相关")
        self.qt.processEvents()
        self.assertEqual(self.page.selector.count(), 1)
        self.assertEqual(self.page.selector.currentData(), 12)
        self.assertEqual(self.reason().text(), "我的理由")

    def test_vote_reasons_sort_by_update_then_creation_with_undated_entries_last(self):
        self.case["votes"] = [
            {"user_id": 4, "vote": 1, "comment": "无时间", "updated_at": None, "created_at": None},
            {"user_id": 5, "vote": -1, "comment": "仅创建时间", "updated_at": None, "created_at": 1700000060},
            {"user_id": 6, "vote": 1, "comment": "最近更新", "updated_at": 1700000120, "created_at": 1700000000},
        ]
        self.page.refresh()
        self.qt.processEvents()
        self.click("投票理由")
        expected = ["最近更新", "仅创建时间", "无时间"]
        labels = [w for w in self.page.findChildren(QLabel) if w.isVisible() and w.text() in expected]
        self.assertEqual([w.text() for w in sorted(labels, key=lambda w: w.mapTo(self.page, w.rect().topLeft()).y())],
                         expected)

    def test_void_cases_check_quorum_before_comparing_weights(self):
        deadline = 1700000000
        for early, count, cause in ((False, 2, "参评人数不足"), (False, 12, "加权票数相同"),
                                    (True, 2, "加权票数相同"), (True, 0, "参评人数不足")):
            with self.subTest(early=early, count=count):
                self.case.update(status="void", result="void", deadline_at=deadline,
                                 closed_at=deadline - 1 if early else deadline, juror_count=count,
                                 problem_weight=count // 2, ok_weight=count // 2)
                self.page.refresh()
                self.qt.processEvents()
                labels = [w.text() for w in self.page.findChildren(QLabel) if w.isVisible()]
                self.assertIn("流局", labels)
                self.assertEqual(any("管理员提前结案" in s for s in labels), early)
                self.assertEqual([reason for reason in ("参评人数不足", "加权票数相同")
                                  if any(reason in s for s in labels)], [cause])

    def test_vote_and_discussion_are_separate_and_drafts_stay_with_one_case(self):
        self.page.findChild(QPlainTextEdit).setPlainText("补充复测说明")
        self.reason().setText("已核实")
        self.click("上一案")
        self.assertEqual(self.page.findChild(QPlainTextEdit).toPlainText(), "")
        self.click("下一案")
        self.case["votes"] = [{"user_id": 3, "vote": 1, "comment": "已核实", "user_name": "评审"}]
        self.win.api.post.return_value = {"case": self.case}
        self.click("举报成立")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/12/vote", {"vote": 1, "comment": "已核实", "expected_user_id": 3, "expected_revision": 0})
        self.assertEqual(self.page.findChild(QPlainTextEdit).toPlainText(), "补充复测说明")
        self.click("投票理由")
        self.assertIn("已核实", [w.text() for w in self.page.findChildren(QLabel) if w.isVisible()])
        self.assertNotIn("发表讨论", self.actions())
        self.page.reset_account()
        self.win.user = {"id": 6, "level": 5}
        self.page.open_case(12)
        self.assertEqual(self.page.findChild(QPlainTextEdit).toPlainText(), "")
        self.assertEqual(self.reason().text(), "")

    def test_retry_reuses_submission_id_and_comment_text_is_plain(self):
        from dspm.desktop.api import ApiError

        self.win.api.post.side_effect = [ApiError("临时中断"), {"created": False}]
        text = "<b>复测</b>"
        self.page.findChild(QPlainTextEdit).setPlainText(text)
        with patch.object(QMessageBox, "warning") as message:
            self.click("发表讨论")
            message.assert_called_once()
        self.assertEqual(self.page.findChild(QPlainTextEdit).toPlainText(), text)
        self.case["comment_count"] = 1
        self.win.api.get.side_effect = lambda path: ({"cases": self.cases} if path == "/api/arbitration"
                                                    else {"items": [{"user_id": 3, "text": text}]})
        self.click("发表讨论")
        first, second = self.win.api.post.call_args_list
        self.assertEqual(first, second)
        self.assertEqual(first.args[0], "/api/arbitration/12/comments")
        self.assertEqual(first.args[1]["text"], text)
        self.assertEqual(first.args[1]["expected_user_id"], 3)
        self.assertTrue(first.args[1]["request_id"])
        self.assertEqual(self.page.findChild(QPlainTextEdit).toPlainText(), "")
        displayed = next(w for w in self.page.findChildren(QLabel) if w.text() == text)
        self.assertEqual(displayed.textFormat(), Qt.PlainText)

    def discussion(self):
        self.comments = [
            {"id": 17, "user_id": 4, "user_name": "复测者", "text": "缺少增产条件", "revision": 1},
            {"id": 16, "user_id": 3, "user_name": "我", "text": "我的补充", "revision": 1},
        ]
        self.case.update(comment_count=2, juror_count=2, problem_weight=1, ok_weight=1, votes=[
            {"user_id": 3, "vote": 1, "comment": "我的投票理由", "user_name": "我", "revision": 2},
            {"user_id": 4, "vote": -1, "comment": "我的结果相反", "user_name": "复测者", "revision": 3},
        ])

        def read(path):
            if path == "/api/arbitration":
                return {"cases": self.cases}
            if path.startswith("/api/arbitration/avatars?"):
                return {"avatars": {"3": "default:1", "4": "default:2"}}
            if path == "/api/arbitration/blocks":
                return {"items": [{"user_id": 4, "user_name": "复测者"}]}
            if path == "/api/arbitration/12/comments?before=17":
                return {"items": self.comments[1:]}
            if path == "/api/arbitration/12/comments":
                return {"items": self.comments[:1], "next_before": 17 if len(self.comments) > 1 else None}
            raise AssertionError(path)

        self.win.api.get.side_effect = read
        self.page.refresh()
        self.qt.processEvents()

    def by_id(self, name):
        return self.page.findChild(QPushButton, "discussion" + name)

    def activate(self, name):
        target = self.by_id(name)
        self.assertIsNotNone(target, name)
        self.assertTrue(target.isVisible() and target.isEnabled(), name)
        if self.page.scroll.widget().isAncestorOf(target):
            self.page.scroll.ensureWidgetVisible(target)
            self.qt.processEvents()
        QTest.mouseClick(target, Qt.LeftButton)
        self.qt.processEvents()

    def test_speaker_links_permissions_and_paginated_comments(self):
        self.discussion()
        self.assertFalse(self.by_id("Avatar_comment_17").icon().isNull())
        self.assertIsNone(self.by_id("Delete_comment_17"))
        self.assertIsNone(self.by_id("Author_comment_16"))
        self.click("加载更早的讨论")
        self.assertNotIn("加载更早的讨论", self.actions())
        self.assertIsNone(self.by_id("Report_comment_16"))
        self.assertIsNone(self.by_id("Block_comment_16"))
        self.assertIsNotNone(self.by_id("Delete_comment_16"))
        for link, user in (("Avatar_comment_17", 4), ("Author_comment_16", 3)):
            self.activate(link)
            self.win.open_profile.assert_called_once_with(user)
            self.win.open_profile.reset_mock()
        self.click("投票理由")
        self.activate("Author_vote_4")
        self.win.open_profile.assert_called_once_with(4)
        self.assertIsNone(self.by_id("Delete_vote_4"))
        self.assertEqual(self.page.scroll.horizontalScrollBar().maximum(), 0)

    def test_revote_includes_the_displayed_revision(self):
        self.discussion()
        self.win.api.post.return_value = {"case": self.case}
        self.reason().setText("新的复测条件")
        self.click("举报不成立")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/12/vote", {"vote": -1, "comment": "新的复测条件",
                                        "expected_user_id": 3, "expected_revision": 2})

    def test_report_targets_specific_revision_and_can_be_cancelled(self):
        self.discussion()
        with patch.object(QInputDialog, "getMultiLineText", return_value=("", False)):
            self.activate("Report_comment_17")
        self.win.api.post.assert_not_called()
        self.win.api.post.return_value = {"created": True, "id": 7}
        for kind, target, revision in (("comment", 17, 1), ("vote", 4, 3)):
            if kind == "vote":
                self.click("投票理由")
            with patch.object(QInputDialog, "getMultiLineText", return_value=("人身攻击", True)):
                self.activate(f"Report_{kind}_{target}")
            self.win.api.post.assert_called_once_with(
                "/api/arbitration/12/report", {"kind": kind, "target_id": target, "revision": revision,
                                              "reason": "人身攻击", "expected_user_id": 3})
            self.win.api.post.reset_mock()

    def test_block_targets_speaker_and_blocklist_can_reverse_it(self):
        self.discussion()
        self.win.api.post.return_value = {"blocked": True}
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.activate("Block_comment_17")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/blocks", {"target_id": 4, "blocked": True, "expected_user_id": 3})
        self.win.api.post.reset_mock()
        self.win.api.post.return_value = {"blocked": False}

        def unblock(dialog):
            dialog.show()
            self.qt.processEvents()
            button = dialog.findChild(QPushButton, "discussionUnblock_4")
            if button and button.isVisible():
                QTest.mouseClick(button, Qt.LeftButton)
            dialog.reject()

        with patch.object(QDialog, "exec", unblock):
            self.activate("Blocklist")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/blocks", {"target_id": 4, "blocked": False, "expected_user_id": 3})

    def test_delete_only_own_text_without_submitting_new_ballot(self):
        self.discussion()
        self.click("加载更早的讨论")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.activate("Delete_comment_16")
        self.win.api.post.assert_not_called()
        self.win.api.post.return_value = {"deleted": True}
        self.comments.pop()
        self.case["comment_count"] = 1
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.activate("Delete_comment_16")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/12/delete", {"kind": "comment", "target_id": 16,
                                          "revision": 1, "expected_user_id": 3})
        self.assertIsNone(self.by_id("Delete_comment_16"))
        self.win.api.post.reset_mock()
        self.click("投票理由")
        self.case["votes"][0] = {**self.case["votes"][0], "comment": "", "revision": 3}
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.activate("Delete_vote_3")
        self.win.api.post.assert_called_once_with(
            "/api/arbitration/12/delete", {"kind": "vote", "target_id": 3,
                                          "revision": 2, "expected_user_id": 3})
        self.assertEqual(self.reason().text(), "")
        self.assertIsNone(self.by_id("Delete_vote_3"))
        labels = [x.text() for x in self.page.findChildren(QLabel) if x.isVisible()]
        self.assertIn("参评 2 人", labels)
        self.assertTrue(any("你已投「举报成立」" in x for x in labels))
