"""v0.6/v0.12：签到、积分使用、赞助者、作者等级、商城、个人主页字段、预览图。"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import auth, economy, tagging  # noqa: E402
from dspm.config import save_local_config  # noqa: E402
from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as r:
                raw = r.read()
                ct = r.headers.get("content-type", "")
                return r.status, json.loads(raw.decode("utf-8")) if "json" in ct else raw.decode("utf-8")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8"))
            except Exception:
                return e.code, {"raw": raw.decode("utf-8", "replace")}


class FeatureV06Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        b = Path(cls.tmp.name)
        cls.data = b / "data"
        cls.bpdir = b / "bp"
        cls.bpdir.mkdir()
        save_local_config(cls.data, {"game_dir": str(b / "nogame"),
                                     "manual_blueprint_dir": str(cls.bpdir)})
        cls.st = Store(cls.data / "dspm.db")
        cls.admin_id = cls.st.create_user("v06admin", auth.hash_password("adminpass"), "甲天尊",
                                          role="admin")
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.admin = Client(cls.url)
        cls.admin.call("POST", "/api/login", {"username": "v06admin", "password": "adminpass"})
        cls.texts = {i: (FIX / f"blueprint{i}.txt").read_text(encoding="utf-8") for i in (1, 2, 3)}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _user(self, username):
        s, j = self.admin.call("POST", "/api/admin/users", {
            "username": username, "display_name": username, "password": "pass1234"})
        self.assertEqual(s, 200, j)
        c = Client(self.url)
        s, j = c.call("POST", "/api/login", {"username": username, "password": "pass1234"})
        self.assertEqual(s, 200, j)
        return c, j["user"]["id"]

    def _upload(self, text, title, price=1):
        s, j = self.admin.call("POST", "/api/blueprints",
                               {"category": "工厂", "text": text, "kind": "factory", "title": title, "price": price})
        self.assertEqual(s, 200, j)
        return j["blueprint"]["id"]

    def test_01_checkin_use_and_price(self):
        c, uid = self._user("v06普通")
        s, j = c.call("GET", "/api/me/wallet")
        self.assertEqual(j["points"], 0)
        s, j = c.call("POST", "/api/checkin", {})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["checkin"]["gained"], 10)
        self.assertEqual(j["checkin"]["points"], 10)
        s, j = c.call("POST", "/api/checkin", {})
        self.assertEqual(s, 400)

        bid = self._upload(self.texts[1], "v06 积分图")
        box = self.st.get_blueprint(bid)
        self.assertEqual(box["price"], 1)
        s, raw = c.call("GET", f"/api/blueprints/{bid}/download")
        self.assertEqual(s, 200)
        self.assertEqual(c.call("GET", "/api/me/wallet")[1]["points"], 9)
        s, raw = c.call("GET", f"/api/blueprints/{bid}/download")
        self.assertEqual(s, 200)
        self.assertEqual(c.call("GET", "/api/me/wallet")[1]["points"], 9)

        # 作者等级 / 定价上限
        self.assertEqual(economy.author_level(0), 1)
        self.assertEqual(economy.author_level(60), 2)
        self.assertEqual(economy.author_level(19999), 9)
        self.assertEqual(economy.author_level(20000), 10)
        self.assertEqual(economy.max_price_for(60), 2)
        self.assertEqual(economy.max_price_for(20000), 100)
        self.assertEqual(economy.author_experience(1, {5: 1}), 75)
        self.assertEqual(economy.author_experience(1, {1: 1}), 0)  # 差评扣成 0
        # 价格超上限不给传
        s, j = self.admin.call("POST", "/api/blueprints",
                               {"category": "工厂", "text": self.texts[2], "kind": "factory", "title": "太贵", "price": 101})
        self.assertEqual(s, 400)

        # 平台固定抽 5% 积分：定价 20 作者得 19（扣的是积分不是现金）
        before_ap = int(self.st.get_user(self.admin_id).get("author_points") or 0)
        self.admin.call("POST", f"/api/admin/users/{uid}/points", {"delta": 100})
        self.st.update_blueprint(bid, price=20)
        with self.st.conn() as cc:
            cc.execute("DELETE FROM blueprint_purchases WHERE user_id=?", (uid,))
        r = self.st.use_blueprint(uid, bid)
        self.assertEqual(r["charged"], 20)
        after_ap = int(self.st.get_user(self.admin_id).get("author_points") or 0)
        self.assertEqual(after_ap - before_ap, 19)
        self.assertEqual(tagging.infer_final_product("120白糖", "", "", "factory"), "宇宙矩阵")
        self.assertEqual(tagging.infer_final_product("一台机器", "", "", "factory"), "未分类")
        self.assertEqual(tagging.infer_final_product("x", "输出：卡西米尔晶体", "", "factory"),
                         "卡西米尔晶片")
        self.assertEqual(tagging.parse_per_minute("每分钟 120 个白糖"), 120)

    def test_02_sponsor_and_shop(self):
        c, uid = self._user("v06赞助者")
        s, j = self.admin.call("POST", f"/api/admin/users/{uid}/sponsor", {"on": True})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["user"]["sponsor_active"])
        s, j = c.call("GET", "/api/me")
        self.assertTrue(j["user"]["sponsor_active"])
        self.assertEqual(j["user"]["level"], 5)  # 赞助不是会员等级
        s, j = c.call("GET", "/api/sponsors?q=v06")
        self.assertEqual(j["total"], 1)
        self.assertTrue(j["sponsors"][0]["sponsor_active"])

        # 赞助没有功能特权：签到只 +10，下蓝图照样扣积分
        s, j = c.call("POST", "/api/checkin", {})
        self.assertEqual(j["checkin"]["gained"], 10)
        bid = self.st.list_blueprints(q="v06 积分图", page_size=5)["items"][0]["id"]
        self.st.update_blueprint(bid, price=1)
        before = c.call("GET", "/api/me/wallet")[1]["points"]
        s, raw = c.call("GET", f"/api/blueprints/{bid}/download")
        self.assertEqual(s, 200)
        after_use = c.call("GET", "/api/me/wallet")[1]["points"]
        self.assertEqual(after_use, before - 1)

        # 管理员加积分 → 买装扮 → 装备
        s, j = self.admin.call("POST", f"/api/admin/users/{uid}/points", {"delta": 100})
        self.assertEqual(s, 200, j)
        s, j = c.call("GET", "/api/shop")
        self.assertTrue(j["items"])
        s, j = c.call("POST", "/api/shop/buy", {"code": "title_fisher"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["points"], after_use + 100 - 30)
        s, j = c.call("POST", "/api/shop/equip", {"code": "title_fisher"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["equipped"].get("title"), "title_fisher")

        # 取消赞助者 → 名单里没了
        s, j = self.admin.call("POST", f"/api/admin/users/{uid}/sponsor", {"on": False})
        self.assertEqual(s, 200, j)
        self.assertFalse(j["user"]["sponsor_active"])
        s, j = c.call("GET", "/api/sponsors?q=v06")
        self.assertEqual(j["total"], 0)

    def test_bilibili_uid_matches_profile_link(self):
        client, uid = self._user("v06主页")
        path = "/api/account/profile"
        status, result = client.call("POST", path, {"bilibili_uid": " ００１２３ "})
        self.assertEqual(status, 200)
        self.assertEqual(result["user"]["bilibili_uid"], "123")
        for value in (0, "０００", "1" * 16, "1/2", "https://example.invalid"):
            with self.subTest(value=value):
                self.assertEqual(client.call("POST", path, {"bilibili_uid": value})[0], 400)
        self.assertEqual(client.call("GET", f"/api/users/{uid}")[1]["user"]["bilibili_uid"], "123")
        self.assertEqual(client.call("POST", path, {"bilibili_uid": ""})[1]["user"]["bilibili_uid"], "")

    def test_03_profile_preview_and_my_edit(self):
        c, uid = self._user("v06资料")
        s, j = c.call("POST", "/api/account/profile", {"bio": "戴森球爱好者", "bilibili_uid": "12345"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["bilibili_uid"], "12345")
        s, j = c.call("POST", "/api/account/profile", {"bilibili_uid": "https://evil.example"})
        self.assertEqual(s, 400)
        s, j = c.call("GET", f"/api/users/{uid}")
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["bio"], "戴森球爱好者")
        self.assertEqual(j["user"]["bilibili_uid"], "12345")
        self.assertIn("blueprints", j)
        s, j = self.admin.call("POST", f"/api/users/{uid}/follow", {})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["is_following"])
        self.assertEqual(j["followers"], 1)
        s, j = self.admin.call("GET", f"/api/users/{uid}")
        self.assertTrue(j["is_following"])
        self.assertEqual(j["stats"]["followers"], 1)

        bid = self._upload(self.texts[2], "v06 预览图")
        tiny = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/"
                "x8AAusB9Y9ZlzgAAAAASUVORK5CYII=")
        s, j = self.admin.call("POST", f"/api/blueprints/{bid}/preview", {"preview": tiny})
        self.assertEqual(s, 200, j)
        s, j = c.call("GET", f"/api/blueprints/{bid}")
        self.assertEqual(j["blueprint"]["preview"], tiny)
        s, j = c.call("GET", "/api/blueprints?q=v06%20%E9%A2%84%E8%A7%88%E5%9B%BE")
        self.assertTrue(any(x["preview"] == tiny for x in j["items"]))
        s, j = c.call("POST", f"/api/my/blueprints/{bid}/edit", {"price": 1, "tags": "黑盒"})
        # c 不是作者/上传者 → 403
        self.assertEqual(s, 403)

        s, jn = self.admin.call("POST", "/api/blueprints", {
            "text": (FIX / "blueprint_dyson.txt").read_text(encoding="utf-8"),
            "category": "戴森球", "kind": "dyson_sphere", "title": "v06 预览图新版"})
        self.assertEqual(s, 200, jn)
        new_id = jn["blueprint"]["id"]
        s, j = self.admin.call("POST", f"/api/blueprints/{bid}/new-version",
                               {"new_blueprint_id": new_id})
        self.assertEqual(s, 200, j)
        s, j = self.admin.call("GET", f"/api/blueprints/{bid}")
        self.assertTrue(j["blueprint"].get("latest_version_id"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
