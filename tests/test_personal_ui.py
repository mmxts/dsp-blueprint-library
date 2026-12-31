"""用临时库、真实本机 HTTP 和离屏窗口验证收藏及浏览历史。"""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class PersonalUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop.api import ApiClient
        from dspm.desktop.app import MainWindow
        from dspm.server import create_server

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        srv = create_server(root, host="127.0.0.1", port=0, local_enabled=False, auto_sync=False)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, args=(0.03,), daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.db = srv.app.store
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        author = ApiClient(base)
        author.setup_admin("author", "作者", "secret1")
        fixtures = Path(__file__).parent / "fixtures"
        self.a, self.b = [author.post("/api/blueprints", {
            "text": (fixtures / f"blueprint{i}.txt").read_text(encoding="utf-8"),
            "category": "工厂", "kind": "factory", "title": f"付费蓝图 {i}", "price": 3,
        })["blueprint"]["id"] for i in (1, 2)]
        self.api = ApiClient(base)
        self.uid = self.api.register("reader", "读者", "secret2")["user"]["id"]
        self.db.add_points(self.uid, 10)
        warning = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        self.addCleanup(warning.stop)
        self.addCleanup(warning.start().assert_not_called)
        self.win = MainWindow(self.api, srv.app, root)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.win.resize(1120, 720)
        self.perform(self.win.show)
        self.page = self.win.personal_page

    def perform(self, action, *args):
        from dspm.desktop.tasks import LatestRequest, OperationDialog

        action(*args)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.app.processEvents()
            if not (any(r.loading for r in self.win.findChildren(LatestRequest))
                    or any(d.running for d in self.win.findChildren(OperationDialog))):
                self.app.processEvents()  # 布局完成后再检查返回位置
                return
            time.sleep(0.003)
        self.fail(f"{self.win.current_key} 页面加载超时")

    def buttons(self, text):
        return [b for b in self.page.scroll.widget().findChildren(QPushButton) if b.text() == text]

    def ids(self, name="history"):
        return [item["id"] for item in self.api.get(f"/api/me/{name}")["items"]]

    def test_favorite_from_paid_detail_without_subscription(self):
        self.perform(self.win.open_detail, self.a)
        self.assertEqual(self.ids(), [self.a])
        self.assertEqual(self.ids("favorites"), [])
        self.perform(self.win.detail_page.favorite_button.click)
        self.assertEqual(self.ids("favorites"), [self.a])
        self.assertEqual(self.ids(), [self.a])
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertFalse(self.db.is_subscribed(self.uid, self.a))
        self.assertEqual(self.db.get_blueprint(self.a)["use_count"], 0)
        self.perform(self.win.show_page, "personal")
        self.perform(self.buttons("取消收藏")[0].click)
        self.assertEqual(self.ids("favorites"), [])
        self.assertFalse(self.buttons("查看"))

    def test_empty_favorite_hint_fits_and_respects_pause(self):
        self.perform(self.win.show_page, "personal")
        for enabled in (True, False):
            if not enabled:
                self.perform(self.page.allow_favorites.click)
            with self.subTest(enabled=enabled):
                self.assertEqual(self.page.allow_favorites.isChecked(), enabled)
                message = self.page.scroll.widget().findChild(QLabel)
                self.assertTrue(message.isVisible())
                self.assertEqual("点「收藏」" in message.text(), enabled)
                self.assertGreaterEqual(message.contentsRect().width(),
                                        message.fontMetrics().horizontalAdvance(message.text()))
                self.assertGreaterEqual(message.contentsRect().height(), message.fontMetrics().height())
                self.assertEqual(self.page.scroll.horizontalScrollBar().maximum(), 0)

    def test_favorite_switch_pauses_additions_only(self):
        self.perform(self.win.open_detail, self.a)
        self.perform(self.win.detail_page.favorite_button.click)
        self.perform(self.win.show_page, "personal")
        self.assertTrue(self.page.allow_favorites.isChecked())
        self.perform(self.page.allow_favorites.click)
        self.assertFalse(self.page.allow_favorites.isChecked())
        self.assertEqual(self.ids("favorites"), [self.a])
        self.perform(self.win.open_detail, self.b)
        self.assertFalse(self.win.detail_page.favorite_button.isEnabled())
        self.perform(self.win.detail_page.back_button.click)
        self.perform(self.page.tabs[1].click)
        self.assertTrue(self.page.recording.isChecked())
        self.assertEqual(self.ids(), [self.b, self.a])
        self.assertFalse(self.buttons("收藏")[0].isEnabled())
        self.perform(self.buttons("取消收藏")[0].click)
        self.assertEqual(self.ids("favorites"), [])
        self.perform(self.page.tabs[0].click)
        self.perform(self.page.allow_favorites.click)
        self.perform(self.win.open_detail, self.b)
        self.assertTrue(self.win.detail_page.favorite_button.isEnabled())
        self.assertEqual(self.ids("favorites"), [])

    def test_history_records_only_explicit_opens_and_confirms_clear(self):
        page = self.page
        self.perform(self.win.show_page, "personal")
        self.perform(page.tabs[1].click)
        self.assertTrue(page.recording.isChecked())
        self.perform(self.win.open_detail, self.a)
        self.perform(self.win.open_detail, self.b)
        self.perform(self.win.detail_page.back_button.click)
        self.assertEqual(self.win.detail_page.bp_id, self.a)
        self.perform(self.win.refresh_current)
        self.perform(self.win.detail_page.back_button.click)
        self.assertTrue(page.history)
        self.assertEqual(self.ids(), [self.b, self.a])
        self.perform(self.buttons("移除")[0].click)
        self.assertEqual(self.ids(), [self.a])
        self.perform(page.recording.click)
        self.assertFalse(page.recording.isChecked())
        self.perform(self.win.open_detail, self.b)
        self.perform(self.win.detail_page.back_button.click)
        self.assertEqual(self.ids(), [self.a])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as confirm:
            self.perform(page.clear_button.click)
            confirm.assert_called_once()
            self.assertEqual(self.ids(), [self.a])
            confirm.return_value = QMessageBox.Yes
            self.perform(page.clear_button.click)
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.buttons("查看"))
        self.perform(page.recording.click)
        self.assertTrue(page.recording.isChecked())
        self.perform(self.win.open_detail, self.b)
        self.assertEqual(self.ids(), [self.b])

    def test_delayed_write_allows_navigation_and_precedes_clear(self):
        from dspm.personal import set_recording

        set_recording(self.db, self.uid, True)
        entered, resume = threading.Event(), threading.Event()
        post = self.api.post

        def delayed(path, body, **kw):
            if path == "/api/me/history":
                entered.set()
                if not resume.wait(4):
                    raise TimeoutError("主线程未能在历史写入期间响应")
            return post(path, body, **kw)

        with patch.object(self.api, "post", side_effect=delayed):
            self.win.open_detail(self.a)
            try:
                deadline = time.monotonic() + 3
                while not entered.is_set() and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.003)
                self.assertTrue(entered.is_set())
                self.win.show_page("personal")
                self.page.tabs[1].click()
                self.app.processEvents()
                self.assertTrue(self.page.visits.loading)
                self.assertFalse(self.page.clear_button.isVisible())
            finally:
                resume.set()
            self.perform(lambda: None)
        self.assertTrue(self.page.clear_button.isVisible())
        self.assertEqual(len(self.buttons("查看")), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.perform(self.page.clear_button.click)
        self.assertEqual(self.ids(), [])

    def test_access_log_does_not_copy_search_or_blueprint_id(self):
        self.api.get("/api/me/favorites?q=private-search-phrase")
        self.api.blueprint(self.a)
        log = (self.win.data_dir / "logs" / "server.log").read_text(encoding="utf-8")
        self.assertIn("GET /api/blueprints/:id", log)
        self.assertNotIn(f"GET /api/blueprints/{self.a} ", log)
        self.assertNotIn("private-search-phrase", log)

    def test_back_preserves_filtered_page_and_logout_resets_private_state(self):
        from dspm.personal import favorite

        for i in range(34):
            bid = self.db.insert_blueprint({
                "fingerprint": f"{i:032X}", "kind": "mecha" if i == 0 else "factory",
                "title": "其他" if i == 1 else f"物流产线 {i}", "author_name": "作者"})
            favorite(self.db, self.uid, bid, True)
        page = self.page
        self.perform(self.win.show_page, "personal")
        page.search.setText("物流")
        self.perform(page.search.returnPressed.emit)
        self.perform(page.kind.setCurrentIndex, page.kind.findData("factory"))
        self.perform(page.next.click)
        self.assertEqual(len(self.buttons("查看")), 12)
        bar = page.scroll.verticalScrollBar()
        bar.setValue(121)
        self.assertEqual(bar.value(), 121)
        self.perform(self.buttons("查看")[3].click)
        self.perform(self.win.detail_page.compare_button.click)
        self.assertIsNotNone(self.win.comparison.anchor)
        self.perform(self.win.detail_page.back_button.click)
        self.assertEqual(self.win.current_key, "personal")
        self.assertEqual((page.search.text(), page.kind.currentData(), page.page), ("物流", "factory", 2))
        self.assertEqual(bar.value(), 121)
        self.perform(self.win.logout)
        self.assertIsNone(self.win.comparison.anchor)
        self.assertEqual((page.search.text(), page.kind.currentData(), page.page), ("", "", 1))
        self.assertFalse(self.buttons("查看"))
