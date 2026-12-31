"""Windows 离屏检查广场、详情、投稿草稿和编辑框的当量联动。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class DysonEquivalentUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import app

        cls.ui = app
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api = Mock(remote=False)
        self.api.me.return_value = {"user": {"id": 1, "username": "author", "level": 5, "can_upload": True}}
        self.api.get.return_value = {"views": [], "dyson_equivalents": [
            {"name": "unknown", "count": 1}, {"name": "0", "count": 1}]}
        self.bp = {"id": 7, "title": "单层--12", "kind": "dyson_sphere", "category": "单层", "author_id": 1,
                   "dyson_equivalent": 0, "dyson_equivalent_source": "manual"}
        self.api.blueprint.return_value = self.bp
        self.api.list_blueprints.return_value = {"total": 1, "items": [self.bp], "page_size": 15}
        self.win = self.ui.MainWindow(self.api, Mock(), tmp.name)
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.show()
        self.wait()

    def wait(self):
        end = time.monotonic() + 5
        while self.win.catalog_page.request.loading or self.win.detail_page.request.loading:
            if time.monotonic() > end:
                self.fail("加载当量页面超时")
            QTest.qWait(5)
        self.app.processEvents()

    def test_filter_then_detail_then_other_kind(self):
        catalog = self.win.catalog_page
        combo = catalog.equivalent_combo
        self.assertFalse(combo.isVisible())
        catalog.kind_buttons["dyson_sphere"].click()
        self.wait()
        self.assertTrue(combo.isVisible())
        self.assertFalse(catalog.product_combo.isVisible())
        for key in ("unknown", "0"):
            combo.setCurrentIndex(combo.findData(key))
            self.wait()
            self.assertEqual(self.api.list_blueprints.call_args.kwargs["dyson_equivalent"], key)
        self.win.open_detail(7)
        self.wait()
        labels = [w.text() for w in self.win.detail_page.scroll.widget().findChildren(QLabel)]
        self.assertIn("戴森球当量", labels)
        self.assertIn("0（手填）", labels)
        self.assertIn("单层", labels)
        self.win.go_back()
        self.wait()
        self.assertEqual(combo.currentData(), "0")
        catalog.kind_buttons["factory"].click()
        self.wait()
        self.assertFalse(combo.isVisible())
        self.assertTrue(catalog.product_combo.isVisible())
        self.assertNotIn("dyson_equivalent", self.api.list_blueprints.call_args.kwargs)

    def test_draft_restores_manual_input_and_publishes_valid_value(self):
        self.win.show_page("submit")
        page = self.win.submit_page
        path = Path(__file__).parent / "fixtures" / "blueprint_dyson.txt"
        page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.app.processEvents()
        title = next(w for w in page.findChildren(QLineEdit) if w.accessibleName() == "标题")
        title.setText("A" * 96 + "--12345")
        edit = page.findChild(self.ui.EquivalentEdit)
        self.assertTrue(edit.isVisible())
        self.assertIn("12345", edit.placeholderText())
        edit.setText("7.5")
        category = page.findChild(QComboBox, "submitCategory")
        category.setCurrentIndex(category.findData("戴森球"))
        page.refresh()
        edit = page.findChild(self.ui.EquivalentEdit)
        self.assertEqual(edit.text(), "7.5")
        publish = next(b for b in page.findChildren(QPushButton) if b.text() == "发布蓝图")
        self.api.post.return_value = {"blueprint": self.bp}
        with patch.object(self.ui.QMessageBox, "information"):
            publish.click()
            self.api.post.assert_not_called()
            edit.setText("0")
            publish.click()
        self.wait()
        self.assertEqual(self.api.post.call_args.args[1]["dyson_equivalent"], 0)
        self.assertIs(self.win.stack.currentWidget(), self.win.detail_page)

    def test_admin_edit_only_sends_a_changed_manual_value(self):
        dialog = self.ui.BlueprintEditDialog(self.win, self.bp)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.equivalent.text(), "0")
        dialog.title.setText("改名--17")
        self.assertNotIn("dyson_equivalent", dialog.values())
        dialog.equivalent.clear()
        self.assertIn("17", dialog.equivalent.placeholderText())
        self.assertIsNone(dialog.values()["dyson_equivalent"])
        dialog.equivalent.setText("25")
        self.assertEqual(dialog.values()["dyson_equivalent"], 25)
