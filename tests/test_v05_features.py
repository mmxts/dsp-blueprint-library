"""v0.5 新功能：举报→新版→裁决投票、标签页、头像、搜索规则。"""

from __future__ import annotations

import http.cookiejar
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import auth, permissions  # noqa: E402
from dspm.config import save_local_config  # noqa: E402
from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


class Client:
    def __init__(self, base: str):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method: str, path: str, body=None):
        headers = {}
        data = None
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


class FeatureV05Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        b = Path(cls.tmp.name)
        cls.data = b / "data"
        cls.bpdir = b / "bp"
        cls.bpdir.mkdir()
        save_local_config(cls.data, {"game_dir": str(b / "nogame"),
                                     "manual_blueprint_dir": str(cls.bpdir)})
        st = Store(cls.data / "dspm.db")
        cls.st = st
        cls.admin_id = st.create_user("v05admin", auth.hash_password("adminpass"), "甲天尊",
                                      role="admin")
        cls.author_id = st.create_user("v05作者", auth.hash_password("pass1234"), "作者甲",
                                       level=5, is_author=1)
        cls.cls_srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.cls_srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.cls_srv.server_address[1]}"
        cls.admin = Client(cls.url)
        cls.admin.call("POST", "/api/login", {"username": "v05admin", "password": "adminpass"})
        cls.author = Client(cls.url)
        cls.author.call("POST", "/api/login", {"username": "v05作者", "password": "pass1234"})
        cls.texts = {i: (FIX / f"blueprint{i}.txt").read_text(encoding="utf-8") for i in (1, 2, 3)}
        s, j = cls.author.call("POST", "/api/blueprints", {
            "category": "工厂", "text": cls.texts[1], "kind": "factory", "title": "v05原版"})
        assert s == 200, j
        cls.bp1 = j["blueprint"]["id"]
        cls.reporter_id = st.create_user("v05举报人", auth.hash_password("pass1234"), "举报人",
                                         level=5)

    @classmethod
    def tearDownClass(cls):
        cls.cls_srv.shutdown()
        cls.cls_srv.server_close()
        cls.tmp.cleanup()

    def _login(self, username: str, password: str = "pass1234") -> Client:
        c = Client(self.url)
        s, j = c.call("POST", "/api/login", {"username": username, "password": password})
        self.assertEqual(s, 200, j)
        return c

    def test_01_report_new_version_and_arbitration(self):
        reporter = self._login("v05举报人")
        s, j = reporter.call("POST", "/api/reports", {
            "blueprint_id": self.bp1, "reason": "内容有错误 / bug", "detail": "产量写错了"})
        self.assertEqual(s, 200, j)
        rid = j["report"]["id"]

        s, j = self.author.call("GET", "/api/my/feedback")
        self.assertEqual(s, 200)
        self.assertTrue(any(x["id"] == rid for x in j["authored"]))
        self.assertTrue(any(x["id"] == rid for x in reporter.call("GET", "/api/my/feedback")[1]["reported"]))

        # 举报人不能申请裁决
        s, j = reporter.call("POST", f"/api/reports/{rid}/arbitration", {})
        self.assertEqual(s, 400)
        # 举报人不能冒充新版本
        s, j2 = self.author.call("POST", "/api/blueprints", {
            "category": "工厂", "text": self.texts[2], "kind": "factory", "title": "v05新版"})
        self.assertEqual(s, 200, j2)
        new_id = j2["blueprint"]["id"]
        s, j = reporter.call("POST", f"/api/reports/{rid}/new-version",
                             {"new_blueprint_id": new_id})
        self.assertEqual(s, 400)

        s, j = self.author.call("POST", f"/api/reports/{rid}/new-version",
                                {"new_blueprint_id": new_id})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["report"]["new_blueprint_id"], new_id)
        s, j = reporter.call("GET", "/api/my/feedback")
        mine = next(x for x in j["reported"] if x["id"] == rid)
        self.assertEqual(mine["new_blueprint_id"], new_id)

        # 作者申请裁决
        s, j = self.author.call("POST", f"/api/reports/{rid}/arbitration", {})
        self.assertEqual(s, 200, j)
        cid = j["case"]["id"]
        s, cases = reporter.call("GET", "/api/arbitration")
        self.assertTrue(any(c["id"] == cid for c in cases["cases"]))

        # 普通用户（不是当事人）投票 1 票；举报人本人不能投票
        s, denied = reporter.call("POST", f"/api/arbitration/{cid}/vote", {
            "vote": 1, "comment": "我自己举报，不能投"})
        self.assertEqual(s, 400)
        self.st.create_user("v05判官", auth.hash_password("pass1234"), "判官甲", level=5)
        neutral = self._login("v05判官")
        s, j = neutral.call("POST", f"/api/arbitration/{cid}/vote", {
            "vote": 1, "comment": "我下载了，还是有问题"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["case"]["problem_weight"], 1)

        # 风纪委员投票权重 10，评论带头衔
        fid = self.st.create_user("v05风纪", auth.hash_password("pass1234"), "风纪甲", level=3)
        fj = self._login("v05风纪")
        s, j = fj.call("POST", f"/api/arbitration/{cid}/vote", {
            "vote": -1, "comment": "我看没问题"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["case"]["ok_weight"], 10)
        vv = next(v for v in j["case"]["votes"] if v["user_id"] == fid)
        self.assertEqual(vv["weight"], 10)
        self.assertEqual(vv["user_level"], 3)
        # 管理员按现有票数立即结案：0.1 被 10 票翻盘 → 举报不成立
        s, j = self.admin.call("POST", f"/api/admin/arbitration/{cid}/settle", {})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["case"]["result"], "ok")
        self.assertEqual(self.st.get_report(rid)["status"], "dismissed")

    def test_01b_cyber_judge_deadline_and_quorum(self):
        """48 小时截止 + 满 11 位普通判官 → 自动开奖、举报成立。"""
        reporter = self._login("v05举报人")
        author = self._login("v05作者")
        s, j = reporter.call("POST", "/api/reports", {
            "blueprint_id": self.bp1, "reason": "内容有错误 / bug", "detail": "第二条"})
        self.assertEqual(s, 200, j)
        rid2 = j["report"]["id"]
        s, j = author.call("POST", f"/api/reports/{rid2}/arbitration", {"appeal_text": "我不服"})
        self.assertEqual(s, 200, j)
        cid = j["case"]["id"]
        for i in range(11):
            uid = self.st.create_user(f"v05判官{i}", auth.hash_password("pass1234"),
                                      f"判官{i}", level=5)
            self.st.vote_arbitration(cid, self.st.get_user(uid), 1, f"第 {i} 票")
        with self.st.conn() as c:
            c.execute("UPDATE arbitration_cases SET deadline_at=1 WHERE id=?", (cid,))
        case = self.st.get_arbitration_case(cid)
        self.assertEqual(case["status"], "decided")
        self.assertEqual(case["result"], "problem")
        self.assertEqual(self.st.get_report(rid2)["status"], "resolved")
        self.assertEqual(case["juror_count"], 11)

    def test_02_tag_views_and_zaw_search(self):
        s, j = self.max_call("GET", "/api/tag-views")
        self.assertEqual(s, 200)
        self.assertTrue(j["views"])

        # 搜索不搜 description：把作者名用一句描述词测试
        # 用 store 造一条 description 包含独特词的蓝图（不写 title）
        now = 1
        with self.st.conn() as c:
            c.execute("INSERT INTO blueprints (fingerprint,title,description,author_name,created_at,updated_at)"
                      " VALUES ('V05SEARCH','标题没有特殊词','描述里有独特词草莓蓝莓', 'x', ?, ?)", (now, now))
        s, j = self.max_call("GET", "/api/blueprints?q=" +
                             urllib.parse.quote("草莓蓝莓"))
        self.assertEqual(j["total"], 0)

        # tag filter
        with self.st.conn() as c:
            c.execute("UPDATE blueprints SET tags=? WHERE id=?", ("有增产剂,黑盒", self.bp1))
        s, j = self.max_call("GET", "/api/blueprints?tag=" +
                             urllib.parse.quote("有增产剂"))
        self.assertGreaterEqual(j["total"], 1)
        s, j = self.max_call("GET", "/api/blueprints?without_tag=" +
                             urllib.parse.quote("有增产剂"))
        self.assertGreaterEqual(j["total"], 1)

        # 分类 dropdown 按 A→Z
        s, f = self.max_call("GET", "/api/facets")
        names = [c["name"] for c in f["categories"]]
        self.assertEqual(names, sorted(names, key=str.lower))

        # 标签页管理接口（admin）
        s, j = self.admin.call("GET", "/api/tag-views")
        views = [{"name": "测试标签页", "criteria": {"tag": "有增产剂"}}] + [
            {"id": v["id"], "name": v["name"], "criteria": v.get("criteria", {})}
            for v in j["views"] if v["name"] != "测试标签页"]
        s, j = self.admin.call("POST", "/api/admin/tag-views", {"views": views})
        self.assertEqual(s, 200, j)
        self.assertIn("测试标签页", [v["name"] for v in j["views"]])

    def max_call(self, method: str, path: str):
        return self.admin.call(method, path)

    def test_03_avatar_and_first_login(self):
        c = self._login("v05作者")
        s, j = c.call("POST", "/api/account/avatar", {"avatar": "default:2"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["avatar"], "default:2")
        # 小 1x1 PNG data URL
        png = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/"
               "x8AAusB9Y9ZlzgAAAAASUVORK5CYII=")
        s, j = c.call("POST", "/api/account/avatar", {"avatar": png})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["user"]["avatar"].startswith("data:image/png"))
        s, j = c.call("POST", "/api/account/avatar", {"avatar": "evil"})
        self.assertEqual(s, 400)

        s, j = self.admin.call("GET", "/api/admin/users")
        me = next(x for x in j["users"] if x["username"] == "v05作者")
        self.assertTrue(me["first_login_at"])
        self.assertTrue(me["claimed_at"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
