"""HTTP 接口端到端测试：登录 → 邀请码 → 上传 → 评分 → 订阅 → 同步 → 管理员。"""

from __future__ import annotations

import base64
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

from dspm import auth  # noqa: E402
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
            with self.opener.open(req, timeout=30) as r:
                raw = r.read()
                ctype = r.headers.get("content-type", "")
                return r.status, json.loads(raw.decode("utf-8")) if "json" in ctype else raw.decode("utf-8")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8"))
            except Exception:
                return e.code, {"raw": raw.decode("utf-8", "replace")}


class ApiFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "data"
        cls.bpdir = Path(cls.tmp.name) / "bp"
        save_local_config(cls.data, {
            "game_dir": str(Path(cls.tmp.name) / "没有这个游戏目录"),
            "manual_blueprint_dir": str(cls.bpdir),
        })
        store = Store(cls.data / "dspm.db")
        store.create_user("admin", auth.hash_password("adminpass"), "管理员", role="admin")
        cls.store = store
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.texts = [(FIXTURES / f"blueprint{i}.txt").read_text(encoding="utf-8") for i in (1, 2, 3)]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    # ---------------------------------------------------------------- flow

    def test_01_admin_login_and_invites(self):
        ApiFlowTest.admin = Client(self.base)
        s, j = self.admin.call("POST", "/api/login", {"username": "admin", "password": "adminpass"})
        self.assertEqual(s, 200)
        self.assertEqual(j["user"]["role"], "admin")
        s, j = self.admin.call("GET", "/api/me")
        self.assertEqual(j["user"]["username"], "admin")
        self.assertEqual(j["subscription_count"], 0)

        ApiFlowTest.codes = []
        for note in ("作者甲", "用户乙"):
            s, j = self.admin.call("POST", "/api/admin/invites", {"note": note, "expires_days": 7})
            self.assertEqual(s, 200, j)
            self.assertIsNotNone(j.get("expires_at"))
            self.codes.append(j["code"])
        self.assertTrue(self.codes[0].startswith("DSP-"))
        # 不填有效期 = 永久
        s, j = self.admin.call("POST", "/api/admin/invites", {"note": "永久码"})
        self.assertEqual(s, 200, j)
        self.assertIsNone(j.get("expires_at"))

        # 根页面现在是“请用桌面程序”的提示，不是旧网页
        s, body = Client(self.base).call("GET", "/")
        self.assertEqual(s, 200)
        self.assertIn("桌面", body)

    def test_02_open_register_then_claim_upload_invite(self):
        ApiFlowTest.author = Client(self.base)
        s, j = self.author.call("POST", "/api/register", {
            "username": "作者甲", "display_name": "慢慢下天山", "password": "secret1"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["role"], "member")
        self.assertFalse(j["user"]["can_upload"])

        # 没有上传资格 → 上传被拒
        s, j = self.author.call("POST", "/api/blueprints", {"text": self.texts[0]})
        self.assertEqual(s, 403)
        self.assertIn("上传资格", j["error"])

        # 填错上传邀请码
        s, j = self.author.call("POST", "/api/upload-invite", {"code": "DSP-NOPE-NOPE"})
        self.assertEqual(s, 400)
        # 填对 → 有资格
        s, j = self.author.call("POST", "/api/upload-invite", {"code": self.codes[0]})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["user"]["can_upload"])

        # 另一个用户：自由注册，然后领第二个上传邀请码
        ApiFlowTest.reader = Client(self.base)
        s, j = self.reader.call("POST", "/api/register", {
            "username": "reader", "display_name": "读者乙", "password": "secret2"})
        self.assertEqual(s, 200, j)
        # v0.6 起下载/订阅要积分；先签到拿 10 分
        s, j = self.reader.call("POST", "/api/checkin", {})
        self.assertEqual(s, 200, j)
        self.assertFalse(j["user"]["can_upload"])
        # 同一个上传邀请码不能用第二次
        s, j = self.reader.call("POST", "/api/upload-invite", {"code": self.codes[0]})
        self.assertEqual(s, 400)
        s, j = self.reader.call("POST", "/api/upload-invite", {"code": self.codes[1]})
        self.assertEqual(s, 200)
        self.assertTrue(j["user"]["can_upload"])

        # 只看不投的普通用户
        ApiFlowTest.viewer = Client(self.base)
        s, j = self.viewer.call("POST", "/api/register", {
            "username": "viewer", "display_name": "路人丙", "password": "secret3"})
        self.assertEqual(s, 200, j)
        self.assertFalse(j["user"]["can_upload"])
        s, j = self.viewer.call("GET", "/api/blueprints")
        self.assertEqual(s, 200)
        s, j = self.viewer.call("POST", "/api/blueprints", {"text": self.texts[0]})
        self.assertEqual(s, 403)

    def test_03_upload_and_duplicate(self):
        # 没登录不能传
        anon = Client(self.base)
        s, _ = anon.call("POST", "/api/blueprints", {"text": self.texts[0]})
        self.assertEqual(s, 401)

        # 坏文本被挡
        s, j = self.author.call("POST", "/api/blueprints", {"category": "工厂", "text": "not a blueprint"})
        self.assertEqual(s, 400)
        self.assertIn("BLUEPRINT", j["error"])

        s, j = self.author.call("POST", "/api/blueprints", {
            "text": self.texts[0], "category": "工厂", "tags": "风电,新手",
            "description": "测试用", "title": "风电十二台"})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["buildings"], 12)
        self.assertEqual(bp["data_version"], 1)
        self.assertEqual(bp["author_name"], "慢慢下天山")
        self.assertEqual(bp["category"], "工厂")
        self.assertEqual(sorted(bp["tags_list"]), ["新手", "风电"])
        self.addCleanup(lambda: None)
        ApiFlowTest.bp1 = bp["id"]

        # 同内容改名重传 → 409，带已有 id
        s, j = self.reader.call("POST", "/api/blueprints", {"category": "工厂", "text": self.texts[0], "title": "换个名字"})
        self.assertEqual(s, 409)
        self.assertTrue(j.get("duplicate"))
        self.assertEqual(j["blueprint_id"], bp["id"])
        self.assertIn("慢慢下天山", j["error"])

        s, j = self.author.call("POST", "/api/blueprints", {"text": self.texts[1], "category": "戴森球"})
        self.assertEqual(s, 200, j)
        ApiFlowTest.bp2 = j["blueprint"]["id"]

        s, j = anon.call("GET", "/api/blueprints")
        self.assertEqual(s, 200)
        self.assertEqual(j["total"], 2)
        self.assertEqual(j["stats"]["blueprints"], 2)

    def test_04_rating_and_sort(self):
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp1}/rating", {"stars": 5})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["my_rating"], 5)
        self.assertEqual(bp["rating_count"], 1)
        self.assertAlmostEqual(bp["avg_rating"], 5.0)
        # 贝叶斯： (5*1 + 3*5)/(1+5) = 3.333
        self.assertAlmostEqual(bp["bayes_rating"], 10 / 3, places=2)

        # 作者再打 4 星 → 平均 4.5
        s, j = self.author.call("POST", f"/api/blueprints/{self.bp1}/rating", {"stars": 4})
        self.assertEqual(s, 200, j)
        self.assertAlmostEqual(j["blueprint"]["avg_rating"], 4.5)
        self.assertEqual(j["blueprint"]["rating_count"], 2)

        # 读者给第二张打 1 星
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp2}/rating", {"stars": 1})
        self.assertEqual(s, 200)

        # 非法星星
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp2}/rating", {"stars": 9})
        self.assertEqual(s, 400)

        s, j = self.reader.call("GET", "/api/blueprints?sort=rating")
        self.assertEqual(s, 200)
        self.assertEqual(j["items"][0]["id"], self.bp1)
        self.assertEqual([x["id"] for x in j["items"]], [self.bp1, self.bp2])
        s, j = self.reader.call("GET", "/api/blueprints?sort=uses")
        self.assertEqual(j["items"][0]["id"], self.bp1)

    def test_05_subscribe_sync_and_usage(self):
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp1}/subscribe", {})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["blueprint"]["subscribed"])
        self.assertIn("sync", j)
        self.assertEqual(len(j["sync"]["installed"]), 1)
        subdir = self.bpdir / "订阅"
        files = list(subdir.glob("*.txt"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_text(encoding="utf-8").strip(), self.texts[0].strip())
        self.assertIn("慢慢下天山", files[0].name)

        s, j = self.reader.call("GET", f"/api/blueprints/{self.bp1}")
        self.assertEqual(j["blueprint"]["use_count"], 1)

        # 再同步不重复计使用数
        s, j = self.reader.call("POST", "/api/local/sync", {})
        self.assertEqual(s, 200)
        self.assertEqual(j["installed"], [])
        self.assertEqual(j["unchanged"], 1)
        s, j = self.reader.call("GET", f"/api/blueprints/{self.bp1}")
        self.assertEqual(j["blueprint"]["use_count"], 1)

        # 取消订阅：本地订阅文件跟着删掉（2026-12-19 改）
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp1}/subscribe", {"on": False})
        self.assertFalse(j["blueprint"]["subscribed"])
        self.assertEqual(len(list(subdir.glob("*.txt"))), 0)
        self.assertEqual(len((j.get("sync") or {}).get("removed") or []), 1)

        s, j = self.reader.call("GET", "/api/me/subscriptions")
        self.assertEqual(j["items"], [])

        # 别的用户订阅和同步
        s, j = self.author.call("POST", f"/api/blueprints/{self.bp2}/subscribe", {})
        self.assertEqual(s, 200)
        self.assertEqual(j["blueprint"]["use_count"], 1)

    def test_06_download(self):
        s, j = self.reader.call("GET", f"/api/blueprints/{self.bp1}/download")
        self.assertEqual(s, 200)
        self.assertEqual(j.strip(), self.texts[0].strip())
        s, j = self.reader.call("GET", "/api/blueprints/99999/download")
        self.assertEqual(s, 404)

    def test_07_admin_author_and_status(self):
        s, j = self.admin.call("POST", f"/api/admin/blueprints/{self.bp1}/author",
                               {"author_name": "佚名"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["blueprint"]["author_name"], "佚名")
        # 普通用户不能改
        s, _ = self.reader.call("POST", f"/api/admin/blueprints/{self.bp1}/author",
                                {"author_name": "我"})
        self.assertEqual(s, 403)
        # 下架后广场看不到、详情 404，管理员还能看
        s, j = self.admin.call("POST", f"/api/admin/blueprints/{self.bp1}/status",
                               {"status": "hidden"})
        self.assertEqual(s, 200)
        s, j = self.reader.call("GET", f"/api/blueprints/{self.bp1}")
        self.assertEqual(s, 404)
        s, j = self.reader.call("GET", "/api/blueprints")
        self.assertEqual(j["total"], 1)
        s, j = self.admin.call("GET", "/api/blueprints?all=1")
        self.assertEqual(j["total"], 2)
        s, j = self.admin.call("POST", f"/api/admin/blueprints/{self.bp1}/status",
                               {"status": "published"})
        self.assertEqual(s, 200)

    def test_08_admin_invites_list_and_revoke(self):
        s, j = self.admin.call("GET", "/api/admin/invites")
        self.assertEqual(s, 200)
        self.assertTrue(all("code" in i for i in j["invites"]))
        s, j = self.admin.call("POST", "/api/admin/invites", {"note": "待删"})
        code = j["code"]
        s, j = self.admin.call("DELETE", f"/api/admin/invites/{code}")
        self.assertEqual(s, 200)

    def test_09_logout(self):
        c = Client(self.base)
        s, _ = c.call("POST", "/api/login", {"username": "reader", "password": "secret2"})
        self.assertEqual(s, 200)
        s, _ = c.call("POST", "/api/logout", {})
        self.assertEqual(s, 200)
        s, j = c.call("GET", "/api/me")
        self.assertIsNone(j["user"])

    def test_10_kinds_dyson_mecha(self):
        dyson_text = (FIXTURES / "blueprint_dyson.txt").read_text(encoding="utf-8")
        mecha_bytes = (FIXTURES / "blueprint_mecha.mecha").read_bytes()

        # 戴森球文本当工厂交 → 挡
        s, j = self.author.call("POST", "/api/blueprints", {"category": "工厂", "text": dyson_text})
        self.assertEqual(s, 400)

        s, j = self.author.call("POST", "/api/blueprints", {
            "category": "戴森球", "text": dyson_text, "kind": "dyson_sphere", "title": "戴森球-450节点"})
        self.assertEqual(s, 200, j)
        d = j["blueprint"]
        self.assertEqual(d["kind"], "dyson_sphere")
        self.assertEqual(d["kind_label"], "戴森球")
        self.assertEqual(d["game_version"], "0.9.25.12201")
        ApiFlowTest.bp_dyson = d["id"]

        s, j = self.author.call("POST", "/api/blueprints", {
            "category": "机甲", "kind": "mecha", "file_name": "Giant Sword.mecha",
            "content_base64": base64.b64encode(mecha_bytes).decode(), "title": "大剑机甲"})
        self.assertEqual(s, 200, j)
        m = j["blueprint"]
        self.assertEqual(m["kind"], "mecha")
        self.assertEqual(m["kind_label"], "机甲")
        self.assertEqual(len(m["fingerprint"]), 64)
        ApiFlowTest.bp_mecha = m["id"]

        s, j = self.author.call("GET", "/api/blueprints?kind=dyson_sphere")
        self.assertEqual(j["total"], 1)
        self.assertEqual(j["items"][0]["id"], self.bp_dyson)
        s, j = self.author.call("GET", "/api/blueprints?kind=mecha")
        self.assertEqual(j["total"], 1)
        s, j = self.author.call("GET", "/api/blueprints")
        self.assertEqual(j["total"], 4)

        # 机甲给错内容 → 挡
        s, j = self.author.call("POST", "/api/blueprints", {
            "category": "机甲", "kind": "mecha", "file_name": "x.mecha",
            "content_base64": base64.b64encode(b"nope").decode()})
        self.assertEqual(s, 400)

        # 订阅后落到各自该去的文件夹
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp_dyson}/subscribe", {})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["blueprint"]["subscribed"])
        dyson_dir = self.bpdir.parent / "DysonBluePrint" / "订阅"
        self.assertTrue(list(dyson_dir.glob("*.txt")))
        s, j = self.reader.call("POST", f"/api/blueprints/{self.bp_mecha}/subscribe", {})
        self.assertEqual(s, 200)
        mecha_dir = self.bpdir.parent / "Customize" / "Mecha"
        files = list(mecha_dir.glob("*.mecha"))
        self.assertEqual(len(files), 1)
        self.assertTrue(files[0].name.startswith("[订阅] "))
        self.assertEqual(files[0].read_bytes(), mecha_bytes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
