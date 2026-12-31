"""本机同步卡片只展示订阅目标，目录设置仍可单独修改。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.test_settings_ui import SettingsApi

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class SyncDirectoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm.desktop.app import MainWindow

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.api = SettingsApi(root)
        self.local = self.api.status.return_value
        self.win = MainWindow(self.api, SimpleNamespace(local_enabled=True, stop=lambda: None), root / "库")
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1120, 720)
        self.win.show()
        self.detail = self.win.detail_page
        deadline = time.monotonic() + 5
        while self.win.catalog_page.request.loading:
            if time.monotonic() > deadline:
                self.fail("广场加载超时")
            QTest.qWait(5)

    def render(self, kind):
        self.detail._render((dict(self.api.blueprint(1), kind=kind), self.local))
        self.app.processEvents()
        return self.detail.scroll.widget()

    def test_copy_complete_kind_specific_directory_without_editing_or_sync(self):
        docs = Path(self.local["location"]["docs_root"]) / ("中文 目录" * 20)
        self.local["location"]["blueprint_dir"] = str(docs / "Blueprint")
        for kind, expected in (("factory", docs / "Blueprint" / "订阅"),
                               ("dyson_sphere", docs / "DysonBluePrint" / "订阅"),
                               ("mecha", docs / "Customize" / "Mecha")):
            with self.subTest(kind=kind):
                host = self.render(kind)
                path, = [e for e in host.findChildren(QLineEdit) if e.accessibleName() == "订阅目标目录"]
                self.assertTrue(path.isReadOnly())
                path.selectAll()
                QTest.keyClicks(path, "edit")
                self.assertEqual(path.text(), str(expected))
                path.setSelection(0, 2)
                copy = host.findChild(QPushButton, "copySyncDirectory")
                with patch.object(QApplication, "clipboard") as clipboard:
                    copy.click()
                clipboard.return_value.setText.assert_called_once_with(str(expected))
                labels = [w.text() for w in host.findChildren(QLabel)]
                self.assertIn("修改同步地址请在「设置」中进行设置。", labels)
                self.assertIn("订阅后会自动进行同步，如果自动同步失败可以尝试点击此按钮进行手动同步。", labels)
        self.api.post.assert_not_called()

    def test_settings_still_allow_explicit_changes(self):
        with patch("dspm.dysonmod.is_plugin_installed", return_value=False):
            self.win.show_page("settings")
        page = self.win.settings_page
        path, = [e for e in page.findChildren(QLineEdit) if e.accessibleName() == "手动指定蓝图目录"]
        self.assertFalse(path.isReadOnly())
        self.assertIn("订阅后会自动进行同步，如果自动同步失败可以尝试点击此按钮进行手动同步。",
                      [w.text() for w in page.findChildren(QLabel)])

    def test_unavailable_or_remote_directory_cannot_be_copied(self):
        for remote, enabled, location in ((False, False, self.local["location"]),
                                          (True, True, self.local["location"]), (False, True, {})):
            with self.subTest(remote=remote, enabled=enabled, location=location):
                self.api.remote = remote
                self.api.base = "https://library.example.org"
                self.local.update(enabled=enabled, location=location)
                host = self.render("factory")
                if enabled and not remote and not location:
                    self.assertIn("未找到蓝图目录，请在「设置」中指定。", [x.text() for x in host.findChildren(QLabel)])
                self.assertIsNone(host.findChild(QPushButton, "copySyncDirectory"))
                self.assertNotIn("立即同步订阅", [w.text() for w in host.findChildren(QPushButton)])
                self.assertFalse(any(e.accessibleName() == "订阅目标目录" for e in host.findChildren(QLineEdit)))
