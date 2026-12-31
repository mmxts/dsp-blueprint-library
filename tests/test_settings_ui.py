"""用隔离路径和模拟接口验证侧栏设置。文件对话框、游戏探测和写操作均不访问真实环境。"""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.test_navigation_ui import NavigationApi

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QFileDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QTabWidget, QToolButton,
    )
except ImportError:
    QApplication = None


class SettingsApi(NavigationApi):
    def __init__(self, root):
        game, docs = root / "临时游戏", root / "单独存档"
        blueprints = docs / "Blueprint"
        game.mkdir()
        blueprints.mkdir(parents=True)
        self.status = Mock(return_value={
            "enabled": True, "game_dir_setting": str(game), "manual_blueprint_dir": str(blueprints),
            "location": {"game_detected": str(game), "blueprint_dir": str(blueprints),
                         "source": "manual", "exists": True, "docs_root": str(docs)},
            "last_sync_at": 1700000000,
            "last_sync": {"total": 1, "installed": [], "unchanged": 1, "removed": []},
            "undo_migration": {"old_docs_root": str(root / "原存档"), "new_docs_root": str(docs)},
        })
        self.post = Mock(return_value={})

    def get(self, path, **kwargs):
        if path == "/api/local/status":
            return self.status()
        return super().get(path)


