"""离屏验证广场、详情与个人主页的逐级返回。"""

import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPushButton
except ImportError:
    QApplication = None


class NavigationApi:
    def me(self):
        return {"user": {"id": 1, "username": "reader", "level": 5}}

    def blueprint(self, bid):
        return {"id": bid, "title": f"物流枢纽 {bid}", "kind": "factory",
                "author_id": 2, "author_name": "作者", "description": "设计说明\n" * 18}

    def list_blueprints(self, **params):
        return {"items": [self.blueprint(i) for i in range(1, 13)],
                "total": 12, "page_size": params["page_size"]}

    def get(self, path):
        if path == "/api/tag-views":
            return {"views": []}
        if path.startswith("/api/me/uploads?"):
            return self.list_blueprints(page_size=30)
        if path.startswith("/api/users/") and path.split("/")[-1].isdigit():
            return {"user": {"id": int(path.split("/")[-1]), "display_name": "测试用户"}}
        return {}


@unittest.skipUnless(QApplication, "需要 PySide6")
class NavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop.app import MainWindow

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.win = MainWindow(NavigationApi(), SimpleNamespace(stop=lambda: None), tmp.name)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.win.resize(1120, 720)
        self.win.show()
        self.wait_ready()

    def wait_ready(self):
        deadline = time.monotonic() + 5
        pages = (self.win.catalog_page, self.win.detail_page, self.win.profile_page)
        while any(page.request.loading for page in pages):
            if time.monotonic() > deadline:
                self.fail(f"{self.win.current_key} 页面加载超时")
            QTest.qWait(5)
        self.app.processEvents()  # 执行返回时排队的滚动位置恢复

    def open_scrolled_card(self, scroll):
        from dspm.desktop.widgets import BlueprintCard

        bar = scroll.verticalScrollBar()
        bar.setValue(171)
        self.assertEqual(bar.value(), 171)
        card = scroll.widget().findChildren(BlueprintCard)[3]
        QTest.mouseClick(card, Qt.LeftButton)
        self.wait_ready()
        self.assertEqual(self.win.current_key, "detail")

    def test_back_from_profile_finds_same_case_after_settlement(self):
        page = self.win.arbitration_page
        case = {"id": 44, "status": "voting", "blueprint_id": 1, "blueprint_title": "测试",
                "author_id": 2, "reporter_id": 3, "votes": [], "comment_count": 0}
        other = dict(case, id=45)
        get = self.win.api.get
        self.win.api.get = lambda path: {"cases": [other, case]} if path == "/api/arbitration" else get(path)
        page.open_case(44)
        page.filter.setCurrentIndex(1)
        page._drafts[44].update(text="未发出", reason="草稿", tab=1)
        self.win.open_profile(2)
        self.wait_ready()
        case["status"] = "void"
        self.win.go_back()
        self.wait_ready()
        self.assertEqual(self.win.current_key, "arbitration")
        self.assertEqual(page.case_id, 44)
        self.assertEqual(page.filter.currentIndex(), 0)
        self.assertEqual(page._drafts[44]["tab"], 1)
        self.assertNotIn("text", page._drafts[44])
        self.assertNotIn("reason", page._drafts[44])

    def test_back_to_catalog_preserves_search_and_scroll(self):
        catalog = self.win.catalog_page
        catalog.search.setText("物流")
        catalog.search.returnPressed.emit()
        self.wait_ready()
        self.open_scrolled_card(catalog.scroll)
        self.win.detail_page.back_button.click()
        self.wait_ready()
        self.assertEqual(self.win.current_key, "catalog")
        self.assertEqual(catalog.search.text(), "物流")
        self.assertEqual(catalog.scroll.verticalScrollBar().value(), 171)

    def test_profile_loads_only_selected_tab(self):
        with patch.object(self.win.api, "get", wraps=self.win.api.get) as get:
            self.win.show_page("me")
            self.wait_ready()
            get.assert_called_once_with("/api/users/1")
            tabs = self.win.profile_page.scroll.widget()
            self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                             ["我的主页", "投稿管理", "举报与反馈", "我的订阅"])
            get.reset_mock()
            tabs.setCurrentIndex(1)
            self.wait_ready()
            self.assertCountEqual([call.args[0].split("?")[0] for call in get.call_args_list],
                                  ["/api/tag-views", "/api/facets", "/api/me/uploads"])
            for tab, path in ((2, "/api/my/feedback"), (3, "/api/me/subscriptions")):
                get.reset_mock()
                tabs.setCurrentIndex(tab)
                self.wait_ready()
                get.assert_called_once_with(path)

    def test_switch_account_clears_cached_forms_and_search_undo(self):
        from dspm.desktop.api import ApiError

        win = self.win
        for search in (win.catalog_page.search, win.personal_page.search):
            search.setText("上个账号搜索")
        win.show_page("settings")
        password = next(edit for edit in win.settings_page.findChildren(QLineEdit)
                        if edit.echoMode() == QLineEdit.Password)
        password.setText("未提交内容")
        win.show_page("wallet")
        self.assertTrue(win.wallet_page.findChildren(QPushButton))
        win.set_user({"id": 2, "username": "other", "level": 5})
        with patch.object(win.api, "get", side_effect=ApiError("暂时无法读取")), \
                patch.object(QMessageBox, "warning"):
            win.show_page("wallet")
        self.assertFalse(win.wallet_page.findChildren(QPushButton))
        self.assertFalse(win.settings_page.findChildren(QLineEdit))
        for search in (win.catalog_page.search, win.personal_page.search):
            search.undo()
            self.assertEqual(search.text(), "")

    def test_unsaved_draft_stays_with_original_account(self):
        win = self.win
        first = dict(win.user, can_upload=True)
        win.set_user(first)
        win.show_page("submit")
        page = win.submit_page

        def title():
            return next(e for e in page.findChildren(QLineEdit) if e.accessibleName() == "标题")

        title().setText("第一人的草稿")
        with patch("dspm.desktop.drafts.replace_file", side_effect=OSError("空间不足")):
            win.set_user(dict(first, id=2))
            self.assertFalse(page.findChildren(QLineEdit))
            win.show_page("submit")
            self.assertEqual(title().text(), "")
            title().setText("第二人的草稿")
            win.set_user(first)
        win.show_page("submit")
        self.assertEqual(title().text(), "第一人的草稿")
        self.assertTrue(page.flush_pending())
        win.set_user(dict(first, id=2))
        win.show_page("submit")
        self.assertEqual(title().text(), "第二人的草稿")

    def test_switch_account_starts_on_clean_profile(self):
        self.win.show_page("me")
        self.wait_ready()
        profile = self.win.profile_page
        profile._uploads_set_filter(q="私人投稿", kind="factory")
        self.assertEqual(profile.active_tab, 1)
        self.win.set_user({"id": 2, "username": "other", "level": 5})
        self.win.show_page("me")
        self.wait_ready()
        self.assertEqual(profile.scroll.widget().currentIndex(), 0)
        self.assertEqual((profile.uploads_q, profile.uploads_kind, profile.uploads_page), ("", "", 1))

    def test_profile_hides_missing_balance_and_shows_bio_as_text(self):
        profile = self.win.profile_page
        profile.uid = 2
        bio = "喜欢 <b>工厂</b> & 物流"
        public = profile._overview({"user": {
            "id": 2, "display_name": "甲 & 乙", "bio": bio, "bilibili_uid": "旧的主页地址"}})
        self.addCleanup(public.deleteLater)
        labels = {w.text(): w for w in public.findChildren(QLabel)}
        self.assertNotIn("积分", labels)
        self.assertEqual(labels[bio].textFormat(), Qt.PlainText)
        self.assertEqual(labels["甲 &amp; 乙"].textFormat(), Qt.RichText)
        self.assertNotIn("复制链接", [b.text() for b in public.findChildren(QPushButton)])
        profile.uid = 1
        own = profile._overview({"user": {"id": 1, "points": 0, "bilibili_uid": "12345"}})
        self.addCleanup(own.deleteLater)
        self.assertIn("积分", [w.text() for w in own.findChildren(QLabel)])
        self.assertIn("复制链接", [b.text() for b in own.findChildren(QPushButton)])

    def test_back_to_filtered_uploads_tab_and_inner_scroll(self):
        self.win.show_page("me")
        self.wait_ready()
        profile = self.win.profile_page
        profile.scroll.widget().setCurrentIndex(1)
        profile._uploads_set_filter(q="物流", kind="factory", sort="new")
        self.wait_ready()
        self.open_scrolled_card(profile.scroll.widget().currentWidget())
        self.assertIn("投稿管理", self.win.detail_page.back_button.text())
        self.win.go_back()
        self.wait_ready()
        self.assertEqual(self.win.current_key, "profile")
        tabs = profile.scroll.widget()
        self.assertEqual(tabs.tabText(tabs.currentIndex()), "投稿管理")
        inner = tabs.currentWidget()
        self.assertEqual(inner.findChild(QLineEdit).text(), "物流")
        self.assertEqual((profile.uploads_kind, profile.uploads_sort), ("factory", "new"))
        self.assertEqual(inner.verticalScrollBar().value(), 171)

    def test_back_from_author_visits_detail_then_catalog(self):
        self.win.open_detail(7)
        self.wait_ready()
        detail = self.win.detail_page
        detail.scroll.verticalScrollBar().setValue(97)
        self.assertEqual(detail.scroll.verticalScrollBar().value(), 97)
        next(b for b in detail.scroll.widget().findChildren(QPushButton) if b.text() == "查看作者主页").click()
        self.assertEqual(self.win.profile_page.uid, 2)
        self.win.profile_page.back_button.click()
        self.wait_ready()
        self.assertEqual((self.win.current_key, detail.bp_id), ("detail", 7))
        self.assertEqual(detail.scroll.verticalScrollBar().value(), 97)
        self.win.go_back()
        self.wait_ready()
        self.assertEqual(self.win.current_key, "catalog")
