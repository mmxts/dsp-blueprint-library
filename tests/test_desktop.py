"""桌面程序的启动冒烟（离屏，不弹窗）：建主窗口、切页面、进详情。

需要 PySide6；没装就跳过（核心测试不依赖它）。
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    HAVE_QT = True
except Exception:  # noqa: BLE001
    HAVE_QT = False

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "blueprint1.txt"


@unittest.skipUnless(HAVE_QT, "没装 PySide6，跳过桌面冒烟")
class DesktopSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.config import save_local_config
        from dspm.desktop.api import ApiClient
        from dspm.desktop.app import MainWindow
        from dspm.desktop.theme import apply_theme
        from dspm.server import create_server

        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.data = base / "data"
        cls.bpdir = base / "bp"
        cls.bpdir.mkdir(parents=True)
        save_local_config(cls.data, {
            "game_dir": str(base / "没有这个目录"),
            "manual_blueprint_dir": str(cls.bpdir),
        })
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.api = ApiClient(cls.base)
        cls.api.setup_admin("窗口测试管理员", "慢慢下天山", "secret1")
        r = cls.api.post("/api/blueprints", {
            "text": FIXTURE.read_text(encoding="utf-8"),
            "category": "工厂", "kind": "factory", "title": "冒烟测试图"})
        cls.bp_id = r["blueprint"]["id"]

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)
        cls.win = MainWindow(cls.api, cls.srv.app, cls.data)
        cls.win.announcement.stop()
        cls.win.setAttribute(Qt.WA_DontShowOnScreen, True)
        cls.win.show()
        cls._wait_for(cls.win.catalog_page)

    @classmethod
    def _wait_for(cls, page):
        deadline = time.monotonic() + 10
        while page.request.loading and time.monotonic() < deadline:
            cls.app.processEvents()
            time.sleep(0.005)
        if page.request.loading:
            raise AssertionError(f"{type(page).__name__} 加载超时")
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.win.close()
            cls.app.processEvents()
        except Exception:
            pass
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def test_01_window_and_catalog(self):
        self.assertEqual(self.win.user["username"], "窗口测试管理员")
        self.win.show_page("catalog")
        self._wait_for(self.win.catalog_page)
        self.assertIn("共 1 张", self.win.catalog_page.page_lbl.text())
        self.assertEqual(self.win.current_key, "catalog")

    def test_02_detail_and_pages(self):
        from PySide6.QtWidgets import QLabel, QPushButton

        self.win.open_detail(self.bp_id)
        self._wait_for(self.win.detail_page)
        self.assertEqual(self.win.current_key, "detail")
        detail = self.win.detail_page.scroll.widget()
        self.assertIsNotNone(detail)
        self.assertTrue(self.win.detail_page.scroll.isEnabled())
        self.assertIn("冒烟测试图", [label.text() for label in detail.findChildren(QLabel)])
        self.assertIn("编辑蓝图", [button.text() for button in detail.findChildren(QPushButton)])

        for key in ("submit", "me", "arbitration", "settings"):
            self.win.show_page(key)
            self.app.processEvents()
            self.assertEqual(self.win.current_key, "profile" if key == "me" else key, key)
            if key == "me":
                self._wait_for(self.win.profile_page)
                self.assertEqual(self.win.profile_page.uid, self.win.user["id"])

    def test_03_admin_controls(self):
        self.assertFalse(hasattr(self.win, "admin_page"))
        self.win.open_admin_window()
        self.app.processEvents()
        admin = self.win._admin_window
        self.assertIsNotNone(admin)
        from PySide6.QtWidgets import QComboBox, QTabWidget
        tabs = admin.page.findChildren(QTabWidget)
        self.assertTrue(tabs)
        self.assertEqual(tabs[0].count(), 4)  # v0.12 会员订单 tab 删了
        combos = admin.page.findChildren(QComboBox)
        expiry = next(c for c in combos if c.findText("永久") >= 0)
        self.assertEqual(expiry.currentText(), "永久")
        self.assertEqual([expiry.itemText(i) for i in range(expiry.count())],
                         ["永久", "7 天", "30 天", "90 天", "自定义…"])
        admin.close()
        self.app.processEvents()

    def test_04_search_clear_and_reset(self):
        from PySide6.QtWidgets import QLineEdit, QPushButton

        self.win.show_page("catalog")
        c = self.win.catalog_page
        self._wait_for(c)
        c.search.setText("冒烟")
        c.on_search()
        self._wait_for(c)
        self.assertEqual(c.q, "冒烟")
        c.search.clear()  # 点小叉/删空：textChanged 立刻回空关键词结果
        self._wait_for(c)
        self.assertEqual(c.q, "")
        self.assertIn("共 1 张", c.page_lbl.text())

        c.set_kind("factory")
        self._wait_for(c)
        c.search.setText("冒烟")
        c.on_search()
        self._wait_for(c)
        c.reset_filters()
        self._wait_for(c)
        self.assertEqual((c.q, c.kind, c.sort), ("", "", "composite"))
        self.assertEqual(c.search.text(), "")

        self.win.show_page("me")
        p = self.win.profile_page
        self._wait_for(p)
        tabs = p.scroll.widget()
        tabs.setCurrentIndex(1)
        self._wait_for(p)
        p._uploads_set_filter(q="不存在的投稿搜索词")
        self._wait_for(p)
        tabs = p.scroll.widget()
        lines = [x for x in tabs.currentWidget().findChildren(QLineEdit)
                 if "搜我的投稿" in x.placeholderText()]
        self.assertTrue(lines)
        import shiboken6
        lines[0].clear()
        # 不能在输入框自己的 textChanged 回调里销毁它。
        self.assertTrue(shiboken6.isValid(lines[0]))
        self._wait_for(p)
        self.assertEqual(p.uploads_q, "")
        tabs = p.scroll.widget()
        p.uploads_kind = "factory"
        p.uploads_sort = "new"
        self.assertTrue(any(b.text() == "全部重置"
                            for b in tabs.currentWidget().findChildren(QPushButton)))
        p._reset_uploads_filters()
        self._wait_for(p)
        self.assertEqual((p.uploads_q, p.uploads_kind, p.uploads_sort),
                         ("", "", "composite"))

    def test_05_submit_scroll_and_multi_output(self):
        from PySide6.QtWidgets import QPushButton, QScrollArea
        from dspm.desktop.app import ProductChoiceButton

        self.win.resize(1120, 720)
        self.win.show_page("submit")
        self.app.processEvents()
        page = self.win.submit_page
        self.assertIsInstance(page._content, QScrollArea)
        scroll = page._content
        buttons = page.findChildren(QPushButton)
        add_input = next(b for b in buttons if "添加输入物料" in b.text())
        add_output = next(b for b in buttons if "添加产出物品" in b.text())
        out_choices = [b for b in page.findChildren(ProductChoiceButton)
                       if b.placeholder == "选择产出物品…"]
        self.assertEqual(len(out_choices), 1)
        add_output.click()
        self.app.processEvents()
        self.assertEqual(len([b for b in page.findChildren(ProductChoiceButton)
                              if b.placeholder == "选择产出物品…"]), 2)
        for _ in range(12):
            add_input.click()
        self.app.processEvents()
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(scroll.widget().minimumHeight(), scroll.viewport().height())


if __name__ == "__main__":
    unittest.main(verbosity=2)
