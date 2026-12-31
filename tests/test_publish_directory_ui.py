"""发布蓝图时按当前生效目录打开文件选择器。"""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dspm.config import save_local_config
from dspm.tagging import DEFAULT_TAG_VIEWS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QPushButton, QWidget
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class PublishDirectoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from dspm.desktop.app import SubmitPage

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.window.user = {"id": 1, "can_upload": True, "max_price": 10}
        self.window.data_dir = self.root / "data"
        self.window.backend = SimpleNamespace(local_enabled=True)
        self.window.api = Mock(remote=False)
        self.window.api.get.return_value = {"views": DEFAULT_TAG_VIEWS}
        self.page = SubmitPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.page.refresh()

    def open_picker(self):
        button = next(b for b in self.page.findChildren(QPushButton) if b.text() == "选择文件…")
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")) as picker:
            button.click()
        picker.assert_called_once()
        self.window.api.post.assert_not_called()
        return picker.call_args.args[2]

    def test_resolves_game_and_manual_directory_on_each_click(self):
        game = self.root / "game"
        (game / "Configs").mkdir(parents=True)
        docs = self.root / "游戏 文档"
        (game / "Configs" / "path.txt").write_text(str(docs), encoding="utf-8")
        blueprints = docs / "Dyson Sphere Program" / "Blueprint"
        blueprints.mkdir(parents=True)
        config = {"game_dir": str(game)}
        save_local_config(self.window.data_dir, config)
        self.assertEqual(self.open_picker(), str(blueprints))
        manual = self.root / "手动指定"
        manual.mkdir()
        save_local_config(self.window.data_dir, dict(config, manual_blueprint_dir=str(manual)))
        self.assertEqual(self.open_picker(), str(manual))

    def test_kind_directory_and_fallback(self):
        root = self.root / "Blueprint"
        save_local_config(self.window.data_dir, {
            "game_dir": str(self.root), "manual_blueprint_dir": str(root),
        })
        combo, = [c for c in self.page.findChildren(QComboBox) if c.accessibleName() == "蓝图类型"]
        for kind, relative in (("dyson_sphere", "DysonBluePrint"), ("mecha", "Customize/Mecha")):
            combo.setCurrentIndex(combo.findData(kind))
            folder = self.root / relative
            folder.mkdir(parents=True)
            self.assertEqual(self.open_picker(), str(folder))
        root.mkdir()
        folder.rmdir()
        self.assertEqual(self.open_picker(), str(root))

    def test_missing_directory_or_invalid_settings_keep_picker_available(self):
        missing = self.root / "尚未创建"
        save_local_config(self.window.data_dir, {
            "game_dir": str(self.root), "manual_blueprint_dir": str(missing),
        })
        self.assertEqual(self.open_picker(), "")
        self.assertFalse(missing.exists())
        (self.window.data_dir / "local.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.open_picker(), "")

    def test_remote_or_disabled_backend_skips_directory_lookup(self):
        self.window.api.get.reset_mock()
        with patch("dspm.sync.get_locations") as lookup:
            self.window.backend.local_enabled = False
            self.assertEqual(self.open_picker(), "")
            self.window.backend.local_enabled = True
            self.window.api.remote = True
            self.window.api.base = "https://library.example.org"
            self.assertEqual(self.open_picker(), "")
        lookup.assert_not_called()
        self.window.api.get.assert_not_called()
