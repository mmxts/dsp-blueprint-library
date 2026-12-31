"""v0.13：输入物料 / 非工厂免产物字段 / 投稿管理筛选 / 单位换算。"""
from __future__ import annotations

import base64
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

from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402
from dspm import auth  # noqa: E402


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None):
        headers = {"Content-Type": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as r:
                raw = r.read()
                return r.status, json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))


class FeatureV13Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "data"
        store = Store(cls.data / "dspm.db")
        store.create_user("v13admin", auth.hash_password("adminpass"), "v13管理员", role="admin")
        cls.store = store
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.admin = Client(cls.base)
        s, j = cls.admin.call("POST", "/api/login", {"username": "v13admin", "password": "adminpass"})
        assert s == 200, j

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def test_01_factory_inputs_and_upload_filters(self):
        text = (FIX / "blueprint1.txt").read_text(encoding="utf-8")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "工厂", "text": text, "kind": "factory", "title": "v13 输入物料测试",
            "price": 1, "final_product": "铁块", "per_minute": 120,
            "tags": "黑盒, 新手",
            "inputs": [{"product": "铁矿", "per_minute": 60},
                       {"product": "煤矿", "per_minute": 30}],
        })
        self.assertEqual(s, 200, j)
        bid = j["blueprint"]["id"]
        self.assertEqual(len(j["blueprint"]["inputs"]), 2)
        self.assertEqual(j["blueprint"]["inputs"][0], {"product": "铁矿", "per_minute": 60.0})

        # 投稿管理搜索（和广场共用字段）：q / 类型 / 产物 / 标签
        q = urllib.parse.quote("输入物料")
        s, j = self.admin.call("GET", f"/api/me/uploads?q={q}&kind=factory&product={urllib.parse.quote('铁块')}")
        self.assertEqual(s, 200)
        self.assertEqual(j["total"], 1)
        self.assertEqual(j["items"][0]["id"], bid)
        s, j = self.admin.call("GET", f"/api/me/uploads?tag={urllib.parse.quote('黑盒')}")
        self.assertTrue(any(x["id"] == bid for x in j["items"]))
        s, j = self.admin.call("GET", f"/api/me/uploads?without_tag={urllib.parse.quote('黑盒')}")
        self.assertFalse(any(x["id"] == bid for x in j["items"]))

        # 编辑：输入物料改成一条，单位仍旧按 /分钟 存
        s, j = self.admin.call("POST", f"/api/my/blueprints/{bid}/edit", {
            "per_minute": 180, "tags": "黑盒",
            "inputs": [{"product": "铁矿", "per_minute": 90}],
        })
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["per_minute"], 180.0)
        self.assertEqual(j["blueprint"]["inputs"], [{"product": "铁矿", "per_minute": 90.0}])

    def test_02_nonfactory_no_product_or_rate(self):
        # 戴森球：不带 final_product / per_minute 也能过
        dyson = (FIX / "blueprint_dyson.txt").read_text(encoding="utf-8")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "戴森球", "text": dyson, "kind": "dyson_sphere", "title": "v13 戴森球不用产物"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["final_product"], "")
        self.assertEqual(j["blueprint"]["per_minute"], 0.0)
        self.assertEqual(j["blueprint"]["inputs"], [])

        # 机甲：只有文件 content_base64，不带 final_product / per_minute
        mecha = base64.b64encode((FIX / "blueprint_mecha.mecha").read_bytes()).decode("ascii")
        s, j = self.admin.call("POST", "/api/blueprints", {
            "category": "机甲", "kind": "mecha", "title": "v13 机甲不用产物", "content_base64": mecha})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["final_product"], "")
        self.assertEqual(j["blueprint"]["per_minute"], 0.0)

    def test_03_rate_unit_conversion_helpers(self):
        from dspm.rates import rate_display_value, rate_text, rate_to_min

        self.assertEqual(rate_text(120, "min"), "120 /分")
        self.assertEqual(rate_text(120, "sec"), "2 /秒")
        self.assertEqual(rate_text(60.000001, "min"), "60.000001 /分")
        self.assertEqual(rate_display_value(120, "sec"), 2.0)
        self.assertEqual(rate_to_min(2, "sec"), 120.0)


if __name__ == "__main__":
    unittest.main()
