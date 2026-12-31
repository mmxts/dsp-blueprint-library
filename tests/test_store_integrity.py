"""在临时库中复核旧版账号、积分入账和反馈状态的一致性。"""

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dspm import authors, economy, permissions, personal
from dspm.store import Store, StoreError


class StoreIntegrityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "dspm.db"
        self.db = Store(self.path)
        self.owner = self.db.create_user("owner", "old", "作者")
        self.reader = self.db.create_user("reader", "unused", "读者")
        self.bid = self.db.insert_blueprint({"fingerprint": "A", "author_id": self.owner,
                                             "author_name": "作者", "price": 20})

    def test_pre_author_accounts_are_not_unclaimed_placeholders(self):
        admin = self.db.create_user("admin", "unused", "管理员", role="admin")
        self.db.set_setting("formal_release_at", "1")
        with self.db.conn() as c:
            c.execute("ALTER TABLE users DROP COLUMN level")
            c.execute("ALTER TABLE users DROP COLUMN is_author")
        upgraded = Store(self.path)
        self.assertEqual(authors.expire_unclaimed_authors(upgraded)["ids"], [])
        self.assertEqual(upgraded.get_user(admin)["level"], 1)
        self.assertFalse(upgraded.get_user(self.reader)["is_author"])
        self.assertFalse(upgraded.get_user(self.reader)["can_upload"])
        self.assertEqual(upgraded.get_blueprint(self.bid)["author_id"], self.owner)

    def test_blocking_a_speaker_is_account_activity(self):
        from dspm import discussion

        self.db.update_user(self.owner, is_author=1)
        self.db.set_setting("formal_release_at", "1")
        discussion.set_block(self.db, self.owner, self.reader, True)
        self.assertEqual(authors.expire_unclaimed_authors(self.db)["ids"], [])
        self.assertIsNotNone(self.db.get_user(self.owner))

    def test_expiry_leaves_admin_activity_and_unbound_names_alone(self):
        admin = self.db.create_user("staff", "unused", "管理员", level=2, is_author=1)
        paid = self.db.create_user("paid", "unused", "有余额", is_author=1)
        self.db.add_points(paid, 10)
        self.db.update_user(self.owner, is_author=1)
        self.db.update_user(self.reader, is_author=1)
        personal.favorite(self.db, self.reader, self.bid, True)
        other = self.db.insert_blueprint({"fingerprint": "B", "author_name": "作者"})
        self.db.follow(self.reader, self.owner, True)
        self.db.set_setting("formal_release_at", "0")
        self.assertFalse(authors.expire_unclaimed_authors(self.db)["ids"])
        self.db.set_setting("formal_release_at", "1")
        self.assertEqual(authors.expire_unclaimed_authors(self.db)["ids"], [self.owner])
        self.assertTrue(permissions.is_admin(self.db.get_user(admin)))
        self.assertEqual(self.db.get_wallet(paid)["points"], 10)
        self.assertTrue(personal.detail_state(self.db, self.reader, self.bid)["favorited"])
        self.assertEqual(self.db.get_blueprint(self.bid)["author_name"], "佚名")
        self.assertEqual(self.db.get_blueprint(other)["author_name"], "作者")
        self.assertEqual(self.db.follow_counts(self.reader)["following"], 0)

    def test_login_and_password_change_recheck_credentials_before_commit(self):
        self.db.create_session(self.owner, "original", login=True)
        self.db.set_password_hash(self.owner, "new", keep_token="", expected_password_hash="old")
        with self.assertRaises(StoreError):
            self.db.create_session(self.owner, "stale", login=True, expected_password_hash="old")
        with self.assertRaises(StoreError):
            self.db.set_password_hash(self.owner, "stale", profile={"display_name": "旧名"},
                                      expected_password_hash="old")
        self.assertIsNone(self.db.get_user_by_session("original"))
        self.assertIsNone(self.db.get_user_by_session("stale"))
        self.assertIsNone(self.db.get_setting("active_user_id"))
        user = self.db.get_user(self.owner)
        self.assertEqual((user["password_hash"], user["display_name"]), ("new", "作者"))

    def test_login_claim_and_sync_switch_roll_back_together(self):
        self.db.create_session(self.reader, "local", login=True)
        self.db.update_user(self.owner, is_author=1)
        with self.db.conn() as c:
            c.execute("CREATE TRIGGER fail_switch BEFORE UPDATE ON settings"
                      " BEGIN SELECT RAISE(ABORT, '切换失败'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.create_session(self.owner, "failed", login=True)
        self.assertIsNone(self.db.get_user_by_session("failed"))
        self.assertIsNone(self.db.get_user(self.owner)["claimed_at"])
        self.db.create_session(self.owner, "remote", login=True, activate=False)
        self.assertTrue(self.db.get_user_by_session("remote")["claimed_at"])
        self.assertEqual(self.db.active_sync_user_id(), self.reader)

    def test_guest_login_cannot_take_over_active_local_sync(self):
        self.db.create_session(self.reader, "local", login=True)
        self.db.update_user(self.owner, level=6)
        self.db.create_session(self.owner, "guest", login=True, activate=True)
        self.assertEqual(self.db.active_sync_user_id(), self.reader)
        with self.db.conn() as c:
            row = c.execute("SELECT can_sync FROM sessions WHERE token='guest'").fetchone()
            self.assertEqual(row[0], 0)

    def test_remote_login_does_not_reactivate_expired_local_sync(self):
        self.db.create_session(self.reader, "old-local", ttl=-1)
        self.db.set_setting("active_user_id", str(self.reader))
        self.db.create_session(self.reader, "remote", login=True, activate=False)
        self.assertIsNone(self.db.active_sync_user_id())

    def test_old_and_remote_sessions_cannot_extend_local_sync(self):
        self.db.create_session(self.reader, "legacy", login=True)
        with self.db.conn() as c:
            c.execute("ALTER TABLE sessions DROP COLUMN can_sync")
        upgraded = Store(self.path)
        self.assertIsNotNone(upgraded.get_user_by_session("legacy"))
        self.assertIsNone(upgraded.active_sync_user_id())
        upgraded.create_session(self.reader, "remote", login=True, activate=False)
        self.assertIsNone(upgraded.active_sync_user_id())
        upgraded.create_session(self.reader, "local", login=True)
        self.assertEqual(upgraded.active_sync_user_id(), self.reader)
        upgraded.delete_session("local")
        self.assertIsNotNone(upgraded.get_user_by_session("remote"))
        self.assertIsNone(upgraded.active_sync_user_id())
        self.assertIsNone(upgraded.get_setting("active_user_id"))

    def test_role_follows_level_without_leaving_implicit_upload_rights(self):
        self.db.create_invite("UPLOAD", self.owner)
        self.db.update_user(self.reader, level=2)
        self.assertEqual(self.db.get_user(self.reader)["role"], "admin")
        with self.assertRaises(StoreError):
            self.db.claim_upload_invite(self.reader, "UPLOAD")
        upgraded = Store(self.path)
        upgraded.update_user(self.reader, level=5)
        user = upgraded.get_user(self.reader)
        self.assertEqual(user["role"], "member")
        self.assertFalse(user["can_upload"])
        upgraded.claim_upload_invite(self.reader, "UPLOAD")
        self.assertTrue(upgraded.get_user(self.reader)["can_upload"])
        upgraded.create_session(self.owner, "active", login=True)
        upgraded.update_user(self.owner, level=6)
        self.assertIsNone(upgraded.active_sync_user_id())
        self.assertFalse(permissions.can_edit_blueprint(
            upgraded.get_user(self.owner), upgraded.get_blueprint(self.bid)))

    def test_bad_legacy_rate_does_not_prevent_opening_or_overwrite_original(self):
        with self.db.conn() as c:
            c.execute("UPDATE blueprints SET final_product='铁块', per_minute='未记录'")
        upgraded = Store(self.path)
        bp = upgraded.get_blueprint(self.bid)
        self.assertIsNone(bp["outputs"][0]["per_minute"])
        self.assertEqual(upgraded.list_blueprints(product="铁块")["total"], 1)
        with upgraded.conn() as c:
            self.assertEqual(c.execute("SELECT per_minute FROM blueprints").fetchone()[0], "未记录")

    def test_invalid_credit_rolls_back_purchase_and_checkin(self):
        limit = 2**63 - 1
        self.db.add_points(self.owner, limit)
        self.db.add_points(self.reader, 25)
        with self.assertRaises(StoreError):
            self.db.checkin(self.owner)
        with self.assertRaises(StoreError):
            self.db.add_points(self.owner, 1)
        with self.assertRaises(StoreError):
            self.db.add_points(999, 3)
        with self.assertRaises(StoreError):
            self.db.set_subscription(self.reader, self.bid, True, charge=True)
        self.assertFalse(self.db.get_wallet(self.owner)["checked_in_today"])
        self.assertEqual(self.db.get_wallet(self.owner)["points"], limit)
        self.assertEqual(self.db.get_wallet(self.reader)["points"], 25)
        self.assertFalse(self.db.is_subscribed(self.reader, self.bid))
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM blueprint_purchases").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM point_logs").fetchone()[0], 2)
        self.db.add_points(self.owner, -limit)
        self.db.use_blueprint(self.reader, self.bid)
        self.assertEqual(self.db.get_wallet(self.owner)["author_points"], 19)
        self.assertEqual(self.db.get_wallet(self.reader)["points"], 5)

    def test_dangling_author_cannot_receive_a_payment(self):
        bid = self.db.insert_blueprint({"fingerprint": "legacy", "author_id": 999, "price": 1})
        self.db.add_points(self.reader, 10)
        with self.assertRaises(StoreError):
            self.db.use_blueprint(self.reader, bid)
        self.assertEqual(self.db.get_wallet(self.reader)["points"], 10)
        with self.db.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM point_logs").fetchone()[0], 1)

    def test_bad_shop_price_rolls_back_and_legacy_equipment_is_readable(self):
        self.db.ensure_shop_items()
        self.db.add_points(self.reader, 50)
        with self.db.conn() as c:
            c.execute("UPDATE shop_items SET price=-1 WHERE code='title_fisher'")
        with self.assertRaises(StoreError):
            self.db.buy_shop_item(self.reader, "title_fisher")
        self.assertEqual(self.db.get_wallet(self.reader)["points"], 50)
        with self.db.conn() as c:
            c.execute("UPDATE shop_items SET price=30 WHERE code='title_fisher'")
        self.assertEqual(self.db.buy_shop_item(self.reader, "title_fisher")["points"], 20)
        self.db.update_user(self.reader, equipped="[]")
        self.assertEqual(self.db.equip_item(self.reader, "title_fisher"), {"title": "title_fisher"})

    def test_transfer_recalculates_both_authors_or_neither(self):
        self.db.rate(self.reader, self.bid, 5)
        self.db.set_subscription(self.reader, self.bid, True)
        with patch.object(economy, "author_experience", side_effect=[0, RuntimeError("更新失败")]):
            with self.assertRaises(RuntimeError):
                self.db.update_blueprint(self.bid, author_id=self.reader)
        self.assertEqual(self.db.get_blueprint(self.bid)["author_id"], self.owner)
        self.assertEqual(self.db.get_wallet(self.owner)["author_exp"], 75)
        self.db.update_blueprint(self.bid, author_id=self.reader)
        self.assertEqual(self.db.get_wallet(self.owner)["author_exp"], 0)
        self.assertEqual(self.db.get_wallet(self.reader)["author_exp"], 75)

    def test_hidden_blueprints_refuse_rating_clear_and_reports(self):
        self.db.rate(self.reader, self.bid, 4)
        self.db.update_blueprint(self.bid, status="hidden")
        with self.assertRaises(StoreError):
            self.db.rate(self.reader, self.bid, 1)
        with self.assertRaises(StoreError):
            self.db.clear_rating(self.reader, self.bid)
        with self.assertRaises(StoreError):
            self.db.create_report(self.db.get_user(self.reader), self.bid, "建议")
        self.assertEqual(self.db.get_blueprint(self.bid, self.reader)["my_rating"], 4)
        self.assertEqual(self.db.profile_stats(self.owner)["rating_count"], 0)
        self.assertEqual(self.db.list_reports(), [])

    def test_completed_report_cannot_be_reopened_and_retries_share_one_case(self):
        owner = self.db.get_user(self.owner)
        reader = self.db.get_user(self.reader)
        rid = self.db.create_report(reader, self.bid, "内容有误")["id"]
        self.db.close_report(rid, self.owner)
        with self.assertRaises(StoreError):
            self.db.create_arbitration(rid, owner)
        self.assertEqual(self.db.get_report(rid)["status"], "resolved")
        rid = self.db.create_report(reader, self.bid, "补充说明")["id"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            cases = list(pool.map(lambda _: self.db.create_arbitration(rid, owner), range(3)))
        cid = cases[0]["id"]
        self.assertEqual([x["id"] for x in cases], [cid] * 3)
        self.assertEqual(len(self.db.list_arbitration_cases()), 1)
        voter = self.db.create_user("judge", "unused", "判官", level=3)
        stale = self.db.get_user(voter)
        self.db.update_user(voter, level=5)
        self.assertEqual(self.db.vote_arbitration(cid, stale, -1)["ok_weight"], 1)
        self.assertEqual(self.db.admin_close_arbitration(cid)["result"], "ok")
        with self.assertRaises(StoreError):
            self.db.vote_arbitration(cid, stale, 1)
        self.assertEqual(self.db.get_report(rid)["status"], "dismissed")

    def test_simultaneous_deadline_checks_settle_only_once(self):
        rid = self.db.create_report(self.db.get_user(self.reader), self.bid, "补充说明")["id"]
        cid = self.db.create_arbitration(rid, self.db.get_user(self.owner))["id"]
        with self.db.conn() as c:
            c.execute("UPDATE arbitration_cases SET deadline_at=1 WHERE id=?", (cid,))
        with ThreadPoolExecutor(max_workers=3) as pool:
            counts = list(pool.map(lambda _: self.db.settle_due_arbitrations(), range(3)))
        self.assertEqual(sum(counts), 1)
        self.assertEqual(self.db.get_arbitration_case(cid)["result"], "void")
        self.assertEqual(self.db.get_report(rid)["status"], "arbitration_void")

    def test_public_lists_skip_credentials_and_badge_requires_bound_id(self):
        self.db.set_sponsor(self.owner, True)
        self.db.follow(self.reader, self.owner)
        other = self.db.insert_blueprint({"fingerprint": "B", "author_name": "作者"})
        self.assertTrue(self.db.get_blueprint(self.bid)["author_sponsor_active"])
        self.assertFalse(self.db.get_blueprint(other)["author_sponsor_active"])
        for rows in (self.db.list_sponsors(), self.db.list_followers(self.owner),
                     self.db.list_following(self.reader)):
            self.assertEqual(len(rows), 1)
            self.assertNotIn("password_hash", rows[0])
            self.assertNotIn("points", rows[0])
