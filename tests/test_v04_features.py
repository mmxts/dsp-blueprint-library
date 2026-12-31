"""v0.4 新功能测试：权限等级 / 举报排序 / 0 星与取消评分 / 作者认领与过期。"""

from __future__ import annotations

import http.cookiejar
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import auth, authors, permissions  # noqa: E402
from dspm.config import save_local_config  # noqa: E402
from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class Client:
    def __init__(self, base: str):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as r:
                raw = r.read()
                return r.status, json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8"))
            except Exception:
                return e.code, {"raw": raw.decode("utf-8", "replace")}


class FeatureV04Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base_dir = Path(cls.tmp.name)
        cls.data = cls.base_dir / "data"
        cls.bpdir = cls.base_dir / "bp"
        cls.bpdir.mkdir()
        save_local_config(cls.data, {"game_dir": str(cls.base_dir / "nogame"),
                                     "manual_blueprint_dir": str(cls.bpdir)})
        cls.store = Store(cls.data / "dspm.db")
        cls.store.create_user("admin", auth.hash_password("adminpass"), "天尊大人", role="admin")
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.admin = Client(cls.url)
        s, j = cls.admin.call("POST", "/api/login", {"username": "admin", "password": "adminpass"})
        assert s == 200, j
        s, j = cls.admin.call("POST", "/api/blueprints", {
            "text": (FIXTURES / "blueprint1.txt").read_text(encoding="utf-8"),
            "category": "工厂", "kind": "factory", "title": "v04测试蓝图"})
        assert s == 200, j
        cls.bp_id = j["blueprint"]["id"]
        cls.seq = 0

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _new_user(self, username: str) -> tuple[int, Client]:
        s, j = self.admin.call("POST", "/api/admin/users", {
            "username": username, "display_name": username, "password": "pass1234"})
        self.assertEqual(s, 200, j)
        c = Client(self.url)
        s, j2 = c.call("POST", "/api/login", {"username": username, "password": "pass1234"})
        self.assertEqual(s, 200, j2)
        return j["user"]["id"], c

    def test_01_levels_reports_and_names(self):
        s, j = self.admin.call("GET", "/api/levels")
        self.assertEqual(s, 200)
        self.assertEqual([x["name"] for x in j["levels"]],
                         ["天尊", "管理员", "风纪委员", "认证成员", "普通用户", "游客"])

        uid3, c3 = self._new_user("v04委员")
        uid5, c5 = self._new_user("v04普通")
        # 普通用户 5 级
        s, j = self.admin.call("GET", "/api/admin/users")
        me = next(x for x in j["users"] if x["username"] == "v04普通")
        self.assertEqual(me["level"], 5)

        # 只有天尊能设等级
        s, j = c5.call("POST", f"/api/admin/users/{uid5}/level", {"level": 2})
        self.assertEqual(s, 403)
        s, j = self.admin.call("POST", f"/api/admin/users/{uid3}/level", {"level": 3})
        self.assertEqual(s, 200, j)
        s, j = self.admin.call("POST", f"/api/admin/users/{uid3}/level", {"level": 3})
        self.assertEqual(s, 200, j)

        # 两级举报：普通用户先提交，风纪委员后提交 → 风纪委员排最上面
        s, j = c5.call("POST", "/api/reports", {"blueprint_id": self.bp_id, "reason": "内容错误",
                                                 "detail": "普通举报"})
        self.assertEqual(s, 200, j)
        s, j = c3.call("POST", "/api/reports", {"blueprint_id": self.bp_id, "reason": "违规内容",
                                                 "detail": "委员举报"})
        self.assertEqual(s, 200, j)
        s, j = self.admin.call("GET", "/api/admin/reports")
        self.assertEqual(s, 200)
        self.assertGreaterEqual(len(j["reports"]), 2)
        self.assertEqual(j["reports"][0]["reporter_level"], 3)
        self.assertEqual(j["reports"][0]["detail"], "委员举报")

        # 改等级名称（天尊才行）
        s, j = c5.call("POST", "/api/admin/level-names", {"names": {"3": "巡查"}})
        self.assertEqual(s, 403)
        s, j = self.admin.call("POST", "/api/admin/level-names", {"names": {"3": "巡查"}})
        self.assertEqual(s, 200, j)
        s, j = self.admin.call("GET", "/api/levels")
        self.assertEqual(next(x["name"] for x in j["levels"] if x["level"] == 3), "巡查")
        # 改回去，免得影响后面的测试
        self.admin.call("POST", "/api/admin/level-names", {"names": {"3": "风纪委员"}})

        # 管理员（2级）能看举报，但不能改等级
        s, j = self.admin.call("POST", f"/api/admin/users/{uid5}/level", {"level": 2})
        self.assertEqual(s, 200, j)
        c2 = Client(self.url)
        c2.call("POST", "/api/login", {"username": "v04普通", "password": "pass1234"})
        s, j = c2.call("GET", "/api/admin/reports")
        self.assertEqual(s, 200)
        s, j = c2.call("POST", f"/api/admin/users/{uid3}/level", {"level": 5})
        self.assertEqual(s, 403)

        # 不能改自己的等级
        s, j = self.admin.call("POST", "/api/admin/users/1/level", {"level": 2})
        self.assertEqual(s, 400)

        # 处理举报
        rid = j.get("report", {}).get("id") if isinstance(j, dict) else None
        s, j = self.admin.call("GET", "/api/admin/reports")
        open_rep = j["reports"][0]
        s, j = self.admin.call("POST", f"/api/admin/reports/{open_rep['id']}/close",
                               {"status": "resolved"})
        self.assertEqual(s, 200, j)

    def test_02_rating_zero_and_clear(self):
        _, c = self._new_user("v04评分者")
        s, j = c.call("POST", f"/api/blueprints/{self.bp_id}/rating", {"stars": 4})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["my_rating"], 4)
        s, j = c.call("POST", f"/api/blueprints/{self.bp_id}/rating", {"stars": 0})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["my_rating"], 0)
        self.assertTrue(j["blueprint"]["my_rated"])
        self.assertEqual(j["blueprint"]["rating_count"], 1)
        s, j = c.call("DELETE", f"/api/blueprints/{self.bp_id}/rating")
        self.assertEqual(s, 200, j)
        self.assertFalse(j["blueprint"]["my_rated"])
        self.assertEqual(j["blueprint"]["rating_count"], 0)

    def test_03_author_claim_expiry(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td)
            st = Store(data / "dspm.db")
            st.set_setting("formal_release_at", str(int(time.time()) - 366 * 86400))
            h = auth.hash_password("pass1234")
            uid1 = st.create_user("作者甲", h, "作者甲", level=5, is_author=1)
            uid2 = st.create_user("作者乙", h, "作者乙", level=5, is_author=1)
            st.create_user("作者丙", h, "作者丙", level=5, is_author=1)
            st.touch_login(uid1)  # 登录过 = 认领
            now = time.time()
            with st.conn() as c:
                for uid, name, fp in ((uid1, "作者甲", "F1"), (uid2, "作者乙", "F2"),
                                      (3, "作者丙", "F3")):
                    c.execute("INSERT INTO blueprints (fingerprint,title,author_name,author_id,created_at,updated_at)"
                              " VALUES (?,?,?,?,?,?)", (fp, "t" + fp, name, uid, int(now), int(now)))
            rep = authors.expire_unclaimed_authors(st, int(now))
            self.assertEqual(rep["expired"], 2)
            self.assertIsNone(st.get_user(uid2))
            self.assertIsNotNone(st.get_user(uid1))
            with st.conn() as c:
                names = {r["fingerprint"]: r["author_name"] for r in
                         c.execute("SELECT fingerprint, author_name FROM blueprints")}
            self.assertEqual(names["F1"], "作者甲")
            self.assertEqual(names["F2"], "佚名")
            self.assertEqual(names["F3"], "佚名")


if __name__ == "__main__":
    unittest.main(verbosity=2)
