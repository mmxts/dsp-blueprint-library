"""离屏验证投稿表单的回填、文件识别和新版关联。"""

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from dspm.tagging import DEFAULT_TAG_VIEWS

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QWidget,
    )
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication, "需要 PySide6")
class SubmitPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from dspm.desktop import app

        cls.ui = app
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.window = QWidget()
        self.window.data_dir = Path(tmp.name)
        self.window.user = {"id": 1, "can_upload": True, "max_price": 10}
        self.window.api = Mock()
        self.window.api.get.return_value = {"views": DEFAULT_TAG_VIEWS}
        self.window.api.post.return_value = {"blueprint": {
            "id": 9, "uploader_id": 1, "kind": "factory", "fingerprint": "NEW-FACTORY",
        }}
        self.window.open_detail = Mock()
        self.page = self.ui.SubmitPage(self.window)
        self.window.show_page = lambda key: self.page.refresh()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.page.deleteLater)
        messages = patch.object(self.ui, "QMessageBox")
        self.messages = messages.start()
        self.addCleanup(messages.stop)

    def field(self, cls, name):
        return next(w for w in self.page.findChildren(cls) if w.accessibleName() == name)

    def kind(self):
        return self.field(QComboBox, "蓝图类型")

    def choose_category(self, name):
        combo = self.field(QComboBox, "蓝图分类")
        combo.setCurrentIndex(combo.findData(name))
        self.assertEqual(combo.currentData(), name)

    def publish(self, text):
        next(b for b in self.page.findChildren(QPushButton) if b.text() == text).click()
        self.window.open_detail.assert_called_once_with(9)
        return self.window.api.post.call_args_list

    def test_category_required_restored_and_sent_as_full_path(self):
        self.window.api.get.return_value["categories"] = ["工厂", "戴森球", "星环/多层", "未分类", "仙术"]
        self.page.refresh()
        category = self.field(QComboBox, "蓝图分类")
        self.assertFalse(category.isEditable())
        self.assertFalse(category.currentData())
        self.assertEqual(category.findData("仙术"), -1)
        self.assertEqual(category.findData("未分类"), -1)
        self.assertTrue(any("分类错误可能导致蓝图进入裁决庭" in label.text()
                            for label in self.page.findChildren(QLabel)))
        self.choose_category("工厂")
        path = Path(__file__).parent / "fixtures" / "blueprint_dyson.txt"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.assertFalse(category.currentData())
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "发布蓝图").click()
        self.window.api.post.assert_not_called()
        self.assertIn("分类", self.messages.information.call_args.args[2])
        self.choose_category("星环/多层")
        self.page.refresh()
        self.assertEqual(self.field(QComboBox, "蓝图分类").currentData(), "星环/多层")
        upload, = self.publish("发布蓝图")
        self.assertEqual(upload.args[1]["category"], "星环")
        self.assertEqual(upload.args[1]["category_path"], "星环/多层")

    def test_legacy_or_retired_draft_category_requires_explicit_reselection(self):
        # 服务端成功返回当前目录，才能判断某个自定义分类已经下架。
        self.window.api.get.return_value["categories"] = ["工厂", "机甲"]
        self.page.refresh()
        self.field(QLineEdit, "标题").setText("仍在编辑")
        self.assertTrue(self.page.flush_draft())
        path = self.page._draft.path
        draft = json.loads(path.read_text(encoding="utf-8"))
        del draft["category_path"]
        for fields in ({}, {"category_path": "仙术"}, {"category_path": "下架的分类"}):
            path.write_text(json.dumps({**draft, **fields}), encoding="utf-8")
            self.page.refresh()
            self.assertFalse(self.field(QComboBox, "蓝图分类").currentData())
            self.assertEqual(self.field(QLineEdit, "标题").text(), "仍在编辑")

    def test_temporary_directory_failure_preserves_custom_category_for_editing(self):
        self.window.api.get.return_value["categories"] = ["物流/星际"]
        self.page.refresh()
        self.choose_category("物流/星际")
        self.window.api.get.side_effect = self.ui.ApiError("服务暂不可用")
        self.page.refresh()
        self.assertEqual(self.field(QComboBox, "蓝图分类").currentData(), "物流/星际")
        self.field(QLineEdit, "标题").setText("离线改名")
        self.assertTrue(self.page.flush_draft())
        saved = json.loads(self.page._draft.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["category_path"], "物流/星际")

    def test_free_version_keeps_tags_price_and_link(self):
        self.page.start_blueprint_version({
            "id": 7, "kind": "factory", "price": 0, "tags_list": ["新手", "导入标签"],
            "final_product": "铁块", "per_minute": 120,
        })
        self.assertEqual(self.page.findChild(QSpinBox).value(), 0)
        self.assertFalse(self.kind().isEnabled())
        path = Path(__file__).parent / "fixtures" / "blueprint1.txt"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.choose_category("工厂")
        upload, link = self.publish("发布新版本")
        body = upload.args[1]
        self.assertEqual(body["price"], 0)
        self.assertEqual(body["tags"], "新手, 导入标签")
        self.assertEqual(body["outputs"], [{"product": "铁块", "per_minute": 120}])
        self.assertEqual(link, call("/api/blueprints/7/new-version", {"new_blueprint_id": 9}))

    def test_returning_to_submit_clears_feedback_link(self):
        self.page.start_new_version({"id": 5, "blueprint_kind": "mecha", "blueprint_title": "旧稿"})
        self.assertFalse(self.kind().isEnabled())
        self.window.show_page("submit")
        self.assertTrue(self.kind().isEnabled())
        path = Path(__file__).parent / "fixtures" / "blueprint_mecha.mecha"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.choose_category("机甲")
        upload, = self.publish("发布蓝图")
        self.assertEqual(upload.args[0], "/api/blueprints")
        self.assertEqual(upload.args[1]["title"], "")
        self.assertIn("content_base64", upload.args[1])

    def test_dropped_files_switch_kind_and_factory_fields(self):
        self.page.refresh()
        drop = self.page.findChild(self.ui.FileDropLabel)
        tags = self.page.findChild(self.ui.TagPicker)
        code = next(w for w in self.page.findChildren(QPlainTextEdit) if w.accessibleName() == "蓝图码")
        with tempfile.TemporaryDirectory() as tmp:
            for name, raw, kind in (("球.txt", b"\xef\xbb\xbfDYBP:1", "dyson_sphere"),
                                    ("甲.MECHA", b"\xff\x00", "mecha"),
                                    ("厂.txt", b"BLUEPRINT:2", "factory")):
                path = Path(tmp) / name
                path.write_bytes(raw)
                drop.fileDropped.emit(str(path))
                self.assertEqual(self.kind().currentData(), kind)
                self.assertEqual(tags.isVisibleTo(self.page), kind == "factory")
                self.assertEqual(code.isVisibleTo(self.page), kind != "mecha")
                self.assertEqual(code.toPlainText(), "" if kind == "mecha" else raw.decode("utf-8-sig"))

    def test_admin_kind_has_readable_label_and_stable_value(self):
        for kind, label in (("factory", "工厂"), ("dyson_sphere", "戴森球"), ("mecha", "机甲")):
            dialog = self.ui.BlueprintEditDialog(self.window, {"kind": kind})
            self.assertEqual(dialog.kind.currentText(), label)
            self.assertFalse(dialog.kind.isEnabled())
            self.assertEqual(dialog.values()["kind"], kind)

    def test_autosave_recovers_partial_recipe_and_form_after_restart(self):
        from PySide6.QtTest import QSignalSpy

        self.page.refresh()
        saved = QSignalSpy(self.page._draft.timer.timeout)
        title = self.field(QLineEdit, "标题")
        for char in "生产线":
            title.insert(char)
        self.field(QPlainTextEdit, "说明").setPlainText("未完成\n第二行")
        self.field(QPlainTextEdit, "蓝图码").setPlainText("BLUEPRINT:待补充")
        self.page.findChild(QSpinBox).setValue(0)
        self.page.findChild(self.ui.TagPicker).buttons["新手"].click()
        editor = self.page.findChild(self.ui.ProductionEditor)
        editor.inputs.add.click()
        editor.inputs.rows[0].spin.setValue(1)
        editor.outputs.rows[0].choice.set_value("铁块")
        editor.unit.setCurrentIndex(1)
        self.assertFalse(self.page._draft.path.exists())
        # 使用真实保存间隔，等待计时器发出信号，避免负载高时固定等待过早结束。
        self.assertTrue(saved.wait(5000), "草稿自动保存计时器未触发")
        self.assertTrue(self.page._draft.path.is_file(), self.page._draft.status.text())
        self.page = self.ui.SubmitPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.page.refresh()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "生产线")
        self.assertEqual(self.field(QPlainTextEdit, "说明").toPlainText(), "未完成\n第二行")
        self.assertEqual(self.field(QPlainTextEdit, "蓝图码").toPlainText(), "BLUEPRINT:待补充")
        self.assertEqual(self.page.findChild(QSpinBox).value(), 0)
        self.assertEqual(self.page.findChild(self.ui.TagPicker).selected_names(), ["新手"])
        editor = self.page.findChild(self.ui.ProductionEditor)
        self.assertEqual(editor.unit.currentData(), "sec")
        self.assertEqual(editor.inputs.rows[0].per_minute, 1)
        self.assertEqual(editor.outputs.rows[0].choice.value, "铁块")
        self.assertEqual(editor.outputs.rows[0].spin.value(), 0)

    def test_account_and_version_scopes_and_explicit_discard(self):
        source = {"id": 7, "title": "原图"}
        report = {"id": 7, "blueprint_title": "原反馈"}
        self.page.refresh()
        self.field(QLineEdit, "标题").setText("独立草稿")
        self.page.refresh()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "独立草稿")
        self.page.start_blueprint_version(source)
        self.field(QLineEdit, "标题").setText("新版草稿")
        self.page.start_new_version(report)
        self.assertEqual(self.field(QLineEdit, "标题").text(), "原反馈")
        self.field(QLineEdit, "标题").setText("反馈草稿")
        self.window.user["id"] = 2
        self.page.start_new_version(report)
        self.assertEqual(self.field(QLineEdit, "标题").text(), "原反馈")
        self.page.refresh()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "")
        self.window.user["id"] = 1
        self.page.start_new_version(report)
        self.assertEqual(self.field(QLineEdit, "标题").text(), "反馈草稿")
        self.messages.question.return_value = self.messages.Yes
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "清空草稿").click()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "原反馈")
        self.assertFalse(self.page._draft.path.exists())
        self.page.start_blueprint_version(source)
        self.assertEqual(self.field(QLineEdit, "标题").text(), "新版草稿")
        self.page.refresh()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "独立草稿")

    def test_failed_upload_keeps_mecha_without_original_file(self):
        self.page.refresh()
        raw = b"\xff\x00draft"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "机甲.mecha"
            path.write_bytes(raw)
            self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.window.api.post.side_effect = self.ui.ApiError("上传失败")
        self.choose_category("机甲")
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "发布蓝图").click()
        self.page.refresh()
        self.assertEqual(self.kind().currentData(), "mecha")
        self.window.api.post.reset_mock(side_effect=True)
        upload, = self.publish("发布蓝图")
        self.assertEqual(upload.args[1]["file_name"], "机甲.mecha")
        self.assertEqual(base64.b64decode(upload.args[1]["content_base64"]), raw)
        self.page.flush_draft()
        self.page.refresh()
        self.assertEqual(self.kind().currentData(), "factory")
        self.assertFalse(self.page._draft.path.exists())

    def test_disk_failure_keeps_draft_in_memory_until_retry(self):
        self.page.refresh()
        self.field(QLineEdit, "标题").setText("待重试")
        with patch("dspm.desktop.drafts.replace_file", side_effect=OSError("磁盘已满")):
            self.assertFalse(self.page.flush_draft())
            self.page.refresh()
            self.assertEqual(self.field(QLineEdit, "标题").text(), "待重试")
        self.assertTrue(self.page.flush_draft())
        self.assertTrue(self.page._draft.path.exists())

    def test_switch_and_close_do_not_ignore_failed_version_drafts(self):
        self.page.start_blueprint_version({"id": 7})
        self.field(QLineEdit, "标题").setText("待写入新版")
        path = self.page._draft.path
        with patch("dspm.desktop.drafts.replace_file", side_effect=OSError("磁盘已满")):
            next(b for b in self.page.findChildren(QPushButton) if b.text() == "切回独立投稿").click()
            self.assertEqual(self.field(QLineEdit, "标题").text(), "待写入新版")
            self.messages.warning.assert_called_once()
            # 即便用户确认切页，此后也要重试上一表单的草稿。
            self.page.refresh()
            self.assertNotEqual(self.page._draft.path, path)
            self.assertFalse(self.page.flush_pending())
        self.assertTrue(self.page.flush_pending())
        self.assertTrue(path.is_file())
        self.page.start_blueprint_version({"id": 7})
        self.assertEqual(self.field(QLineEdit, "标题").text(), "待写入新版")

    def test_failed_version_link_can_retry_after_restart_without_uploading_again(self):
        src = {"id": 7, "kind": "mecha"}
        uploaded = {"id": 9, "kind": "mecha", "uploader_id": 1, "fingerprint": "NEW"}
        api = self.window.api
        api.post.side_effect = [{"blueprint": uploaded}, self.ui.ApiError("暂时无法关联", 503), {"ok": True}]
        self.page.start_blueprint_version(src)
        path = Path(__file__).parent / "fixtures" / "blueprint_mecha.mecha"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.choose_category("机甲")
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "发布新版本").click()
        self.window.open_detail.assert_not_called()
        self.page = self.ui.SubmitPage(self.window)
        self.addCleanup(self.page.deleteLater)
        self.page.start_blueprint_version(src)
        self.assertFalse(self.field(QLineEdit, "标题").isEnabled())
        retry = next(b for b in self.page.findChildren(QPushButton) if b.text() == "重试关联")
        for changed in ({"uploader_id": 99}, {"fingerprint": "OTHER"}, {"kind": "factory"}):
            api.blueprint.return_value = {**uploaded, **changed}
            retry.click()
            self.assertEqual(api.post.call_count, 2)
        api.blueprint.return_value = uploaded
        retry.click()
        self.window.open_detail.assert_called_once_with(9)
        self.assertEqual(api.post.call_count, 3)
        self.assertEqual(api.post.call_args_list[1:], [
            call("/api/blueprints/7/new-version", {"new_blueprint_id": 9})] * 2)
        self.assertFalse(self.page._draft.path.exists())

    def test_duplicate_is_not_a_receipt_for_feedback(self):
        self.page.start_new_version({"id": 5, "blueprint_kind": "mecha"})
        path = Path(__file__).parent / "fixtures" / "blueprint_mecha.mecha"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.window.api.post.side_effect = self.ui.ApiError("重复", 409, {"blueprint_id": 9})
        self.choose_category("机甲")
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "发布新版本").click()
        self.assertEqual(self.window.api.post.call_count, 1)
        self.assertFalse(any(b.text() == "重试关联" for b in self.page.findChildren(QPushButton)))

    def test_unreadable_draft_cannot_be_overwritten_by_an_empty_form(self):
        self.page.start_blueprint_version({"id": 7})
        self.field(QLineEdit, "标题").setText("未发布的新版")
        self.assertTrue(self.page.flush_pending())
        path = self.page._draft.path
        original = path.read_bytes()
        with patch("dspm.desktop.drafts._read", side_effect=PermissionError("文件被占用")):
            self.page.start_blueprint_version({"id": 7})
        self.assertFalse(self.page.findChildren(QLineEdit))
        self.assertTrue(self.page.flush_pending())
        self.assertEqual(path.read_bytes(), original)
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "重试读取").click()
        self.assertEqual(self.field(QLineEdit, "标题").text(), "未发布的新版")
        self.assertFalse(self.kind().isEnabled())

    def test_legacy_recipe_over_limit_can_be_restored_before_validation(self):
        rows = [{"product": str(i), "per_minute": 1} for i in range(31)]
        source = {"id": 7, "outputs": rows}
        self.page.start_blueprint_version(source)
        self.field(QLineEdit, "标题").setText("配方整理中")
        self.assertTrue(self.page.flush_pending())
        self.page.start_blueprint_version(source)
        self.assertEqual(self.field(QLineEdit, "标题").text(), "配方整理中")
        editor = self.page.findChild(self.ui.ProductionEditor)
        self.assertEqual(editor.draft_data()["outputs"], rows)
        with self.assertRaisesRegex(ValueError, "30 行"):
            editor.collect()

    def test_feedback_retry_keeps_original_version_after_reopening(self):
        report = {"id": 5, "blueprint_kind": "mecha", "new_blueprint_id": 6}
        uploaded = {"id": 9, "kind": "mecha", "uploader_id": 1, "fingerprint": "NEW"}
        api = self.window.api
        api.blueprint.return_value = uploaded
        changed = self.ui.ApiError("反馈已有其他版本", 409)
        api.post.side_effect = [{"blueprint": uploaded}, self.ui.ApiError("失败", 503), changed, changed]
        self.page.start_new_version(report)
        path = Path(__file__).parent / "fixtures" / "blueprint_mecha.mecha"
        self.page.findChild(self.ui.FileDropLabel).fileDropped.emit(str(path))
        self.choose_category("机甲")
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "发布新版本").click()
        report["new_blueprint_id"] = 10
        self.page.start_new_version(report)
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "重试关联").click()
        self.assertEqual(api.post.call_args_list[1:], [
            call("/api/reports/5/new-version", {"new_blueprint_id": 9, "expected_new_blueprint_id": 6})] * 2)
        # 旧草稿没有版本基线，不能把重试时才出现的关联当作用户允许覆盖的版本。
        path = self.page._draft.path
        legacy = json.loads(path.read_text(encoding="utf-8"))
        del legacy["expected_new_blueprint_id"]
        path.write_text(json.dumps(legacy), encoding="utf-8")
        self.page.start_new_version(report)
        next(b for b in self.page.findChildren(QPushButton) if b.text() == "重试关联").click()
        self.assertIsNone(api.post.call_args.args[1]["expected_new_blueprint_id"])
        self.window.open_detail.assert_not_called()
        self.assertTrue(path.exists())
