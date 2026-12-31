"""普通投稿必须选用当前目录，历史数据和管理员操作保持兼容。"""

import tempfile
import unittest
from pathlib import Path

from dspm import server
from tests.original_samples import original_sample


class SubmissionCategoriesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(Path(tmp.name), local_enabled=False, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.db = self.app.store
        self.user = self.db.get_user(self.db.create_user("author", "unused", "作者", role="admin"))
        self.text = original_sample()[1].decode()

    def upload(self, **fields):
        request = {"user": self.user, "body": {"text": self.text, **fields}}
        return server.api_upload(self.app, request)["blueprint"]

    def test_missing_forged_or_retired_category_rejected_before_writing(self):
        for value in (None, "", "  ", "未分类", "仙术", "蓝图博物馆", "伪造分类", [], {}, True):
            with self.subTest(value=value), self.assertRaises(server.ApiError) as error:
                self.upload(category=value)
            self.assertEqual(error.exception.status, 400)
            self.assertIn("分类", error.exception.message)
        for fields in ({}, {"category_path": "工厂"}, {"category": "工厂", "category_path": "机甲"},
                       {"category": "工厂", "category_path": "工厂/../机甲"},
                       {"category": "工厂", "category_path": "工厂/伪造分类"},
                       {"category": "工厂", "category_path": ["工厂"]}):
            with self.subTest(fields=fields), self.assertRaises(server.ApiError) as error:
                self.upload(**fields)
            self.assertEqual(error.exception.status, 400)
        self.assertEqual(self.db.list_blueprints()["total"], 0)
        self.assertFalse(list(self.app.upload_dir.iterdir()))

    def test_existing_paths_and_legacy_categories_round_trip(self):
        self.db.insert_blueprint({"fingerprint": "import", "category_path": " 物流 / 星际 / 运输 "})
        self.db.insert_blueprint({"fingerprint": "old", "category": "旧分类"})
        self.db.insert_blueprint({"fingerprint": "hidden", "category": "已隐藏", "status": "hidden"})
        retired = self.db.insert_blueprint({"fingerprint": "retired", "category": "仙术"})
        self.db.insert_blueprint({"fingerprint": "bad", "category_path": "旧分类/../坏目录"})
        choices = server.api_submission_categories(self.app, {"user": self.user})["categories"]
        self.assertTrue({"工厂", "戴森球", "机甲", "旧分类", "物流", "物流/星际", "物流/星际/运输"} <= set(choices))
        self.assertFalse({"已隐藏", "仙术", "未分类", "旧分类/../坏目录"} & set(choices))
        self.assertEqual(self.db.get_blueprint(retired)["category"], "仙术")
        bp = self.upload(category="物流", category_path="物流/星际")
        self.assertEqual((bp["category"], bp["category_path"]), ("物流", "物流/星际"))
        self.assertEqual(self.db.list_blueprints(category_path="物流/星际")["total"], 2)

    def test_no_longer_published_category_cannot_be_reused_from_stale_form(self):
        bid = self.db.insert_blueprint({"fingerprint": "old", "category": "旧目录"})
        self.assertIn("旧目录", self.db.submission_categories())
        self.db.update_blueprint(bid, status="hidden")
        with self.assertRaises(server.ApiError) as error:
            self.upload(category="旧目录")
        self.assertEqual(error.exception.status, 400)
        self.assertFalse(list(self.app.upload_dir.iterdir()))