@unittest.skipUnless(QApplication, "需要 PySide6")
class SettingsUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop.theme import apply_theme

        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from dspm import dysonmod
        from dspm.desktop.app import MainWindow

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.mock(dysonmod, "is_plugin_installed", False)
        self.warning = self.mock(QMessageBox, "warning", QMessageBox.Ok)
        self.info = self.mock(QMessageBox, "information", QMessageBox.Ok)
        self.question = self.mock(QMessageBox, "question", QMessageBox.No)
        self.folder = self.mock(QFileDialog, "getExistingDirectory", "")
        self.archive = self.mock(QFileDialog, "getOpenFileName", ("", ""))
        self.destination = self.mock(QFileDialog, "getSaveFileName", ("", ""))
        self.api = SettingsApi(self.root)
        self.win = MainWindow(self.api, SimpleNamespace(local_enabled=True, stop=lambda: None), self.root / "库")
        self.addCleanup(self.win.deleteLater)
        self.addCleanup(self.win.close)
        self.win.announcement.stop()
        self.win.setAttribute(Qt.WA_DontShowOnScreen)
        self.win.resize(1120, 720)
        self.win.show()
        self.page = self.win.settings_page
        self.wait_ready()

    def mock(self, obj, name, result):
        ctx = patch.object(obj, name, return_value=result)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def wait_ready(self):
        from dspm.desktop.tasks import LatestRequest, OperationDialog

        deadline = time.monotonic() + 5
        while (any(r.loading for r in self.win.findChildren(LatestRequest))
               or any(d.running for d in self.win.findChildren(OperationDialog))):
            if time.monotonic() > deadline:
                self.fail("设置操作超时")
            QTest.qWait(5)
        self.app.processEvents()

    def actions(self):
        return [b.text() for b in self.page.findChildren(QPushButton) if b.isVisible() and b.isEnabled()]

    def field(self, name):
        return next(e for e in self.page.findChildren(QLineEdit) if e.accessibleName() == name)

    def click(self, text):
        matches = [b for b in self.page.findChildren(QPushButton) if b.isVisible() and b.text() == text]
        self.assertEqual(len(matches), 1, text)
        self.assertTrue(matches[0].isEnabled(), text)
        matches[0].click()
        self.wait_ready()

    def open_settings(self):
        self.win.sidebar.nav_buttons["settings"].click()
        self.wait_ready()
        self.assertIs(self.win.stack.currentWidget(), self.page)

    def assert_no_game_data(self):
        for name in ("保存设置", "立即同步订阅", "查看上次同步结果", "选择空文件夹并迁移…", "撤销上次迁移"):
            self.assertNotIn(name, self.actions())
        text = "\n".join(w.text() for kind in (QLineEdit, QLabel) for w in self.page.findChildren(kind))
        for secret in ("临时游戏", "单独存档", "原存档"):
            self.assertNotIn(secret, text)

    def test_one_scroll_page_and_no_local_profile_tab(self):
        self.win.show_page("me")
        self.wait_ready()
        profile = self.win.profile_page
        self.assertFalse(any("设置" in b.text() for b in profile.findChildren(QPushButton)
                             if b is not profile.back_button))
        self.assertEqual([b.text() for b in self.win.sidebar.findChildren(QPushButton)].count("设置"), 1)
        for tabs in self.win.profile_page.findChildren(QTabWidget):
            for i in range(tabs.count()):
                self.assertNotRegex(tabs.tabText(i), "本机|设置")
        self.api.status.assert_not_called()
        self.open_settings()
        self.assertEqual(len(self.page.findChildren(QScrollArea)), 1)
        self.assertFalse(self.page.findChildren(QTabWidget))
        for name in ("修改密码", "打开数据目录", "保存设置", "立即同步订阅", "完整备份…",
                     "从备份恢复…", "选择空文件夹并迁移…", "撤销上次迁移"):
            self.assertEqual(self.actions().count(name), 1, name)
        self.api.post.assert_not_called()
        self.folder.assert_not_called()
        self.archive.assert_not_called()
        self.destination.assert_not_called()
        self.question.assert_not_called()

    def test_guest_and_remote_cannot_see_previous_local_status(self):
        self.open_settings()
        self.assertIn("立即同步订阅", self.actions())
        self.api.status.reset_mock()
        for guest in (None, {"id": 2, "username": "readonly", "level": 6}):
            self.win.set_user(guest)
            self.open_settings()
            self.assert_no_game_data()
            self.assertNotIn("修改密码", self.actions())
            self.assertIn("从备份恢复…", self.actions())
            if guest is None:
                self.assertIn("登录 / 注册", self.actions())
        self.win.set_user(self.api.me()["user"])
        self.win.backend.local_enabled = False
        self.open_settings()
        self.assert_no_game_data()
        self.assertIn("修改密码", self.actions())
        self.assertNotIn(str(self.win.data_dir), [label.text() for label in self.page.findChildren(QLabel)])
        for name in ("打开数据目录", "完整备份…", "从备份恢复…"):
            self.assertNotIn(name, self.actions())
        self.api.status.assert_not_called()
        self.api.post.assert_not_called()

    def test_status_failure_retries_without_writing_or_removing_backup(self):
        from dspm.desktop.api import ApiError

        self.open_settings()
        self.api.status.side_effect = ApiError("状态暂不可用", 500)
        self.open_settings()
        self.assert_no_game_data()
        self.assertIn("完整备份…", self.actions())
        self.api.status.side_effect = None
        self.click("重试")
        self.assertIn("保存设置", self.actions())
        self.api.status.side_effect = ApiError("本机功能未开启", 404)
        self.open_settings()
        self.assert_no_game_data()
        self.api.status.side_effect = None
        self.api.status.return_value["enabled"] = False
        self.open_settings()
        self.assert_no_game_data()
        self.api.post.assert_not_called()

    def test_unsaved_directory_edits_block_file_changes_but_not_read_only_report(self):
        self.open_settings()
        writes = {"立即同步订阅", "选择空文件夹并迁移…", "撤销上次迁移"}
        for name in ("游戏目录", "手动指定蓝图目录"):
            field = self.field(name)
            saved = field.text()
            field.end(False)
            QTest.keyClicks(field, "x")
            self.assertFalse(writes.intersection(self.actions()))
            self.click("查看上次同步结果")
            self.assertEqual(field.text(), saved + "x")
            QTest.keyClick(field, Qt.Key_Backspace)
            self.assertEqual(field.text(), saved)
            self.assertTrue(writes.issubset(self.actions()))
        self.api.post.assert_not_called()

    def test_failed_save_keeps_inputs_and_success_only_sends_directories(self):
        from dspm.desktop.api import ApiError

        self.open_settings()
        game, blueprints = self.field("游戏目录"), self.field("手动指定蓝图目录")
        self.field("昵称").setText("昵称草稿")
        self.assertEqual(game.text(), self.api.status.return_value["game_dir_setting"])
        self.assertEqual(blueprints.text(), self.api.status.return_value["manual_blueprint_dir"])
        new = self.root / "自定义目录"
        new.mkdir()
        blueprints.setText(str(new))
        self.api.post.side_effect = ApiError("设置暂时无法写入", 400)
        self.click("保存设置")
        self.warning.assert_called_once()
        self.assertEqual(blueprints.text(), str(new))
        self.api.post.side_effect = None
        self.api.status.return_value["manual_blueprint_dir"] = str(new)
        self.api.status.return_value["location"]["blueprint_dir"] = str(new)
        self.api.post.return_value = {"location": self.api.status.return_value["location"]}
        expected = ("/api/local/settings", {"game_dir": game.text(), "manual_blueprint_dir": str(new)})
        self.click("保存设置")
        self.assertEqual([c.args for c in self.api.post.call_args_list], [expected, expected])
        self.assertEqual(self.field("手动指定蓝图目录").text(), str(new))
        self.assertEqual(self.field("昵称").text(), "昵称草稿")
        self.assertIn("立即同步订阅", self.actions())

    def test_saving_profile_does_not_save_or_discard_path_edits(self):
        self.open_settings()
        edited = str(self.root / "尚未保存的目录")
        self.field("手动指定蓝图目录").setText(edited)
        self.field("昵称").setText("新昵称")
        self.api.post.return_value = {"user": dict(self.win.user, display_name="新昵称")}
        self.click("保存资料")
        self.api.post.assert_called_once()
        self.assertEqual(self.api.post.call_args.args[0], "/api/account/profile")
        self.assertEqual(self.field("手动指定蓝图目录").text(), edited)
        self.assertNotIn("立即同步订阅", self.actions())

    def test_profile_back_keeps_unsaved_fields_but_never_passwords(self):
        self.open_settings()
        drafts = {"昵称": "草稿昵称", "B站 UID": "123456", "签名": "签名草稿",
                  "游戏目录": str(self.root / "新游戏"), "手动指定蓝图目录": str(self.root / "新蓝图")}
        for name, value in drafts.items():
            self.field(name).setText(value)
        passwords = ("原密码", "新密码", "确认新密码")
        for name in passwords:
            self.field(name).setText("temporary")
        self.click("我的个人主页 →")
        self.assertFalse(any(e.text() for e in self.page.findChildren(QLineEdit)
                             if e.echoMode() == QLineEdit.Password))
        back = self.win.profile_page.back_button
        self.assertEqual(back.text(), "← 返回设置")
        back.click()
        self.wait_ready()
        self.assertIs(self.win.stack.currentWidget(), self.page)
        self.assertEqual({name: self.field(name).text() for name in drafts}, drafts)
        self.assertFalse(any(self.field(name).text() for name in passwords))
        self.assertNotIn("立即同步订阅", self.actions())
        self.api.post.assert_not_called()

    def test_avatar_refresh_keeps_only_local_edits_for_next_profile_save(self):
        self.win.set_user(dict(self.win.user, display_name="原昵称", bilibili_uid="1001"))
        self.open_settings()
        self.field("签名").insert("签名草稿")
        updated = dict(self.win.user, avatar="default:2", display_name="远端昵称", bilibili_uid="2002")
        self.api.post.side_effect = [{"user": updated}, {"user": dict(updated, bio="签名草稿")}]
        self.click("默认头像 2")
        self.assertEqual(self.field("昵称").text(), "远端昵称")
        self.assertEqual(self.field("B站 UID").text(), "2002")
        self.assertEqual(self.field("签名").text(), "签名草稿")
        self.click("保存资料")
        if "保存资料" in self.actions():
            self.click("保存资料")  # 已无改动，不能重复提交。
        self.assertEqual([c.args for c in self.api.post.call_args_list], [
            ("/api/account/avatar", {"avatar": "default:2"}), ("/api/account/profile", {"bio": "签名草稿"})])

    def test_avatar_presets_show_current_choice_and_preserve_drafts(self):
        from dspm.avatars import PRESETS

        self.win.set_user(dict(self.win.user, avatar="default:5"))
        self.open_settings()
        self.assertEqual(self.page.findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
        choices = [self.page.findChild(QToolButton, f"avatarPreset{i}") for i in range(4, 9)]
        self.assertEqual([tile.text() for tile in choices], list(PRESETS.values()))
        for tile in choices:
            self.assertTrue(tile.isVisible() and not tile.icon().isNull())
            self.assertIn(tile.text(), tile.accessibleName())
        self.assertEqual([tile.text() for tile in choices if tile.isChecked()], ["史蒂夫机甲"])
        choices[1].click()
        self.api.post.assert_not_called()
        self.field("昵称").setText("新昵称")
        self.field("签名").setText("尚未提交")
        self.field("手动指定蓝图目录").setText("路径草稿")
        self.api.post.return_value = {"user": dict(self.win.user, avatar="default:8")}
        QTest.keyClick(choices[4], Qt.Key_Space)
        self.wait_ready()
        self.api.post.assert_called_once_with("/api/account/avatar", {"avatar": "default:8"})
        self.assertEqual([tile.text() for tile in choices if tile.isChecked()], ["龙娘机甲"])
        self.assertIn("已选 · 龙娘机甲", [w.text() for w in self.page.findChildren(QLabel)])
        self.assertEqual(self.field("昵称").text(), "新昵称")
        self.assertEqual(self.field("签名").text(), "尚未提交")
        self.assertEqual(self.field("手动指定蓝图目录").text(), "路径草稿")
        self.api.post.return_value = {"user": dict(self.win.user, avatar="default:3")}
        self.click("默认头像 3")
        self.assertFalse(any(tile.isChecked() for tile in choices))
        self.assertIn("上传头像…", self.actions())

    def test_avatar_response_after_logout_is_ignored(self):
        self.open_settings()
        original = self.win.user

        def expired(*_):
            self.win.user = None
            return {"user": dict(original, avatar="default:8")}

        self.api.post.side_effect = expired
        self.page.findChild(QToolButton, "avatarPreset8").click()
        self.assertIsNone(self.win.user)
        self.win.user = original

    def test_avatar_rejection_and_unconfirmed_response_keep_original_selection(self):
        from dspm.desktop.api import ApiError

        self.win.set_user(dict(self.win.user, avatar="default:4"))
        self.open_settings()
        self.api.post.side_effect = [ApiError("服务器不支持该头像", 400),
                                     {"user": dict(self.win.user, id=9, avatar="default:6")}]
        original = self.page.findChild(QToolButton, "avatarPreset4")
        other = self.page.findChild(QToolButton, "avatarPreset6")
        for _ in range(2):
            QTest.mouseClick(other, Qt.LeftButton)
            self.wait_ready()
            self.assertTrue(original.isChecked())
            self.assertFalse(other.isChecked())
            self.assertEqual(self.win.user["avatar"], "default:4")
        self.assertEqual(self.warning.call_count, 2)
        self.win.set_user({"id": 9, "level": 6})
        self.open_settings()
        self.assertIsNone(self.page.findChild(QToolButton, "avatarPreset4"))

    def test_reading_sync_report_does_not_repeat_sync(self):
        self.open_settings()
        self.click("查看上次同步结果")
        self.info.assert_called_once()
        self.api.post.assert_not_called()
        self.api.post.return_value = self.api.status.return_value["last_sync"]
        self.click("立即同步订阅")
        self.api.post.assert_called_once()
        self.assertEqual(self.api.post.call_args.args, ("/api/local/sync", {}))

    def test_migration_and_undo_need_separate_confirmations(self):
        self.open_settings()
        self.folder.return_value = str(self.root)  # 已有文件的目录不应进入迁移确认。
        self.click("选择空文件夹并迁移…")
        self.question.assert_not_called()
        new = self.root / "空目录"
        new.mkdir()
        self.folder.return_value = str(new)
        self.click("选择空文件夹并迁移…")
        self.click("撤销上次迁移")
        self.assertEqual(self.question.call_count, 2)
        self.api.post.assert_not_called()
        self.question.return_value = QMessageBox.Yes
        self.api.post.return_value = {"files": 1, "bytes": 10}
        self.click("选择空文件夹并迁移…")
        self.click("撤销上次迁移")
        self.assertEqual([c.args for c in self.api.post.call_args_list], [
            ("/api/local/migrate", {"new_docs_root": str(new)}), ("/api/local/migrate/undo", {})])
