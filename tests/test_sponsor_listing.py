"""赞助名单隐私设置按本人隔离，公开搜索、计数和迁移保持一致。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from dspm import server
from dspm.store import Store


class SponsorListingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Store(Path(temp.name) / "library.db")
        self.app = SimpleNamespace(store=self.db)
        self.uid = self.db.create_user("private_pilot", "unused", "星河领航员")
        self.user = self.db.set_sponsor(self.uid, True)

    def listing(self, query=""):
        return server.api_sponsors(self.app, {"user": None, "args": {"q": [query]}})

    def change(self, listed):
        result = server.api_sponsor_listing(self.app, {"user": self.user, "body": {"listed": listed}})
        self.assertIs(result["listed"], listed)

    def test_search_and_total_exclude_hidden_sponsor_but_keep_honors(self):
        other = self.db.create_user("visible", "unused", "公开用户")
        self.db.set_sponsor(other, True)
        self.db.add_points(self.uid, 50)
        wallet = self.db.get_wallet(self.uid)
        self.assertTrue(wallet["sponsor_listed"])
        self.assertEqual(self.listing()["total"], 2)
        self.change(False)
        self.change(False)
        for query in ("private_pilot", "星河", "PRIVATE", "领航员"):
            self.assertEqual(self.listing(query), {"sponsors": [], "total": 0})
        for query in ("", "%", "_"):
            response = self.listing(query)
            self.assertEqual(response["total"], 1)
            self.assertEqual([u["id"] for u in response["sponsors"]], [other])
            self.assertNotIn("sponsor_listed", response["sponsors"][0])
        self.assertEqual(self.db.get_wallet(self.uid), dict(wallet, sponsor_listed=False))
        profile = server.api_user_profile(self.app, {"user": None}, str(self.uid))["user"]
        self.assertTrue(profile["sponsor_active"])
        self.assertNotIn("sponsor_listed", profile)
        self.change(True)
        self.assertEqual(self.listing("星河")["sponsors"][0]["id"], self.uid)

    def test_only_current_sponsor_can_change_own_listing(self):
        member = self.db.create_user("member", "unused", "普通人")
        admin = self.db.create_user("admin", "unused", "管理员", role="admin")
        for user, body, status in (
            (None, {"listed": False}, 401),
            (self.db.get_user(member), {"listed": False}, 403),
            (self.db.get_user(admin), {"user_id": self.uid, "listed": False}, 400),
            (self.user, {"expected_user_id": member, "listed": False}, 409),
            (self.user, {"id": member, "listed": False}, 400),
            (self.user, {"listed": "false"}, 400),
            (self.user, {"listed": 1}, 400),
            (self.user, {}, 400),
        ):
            with self.subTest(body=body), self.assertRaises(server.ApiError) as exc:
                server.api_sponsor_listing(self.app, {"user": user, "body": body})
            self.assertEqual(exc.exception.status, status)
        self.assertEqual(self.listing()["total"], 1)
        self.db.update_user(self.uid, level=6)
        with self.assertRaises(server.ApiError):
            self.change(False)  # 登录后权限降级，仍须检查库里的最新状态。
        self.db.update_user(self.uid, level=5)
        self.db.set_sponsor(self.uid, False)
        with self.assertRaises(server.ApiError):
            self.change(False)

    def test_legacy_upgrade_and_reactivation_preserve_preference(self):
        with self.db.conn() as c:
            c.execute("ALTER TABLE users DROP COLUMN sponsor_listed")
        self.app.store = Store(self.db.db_path)
        self.assertEqual(self.listing()["sponsors"][0]["sponsor_since"], self.user["sponsor_since"])
        self.change(False)
        self.app.store = Store(self.db.db_path)
        self.app.store.set_sponsor(self.uid, False)
        self.app.store.set_sponsor(self.uid, True)
        self.assertEqual(self.listing(), {"sponsors": [], "total": 0})
        self.assertFalse(self.app.store.get_wallet(self.uid)["sponsor_listed"])
