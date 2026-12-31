"""蓝图广场的筛选计数、分页和投稿数据一致性。"""

import json
import tempfile
import unittest
from pathlib import Path

from dspm import server


class CatalogDataTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(Path(tmp.name), local_enabled=False, auto_sync=False)
        self.db = self.app.store
        self.uid = self.db.create_user("author", "unused", "作者", role="admin")
        self.user = self.db.get_user(self.uid)

    def test_search_and_facets_include_primary_and_secondary_products(self):
        outputs = [{"product": "铁块", "per_minute": 60}, {"product": "氢", "per_minute": 30}]
        self.db.insert_blueprint({"fingerprint": "multi", "outputs_json": json.dumps(
            outputs, ensure_ascii=False), "final_product": "铁块", "category": "黑盒"})
        self.db.insert_blueprint({"fingerprint": "legacy", "final_product": "氢"})
        self.db.insert_blueprint({"fingerprint": "hidden", "title": "氢", "status": "hidden"})
        self.db.insert_blueprint({"fingerprint": "other", "title": "氢", "kind": "mecha"})
        for query, total in (("铁块", 1), ("氢", 2)):
            filters = {"q": query, "kind": "factory"}
            facets = self.db.facets(**filters)
            self.assertEqual(self.db.list_blueprints(**filters)["total"], total)
            self.assertEqual(sum(c["count"] for c in facets["categories"]), total)
            self.assertEqual({p["name"]: p["count"] for p in facets["products"]}[query], total)

    def test_facet_options_round_trip_with_old_or_missing_fields(self):
        self.db.insert_blueprint({"fingerprint": "blank", "category": "  ", "category_path": " "})
        self.db.insert_blueprint({"fingerprint": "legacy", "category": " 基础_100% ",
                                  "final_product": " 铁块 "})
        self.db.insert_blueprint({"fingerprint": "sub", "category_path": " 基础_100% / 冶炼 ",
                                  "outputs_json": '[{"product":"氢"},{"product":"氢"}]'})
        self.db.insert_blueprint({"fingerprint": "similar", "category_path": "基础A100/冶炼"})
        facets = self.db.facets()
        for category in facets["categories"]:
            for option in [category, *category["children"]]:
                path = option.get("path", option["name"])
                result = self.db.list_blueprints(category_path=path)
                self.assertEqual(result["total"], option["count"], path)
        for product in facets["products"]:
            result = self.db.list_blueprints(product=product["name"])
            self.assertEqual(result["total"], product["count"], product["name"])
        self.assertEqual(self.db.list_blueprints(category_path="基础_100%")["total"], 2)

    def test_ranking_before_pagination_keeps_viewer_metadata(self):
        rated, used, other = [self.db.insert_blueprint({"fingerprint": str(i), "tags": "测试"})
                              for i in range(3)]
        self.db.rate(self.uid, rated, 5)
        self.db.record_usage(self.uid, [used])
        self.db.set_subscription(self.uid, rated, True)
        for sort, expected in (("rating", [rated, other, used]), ("new", [other, used, rated]),
                               ("uses", [used, rated, other]), ("composite", [used, rated, other]),
                               ("invalid", [used, rated, other])):
            for page, bid in enumerate(expected, 1):
                result = self.db.list_blueprints(sort=sort, page=page, page_size=1, viewer_id=self.uid)
                self.assertEqual(result["total"], 3)
                self.assertEqual(result["items"], [self.db.get_blueprint(bid, self.uid)], sort)

    def test_recipe_rows_are_never_silently_truncated(self):
        rows = [{"product": str(i), "per_minute": 1} for i in range(31)]
        for clean in (server._clean_inputs, server._clean_outputs):
            self.assertEqual(clean(rows[:30]), rows[:30])
            with self.assertRaises(server.ApiError) as err:
                clean(rows)
            self.assertEqual(err.exception.status, 400)
            self.assertIn("30", err.exception.message)

    def test_zero_price_and_non_manufacturing_survive_partial_edits(self):
        text = (Path(__file__).parent / "fixtures" / "blueprint1.txt").read_text(encoding="utf-8")
        body = {"category": "工厂", "text": text, "price": 0, "tags": "测试,非制造型蓝图"}
        bp = server.api_upload(self.app, {"user": self.user, "body": body})["blueprint"]
        self.assertEqual(bp["price"], 0)
        for price in (1, 0):
            req = {"user": self.user, "body": {"price": price, "outputs": []}}
            bp = server.api_my_blueprint_edit(self.app, req, str(bp["id"]))["blueprint"]
            self.assertEqual(bp["price"], price)
            self.assertIn("非制造型蓝图", bp["tags_list"])
            self.assertEqual(bp["outputs"], [])

    def test_admin_metadata_edit_cannot_change_file_kind(self):
        bid = self.db.insert_blueprint({"fingerprint": "sample", "kind": "mecha"})
        req = {"user": self.user, "body": {"kind": "mecha", "title": "机甲"}}
        server.api_admin_blueprint_edit(self.app, req, str(bid))
        req["body"] = {"kind": "factory", "title": "工厂"}
        with self.assertRaises(server.ApiError) as err:
            server.api_admin_blueprint_edit(self.app, req, str(bid))
        self.assertEqual(err.exception.status, 400)
        bp = self.db.get_blueprint(bid)
        self.assertEqual((bp["kind"], bp["title"]), ("mecha", "机甲"))
