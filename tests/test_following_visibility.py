"""关注可见性按账号和服务器保存。仅使用临时库和回环服务。"""

import tempfile
import threading
import unittest
from pathlib import Path

from dspm import auth, server
from dspm.desktop.api import ApiClient, ApiError
from dspm.store import Store


class FollowingVisibilityTest(unittest.TestCase):
    def service(self, remote):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        db = Store(data / "dspm.db")
        password = auth.hash_password("temporary")
        a = db.create_user("reader", password, "读者", role="admin")
        b = db.create_user("artist", password, "作者")
        db.follow(a, b, True)
        db.follow(b, a, True)
        key = "" if remote else auth.new_token()
        srv = server.create_server(data, port=0, remote=remote, desktop_token=key, auto_sync=False)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(srv.shutdown)

        def client(name):
            api = ApiClient(f"http://127.0.0.1:{srv.server_port}", remote=remote, desktop_token=key)
            self.addCleanup(api.close)
            api.login(name, "temporary")
            return api

        return db, client("reader"), client("artist")

    def test_hiding_filters_both_directions_without_unfollowing(self):
        db, reader, artist = self.service(True)
        _, local, _ = self.service(False)
        path = "/api/users/1/following"
        setting = "/api/me/following-visibility"
        self.assertEqual(artist.get(path)["users"][0]["id"], 2)
        reader.post(setting, {"hidden": True, "expected_user_id": 1})
        self.assertEqual(reader.get(path), {"hidden": True, "users": []})
        self.assertEqual(artist.get(path), {"users": []})
        self.assertEqual(artist.get("/api/users/2/followers")["users"], [])
        self.assertEqual(artist.get("/api/users/2")["stats"]["followers"], 0)
        self.assertEqual(artist.get("/api/users/2/following")["users"][0]["id"], 1)
        self.assertTrue(db.is_following(1, 2))
        self.assertEqual(Store(db.db_path).following_view(1), (True, []))
        self.assertFalse(local.get(path)["hidden"])
        with self.assertRaises(ApiError) as stale:
            artist.post(setting, {"hidden": False, "expected_user_id": 1})
        self.assertEqual(stale.exception.status, 409)
        with self.assertRaises(ApiError) as forged:
            artist.post(setting, {"hidden": False, "user_id": 1})
        self.assertEqual(forged.exception.status, 400)
        with self.assertRaises(ApiError) as malformed:
            reader.post(setting, {"hidden": "false"})
        self.assertEqual(malformed.exception.status, 400)
        self.assertEqual(reader.get(path), {"hidden": True, "users": []})
        reader.post(setting, {"hidden": False, "expected_user_id": 1})
        self.assertFalse(reader.get(path)["hidden"])
        self.assertEqual(artist.get(path)["users"][0]["id"], 2)
        self.assertEqual(artist.get("/api/users/2/followers")["users"][0]["id"], 1)
