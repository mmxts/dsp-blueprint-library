"""v0.14：输入物料来自配方输入并集；非制造型；搜索清空即还原 + 全部重置。"""
from __future__ import annotations

import http.cookiejar
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"

from dspm import auth  # noqa: E402
from dspm.product_data import RECIPE_IO, PRODUCT_TO_GROUP  # noqa: E402
from dspm.product_icons import PRODUCT_ICON_FILES  # noqa: E402
from dspm.input_items import INPUT_EXTRA_ICONS, INPUT_GROUPS, INPUT_ITEMS  # noqa: E402
from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402
from dspm.tagging import DEFAULT_TAG_VIEWS  # noqa: E402


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


class FeatureV14Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "data"
        store = Store(cls.data / "dspm.db")
        store.create_user("v14admin", auth.hash_password("adminpass"), "v14管理员", role="admin")
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.admin = Client(cls.base)
        s, j = cls.admin.call("POST", "/api/login", {"username": "v14admin", "password": "adminpass"})
        assert s == 200, j

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def test_01_input_materials_are_recipe_inputs(self):
        want = set()
        for _outs, ins in RECIPE_IO.values():
            want.update(ins)
        self.assertEqual(set(INPUT_ITEMS), want)
        self.assertEqual(len(INPUT_ITEMS), 107)
        self.assertIn("铁矿", INPUT_ITEMS)
        self.assertIn("水", INPUT_ITEMS)
        self.assertIn("原油", INPUT_ITEMS)
        self.assertNotIn("铁矿", PRODUCT_TO_GROUP)  # 原矿不能当最终产物
        self.assertIn("铁块", INPUT_ITEMS)
        self.assertIn("铁块", PRODUCT_TO_GROUP)
        flat = [x for g in INPUT_GROUPS.values() for x in g]
        self.assertEqual(sorted(flat), sorted(INPUT_ITEMS))
        for name in INPUT_ITEMS:
            self.assertTrue(name in PRODUCT_ICON_FILES or name in INPUT_EXTRA_ICONS, name)

    def test_02_nonmanufacturing_tag_and_upload(self):
        self.assertIn("非制造型蓝图", {v["name"] for v in DEFAULT_TAG_VIEWS})
        s, j = self.admin.call("GET", "/api/tag-views")
        self.assertIn("非制造型蓝图", {v["name"] for v in j["views"]})

        text = (FIX / "blueprint1.txt").read_text(encoding="utf-8")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "工厂", "text": text, "kind": "factory", "title": "v14 非制造型测试",
            "tags": "非制造型蓝图", "final_product": "", "per_minute": 0,
            "inputs": []})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["final_product"], "")
        self.assertEqual(bp["per_minute"], 0.0)
        self.assertEqual(bp["inputs"], [])
        self.assertIn("非制造型蓝图", bp["tags_list"])

        s, j = self.admin.call("GET", "/api/blueprints?tag=" + urllib.parse.quote("非制造型蓝图"))
        self.assertTrue(any(x["id"] == bp["id"] for x in j["items"]))

    def test_03_mark_normal_blueprint_as_nonmanufacturing_on_edit(self):
        text = (FIX / "blueprint2.txt").read_text(encoding="utf-8")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "工厂", "text": text, "kind": "factory", "title": "v14 从制造改非制造",
            "final_product": "铁块", "per_minute": 120,
            "inputs": [{"product": "铁矿", "per_minute": 60}]})
        self.assertEqual(s, 200, j)
        bid = j["blueprint"]["id"]
        s, j = self.admin.call("POST", f"/api/my/blueprints/{bid}/edit", {
            "tags": "非制造型蓝图", "final_product": "", "per_minute": 0, "inputs": []})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["final_product"], "")
        self.assertEqual(bp["per_minute"], 0.0)
        self.assertEqual(bp["inputs"], [])
        self.assertIn("非制造型蓝图", bp["tags_list"])

    def test_04_multiple_outputs_filter_edit(self):
        text = (FIX / "blueprint3.txt").read_text(encoding="utf-8")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "工厂", "text": text, "kind": "factory", "title": "v14 多产物测试",
            "inputs": [{"product": "铁矿", "per_minute": 180}],
            "outputs": [{"product": "铁块", "per_minute": 120},
                        {"product": "氢", "per_minute": 60}]})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        bid = bp["id"]
        self.assertEqual(len(bp["outputs"]), 2)
        self.assertEqual(bp["outputs"][1], {"product": "氢", "per_minute": 60.0})
        self.assertEqual(bp["final_product"], "铁块")

        s, j = self.admin.call("GET", "/api/blueprints?product=" + urllib.parse.quote("氢"))
        self.assertTrue(any(x["id"] == bid for x in j["items"]))
        s, j = self.admin.call("GET", "/api/facets?kind=factory")
        self.assertIn("氢", {x["name"] for x in j["products"]})

        s, j = self.admin.call("POST", f"/api/my/blueprints/{bid}/edit", {
            "outputs": [{"product": "铁块", "per_minute": 180},
                        {"product": "重氢", "per_minute": 30}]})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["outputs"],
                         [{"product": "铁块", "per_minute": 180.0},
                          {"product": "重氢", "per_minute": 30.0}])
        self.assertEqual(j["blueprint"]["final_product"], "铁块")


if __name__ == "__main__":
    unittest.main()
