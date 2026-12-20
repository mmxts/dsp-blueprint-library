"""本机接口的端到端：首次 setup、订阅落盘、本地设置、迁移接口。"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.test_api import Client  # noqa: E402
from dspm import auth  # noqa: E402
from dspm.config import load_local_config, save_local_config  # noqa: E402
from dspm.server import create_server  # noqa: E402
from dspm.store import Store  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "blueprint1.txt"


class LocalApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.data = base / "data"
        self.game = base / "game"
        (self.game / "Configs").mkdir(parents=True)
        (self.game / "DSPGAME.exe").write_bytes(b"MZ")
        self.docs = base / "docs"
        self.data_root = self.docs / "Dyson Sphere Program"
        (self.data_root / "Blueprint").mkdir(parents=True)
        (self.data_root / "Save").mkdir()
        (self.data_root / "Save" / "a.sav").write_bytes(b"save")
        (self.game / "Configs" / "path.txt").write_text(str(self.docs), encoding="utf-8")
        save_local_config(self.data, {"game_dir": str(self.game)})
        self.store = Store(self.data / "dspm.db")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _start(self):
        self.srv = create_server(self.data, host="127.0.0.1", port=0, auto_sync=False)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def test_setup_first_admin_then_flow(self):
        self._start()
        c = Client(self.base)
        s, j = c.call("GET", "/api/me")
        self.assertTrue(j["needs_setup"])
        s, j = c.call("POST", "/api/setup", {"username": "boss", "password": "secret1"})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["user"]["role"], "admin")
        s, j = c.call("GET", "/api/me")
        self.assertEqual(j["user"]["username"], "boss")
        self.assertFalse(j.get("needs_setup"))

        c2 = Client(self.base)
        s, j = c2.call("POST", "/api/setup", {"username": "boss2", "password": "secret1"})
        self.assertEqual(s, 400)

        # 管理员生成上传邀请码 → 另一个用户自由注册后填码拿到上传资格
        s, j = c.call("POST", "/api/admin/invites", {"note": "朋友"})
        code = j["code"]
        u = Client(self.base)
        s, j = u.call("POST", "/api/register", {
            "username": "friend", "display_name": "朋友", "password": "secret2"})
        self.assertEqual(s, 200, j)
        s, j = u.call("POST", "/api/checkin", {})
        self.assertEqual(s, 200, j)
        self.assertFalse(j["user"]["can_upload"])
        s, j = u.call("POST", "/api/upload-invite", {"code": code})
        self.assertEqual(s, 200, j)
        self.assertTrue(j["user"]["can_upload"])

        # 上传 + 订阅 → 同步到 path.txt 指定的目录
        text = FIXTURE.read_text(encoding="utf-8")
        s, j = c.call("POST", "/api/blueprints", {"text": text, "title": "测试图"})
        self.assertEqual(s, 200, j)
        bid = j["blueprint"]["id"]
        s, j = u.call("POST", f"/api/blueprints/{bid}/subscribe", {})
        self.assertEqual(s, 200, j)
        self.assertNotIn("sync_error", j)
        self.assertEqual(len(j["sync"]["installed"]), 1)
        files = list((self.data_root / "Blueprint" / "订阅").glob("*.txt"))
        self.assertEqual(len(files), 1)

        # 看本地状态：来源是 path.txt，游戏目录是假的这个
        s, st = u.call("GET", "/api/local/status")
        self.assertEqual(st["location"]["source"], "path.txt")
        self.assertTrue(st["location"]["exists"])
        self.assertEqual(len(st["items"]), 1)

        # 改成不存在的目录 → 400
        s, j = u.call("POST", "/api/local/settings", {"manual_blueprint_dir": str(Path(self.tmp.name) / "nope")})
        self.assertEqual(s, 400)

        # 迁移接口
        new_home = Path(self.tmp.name) / "新家"
        s, rep = u.call("POST", "/api/local/migrate",
                        {"new_docs_root": str(new_home), "ignore_running_game": True})
        self.assertEqual(s, 200, rep)
        self.assertEqual(Path(rep["new_blueprint_dir"]), new_home / "Dyson Sphere Program" / "Blueprint")
        self.assertTrue((new_home / "Dyson Sphere Program" / "Save" / "a.sav").is_file())
        self.assertEqual((self.game / "Configs" / "path.txt").read_text(encoding="utf-8"), str(new_home))
        self.assertTrue(Path(rep["path_backup"]).exists())
        self.assertTrue((self.data_root / "Blueprint").is_dir())  # 旧的留着

        s, st = u.call("GET", "/api/local/status")
        self.assertEqual(Path(st["location"]["blueprint_dir"]),
                         new_home / "Dyson Sphere Program" / "Blueprint")
        self.assertEqual(st["location"]["source"], "path.txt")
        # 迁移后订阅文件在新目录里
        self.assertTrue(list((new_home / "Dyson Sphere Program" / "Blueprint" / "订阅").glob("*.txt")))

        # 设成手动蓝图目录 + 存下来
        manual = Path(self.tmp.name) / "手动蓝图"
        manual.mkdir()
        s, j = u.call("POST", "/api/local/settings", {"manual_blueprint_dir": str(manual)})
        self.assertEqual(s, 200)
        self.assertEqual(load_local_config(self.data)["manual_blueprint_dir"], str(manual))
        s, st = u.call("GET", "/api/local/status")
        self.assertEqual(st["location"]["source"], "manual")
        self.assertEqual(Path(st["location"]["blueprint_dir"]), manual.resolve())

    def test_local_endpoints_need_login_for_sync(self):
        self._start()
        c = Client(self.base)
        s, j = c.call("POST", "/api/local/sync", {})
        self.assertEqual(s, 401)
        s, j = c.call("POST", "/api/local/migrate", {"new_docs_root": "x"})
        self.assertEqual(s, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
