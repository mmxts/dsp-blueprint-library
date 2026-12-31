"""v0.3 新功能测试：分类 facet、账号设置、管理编辑、作者署名、迁移撤销、记住登录。"""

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

from dspm import auth, migrate, paths  # noqa: E402
from dspm.authors import extract_author_names  # noqa: E402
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
                ctype = r.headers.get("content-type", "")
                return r.status, json.loads(raw.decode("utf-8")) if "json" in ctype else raw.decode("utf-8")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw.decode("utf-8"))
            except Exception:
                return e.code, {"raw": raw.decode("utf-8", "replace")}


class FeatureV03Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base_dir = Path(cls.tmp.name)
        cls.data = cls.base_dir / "data"
        cls.bpdir = cls.base_dir / "bp"
        cls.bpdir.mkdir()
        save_local_config(cls.data, {
            "game_dir": str(cls.base_dir / "没有这个游戏目录"),
            "manual_blueprint_dir": str(cls.bpdir),
        })
        st = Store(cls.data / "dspm.db")
        st.create_user("admin", auth.hash_password("adminpass"), "管理员", role="admin")
        cls.store = st
        cls.srv = create_server(cls.data, host="127.0.0.1", port=0, auto_sync=False)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.cl = Client(cls.url)
        s, j = cls.cl.call("POST", "/api/login", {"username": "admin", "password": "adminpass"})
        assert s == 200, j
        cls.texts = {i: (FIXTURES / f"blueprint{i}.txt").read_text(encoding="utf-8")
                     for i in (1, 2, 3)}

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _upload(self, i: int) -> int:
        s, j = self.cl.call("POST", "/api/blueprints", {
            "category": "工厂", "text": self.texts[i], "kind": "factory", "title": f"v03测试-{i}"})
        self.assertEqual(s, 200, j)
        return j["blueprint"]["id"]

    def test_01_facets_category_and_version(self):
        bp_id = self._upload(1)
        s, j = self.cl.call("POST", f"/api/admin/blueprints/{bp_id}/edit", {
            "category_path": "D-糖/F-白糖", "tags": "白糖,黑盒"})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["category"], "D-糖")
        self.assertEqual(bp["category_path"], "D-糖/F-白糖")

        s, f = self.cl.call("GET", "/api/facets?kind=factory")
        self.assertEqual(s, 200)
        self.assertTrue(f["categories"])
        self.assertIn("D-糖", [c["name"] for c in f["categories"]])
        dcat = next(c for c in f["categories"] if c["name"] == "D-糖")
        self.assertIn("F-白糖", dcat["children"][0]["name"])
        self.assertTrue(f["versions"])

        s, r = self.cl.call("GET", "/api/blueprints?category_path=" +
                            urllib.parse.quote("D-糖/F-白糖"))
        self.assertEqual(r["total"], 1)
        vf = "0.10.x"
        s, r = self.cl.call("GET", "/api/blueprints?version_family=" + vf)
        self.assertEqual(s, 200)
        self.assertGreaterEqual(r["total"], 1)

    def test_02_account_profile_and_password(self):
        s, j = self.cl.call("POST", "/api/admin/users", {
            "username": "v03user", "display_name": "v03 用户", "password": "oldpass12"})
        self.assertEqual(s, 200, j)
        uid = j["user"]["id"]
        c = Client(self.url)
        s, j = c.call("POST", "/api/login", {"username": "v03user", "password": "oldpass12"})
        self.assertEqual(s, 200, j)
        s, j = c.call("POST", "/api/account/profile", {"display_name": "新显示名"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["display_name"], "新显示名")
        s, j = c.call("POST", "/api/account/password", {"old_password": "wrong", "new_password": "newpass12"})
        self.assertEqual(s, 400)
        s, j = c.call("POST", "/api/account/password", {"old_password": "oldpass12", "new_password": "newpass12"})
        self.assertEqual(s, 200, j)
        c2 = Client(self.url)
        s, j = c2.call("POST", "/api/login", {"username": "v03user", "password": "oldpass12"})
        self.assertEqual(s, 401)
        s, j = c2.call("POST", "/api/login", {"username": "v03user", "password": "newpass12"})
        self.assertEqual(s, 200, j)

        # 管理员改用户显示名
        s, j = self.cl.call("POST", f"/api/admin/users/{uid}/edit", {"display_name": "改名后"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["display_name"], "改名后")

    def test_03_admin_blueprint_edit(self):
        bp_id = self._upload(2)
        s, j = self.cl.call("POST", f"/api/admin/blueprints/{bp_id}/edit", {
            "title": "改过的标题", "author_name": "署名者", "category_path": "X-仙术/子类",
            "kind": "factory", "status": "hidden"})
        self.assertEqual(s, 200, j)
        bp = j["blueprint"]
        self.assertEqual(bp["title"], "改过的标题")
        self.assertEqual(bp["author_name"], "署名者")
        self.assertEqual(bp["status"], "hidden")
        anon = Client(self.url)
        s, j = anon.call("GET", f"/api/blueprints/{bp_id}")
        self.assertEqual(s, 404)  # 下架后普通看不到；管理员自己仍能看
        s, j = self.cl.call("GET", f"/api/blueprints/{bp_id}")
        self.assertEqual(s, 200)

    def test_04_author_extraction(self):
        self.assertEqual(extract_author_names("作者：黑雾饲养员 修改：TTenYX"), ["黑雾饲养员"])
        self.assertEqual(extract_author_names("作者：MQX、TTenYX"), ["MQX", "TTenYX"])
        self.assertEqual(extract_author_names("作者b站id：晨隐_"), ["晨隐_"])
        self.assertEqual(extract_author_names("作者：www 这蓝图真不错 建议横着放"), [])
        self.assertNotIn("贴吧", extract_author_names("作者：我的小马叫丁真（b站、贴吧均同名）"))
        self.assertNotIn("版权属于原作者", extract_author_names("原作者未知，版权属于原作者，请横着放"))

    def test_05_login_remembered_by_cookie(self):
        from dspm.desktop.api import ApiClient

        with tempfile.TemporaryDirectory() as td:
            cookie = str(Path(td) / "cookies.txt")
            a = ApiClient(self.url, cookie_path=cookie)
            a.login("admin", "adminpass")
            b = ApiClient(self.url, cookie_path=cookie)
            self.assertEqual(b.me()["user"]["username"], "admin")
            b.logout()
            c = ApiClient(self.url, cookie_path=cookie)
            self.assertIsNone(c.me().get("user"))

    def test_06_migration_undo(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game = base / "game"
            (game / "Configs").mkdir(parents=True)
            (game / "DSPGAME.exe").write_bytes(b"MZ")
            old = base / "old"
            odata = old / "Dyson Sphere Program"
            (odata / "Blueprint").mkdir(parents=True)
            (odata / "Blueprint" / "a.txt").write_text("BLUEPRINT:a")
            (odata / "Save").mkdir()
            (odata / "Save" / "s.sav").write_bytes(b"save")
            (game / "Configs" / "path.txt").write_text(str(old), encoding="utf-8")
            new = base / "new"
            old_text = paths.read_path_txt(game) or ""
            report = migrate.migrate_blueprint_dir(
                game, new, documents_root=base / "defaultdocs", ignore_running_game=True)
            self.assertEqual(Path(old_text), old)
            migrate.save_undo_record(base / "data_dir", report, old_path_text=old_text)
            self.assertTrue(migrate.load_undo_record(base / "data_dir"))
            res = migrate.undo_last_migration(game, base / "data_dir", ignore_running_game=True)
            self.assertEqual(Path(paths.read_path_txt(game)).resolve(), old.resolve())
            self.assertEqual(Path(res["restored_docs_root"]).resolve(), old.resolve())
            self.assertIsNone(migrate.load_undo_record(base / "data_dir"))
            self.assertTrue((new / "Dyson Sphere Program" / "Blueprint").is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
