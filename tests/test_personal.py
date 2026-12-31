"""收藏和浏览记录的接口回归，用临时 SQLite 库和真实蓝图原件。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm import authors, personal, server
from dspm.backup import create_backup, restore_backup
from dspm.store import Store


class PersonalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = server.App(self.root / "库", local_enabled=False, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.db = self.app.store
        self.author = self.db.get_user(self.db.create_user("owner", "unused", "作者", role="admin"))
        self.reader = self.db.get_user(self.db.create_user("reader", "unused", "读者"))
        self.uid = self.reader["id"]
        self.db.add_points(self.uid, 10)
        fixture = Path(__file__).parent / "fixtures" / "blueprint1.txt"
        self.code = fixture.read_text(encoding="utf-8").strip()
        bp = self.call(server.api_upload, user=self.author, category="工厂", text=self.code, title="Alpha 产线", price=3)
        self.bid = bp["blueprint"]["id"]

    def call(self, handler, *parts, user=None, **body):
        return handler(self.app, {"user": user or self.reader, "body": body}, *parts)

    def listing(self, collection, user=None, **params):
        args = {k: [str(v)] for k, v in params.items()}
        return server.api_personal_list(self.app, {"user": user or self.reader, "args": args}, collection)

    def test_login_required_and_invalid_writes_rejected(self):
        for handler, args in ((server.api_personal_list, ("favorites",)), (server.api_favorite, ()),
                              (server.api_favorites_enabled, ()),
                              (server.api_recording, ()), (server.api_record_visit, ()),
                              (server.api_history_remove, (str(self.bid),)), (server.api_history_clear, ())):
            with self.subTest(handler=handler.__name__):
                with self.assertRaises(server.ApiError) as err:
                    handler(self.app, {"user": None}, *args)
                self.assertEqual(err.exception.status, 401)
        for handler, body in ((server.api_favorite, {"blueprint_id": self.bid, "on": 1}),
                              (server.api_favorites_enabled, {"enabled": "false"}),
                              (server.api_favorite, {"blueprint_id": True, "on": True}),
                              (server.api_record_visit, {"blueprint_id": 2**63}),
                              (server.api_recording, {"enabled": "false"}),
                              (server.api_history_clear, {"confirm": 1})):
            with self.subTest(body=body):
                with self.assertRaises(server.ApiError) as err:
                    self.call(handler, **body)
                self.assertEqual(err.exception.status, 400)

    def test_queued_personal_writes_cannot_move_to_a_different_account(self):
        for handler, args in ((server.api_record_visit, ()), (server.api_favorite, ()),
                              (server.api_recording, ()), (server.api_favorites_enabled, ()),
                              (server.api_history_remove, (str(self.bid),)), (server.api_history_clear, ())):
            with self.subTest(handler=handler.__name__), self.assertRaises(server.ApiError) as err:
                self.call(handler, *args, blueprint_id=self.bid, on=True, enabled=False,
                          confirm=True, expected_user_id=self.author["id"])
            self.assertEqual(err.exception.status, 409)
        self.assertFalse(self.listing("history")["items"])
        self.assertFalse(self.listing("favorites")["items"])
        self.assertTrue(self.listing("history")["history_enabled"])
        self.assertTrue(self.listing("favorites")["favorites_enabled"])

    def test_guest_details_do_not_expose_private_state_or_trigger_recording(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        for user in (None, dict(self.reader, level=6)):
            detail = server.api_blueprint_detail(self.app, {"user": user}, str(self.bid))["blueprint"]
            for key in ("favorited", "favorites_enabled", "history_enabled"):
                self.assertNotIn(key, detail)
        self.assertEqual(self.listing("history")["total"], 0)

    def test_legacy_database_defaults_and_explicit_choices_survive_reopening(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.db.set_setting(f"record_history:{self.uid}", "0")
        with self.db.conn() as c:
            c.execute("DROP TABLE user_favorite_pauses")
        for _ in range(2):
            db = Store(self.db.db_path)
            state = personal.detail_state(db, self.uid, self.bid)
            self.assertTrue(state["favorites_enabled"] and state["favorited"])
            self.assertFalse(state["history_enabled"])
            self.assertFalse(personal.record_visit(db, self.uid, self.bid))
            self.assertTrue(personal.record_visit(db, self.author["id"], self.bid))
            self.assertIsNone(db.get_setting(f"record_history:{self.author['id']}"))
        self.db.set_setting(f"record_history:{self.uid}", "paused")
        self.assertFalse(personal.record_visit(Store(self.db.db_path), self.uid, self.bid))
        self.assertEqual(self.db.get_setting(f"record_history:{self.uid}"), "paused")
        self.call(server.api_recording, enabled=True)
        self.assertTrue(personal.record_visit(Store(self.db.db_path), self.uid, self.bid))

    def test_favorite_pause_keeps_saved_items_and_is_independent_of_history(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.call(server.api_favorites_enabled, enabled=False)
        self.assertFalse(self.listing("favorites")["favorites_enabled"])
        self.assertEqual(self.listing("favorites")["total"], 1)
        self.assertTrue(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        self.assertTrue(self.listing("history")["items"][0]["favorited"])
        self.call(server.api_favorite, blueprint_id=self.bid, on=False)
        with self.assertRaises(server.ApiError) as error:
            self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.assertEqual(error.exception.status, 409)
        self.assertTrue(self.call(server.api_favorite, user=self.author, blueprint_id=self.bid, on=True)["favorited"])
        self.assertFalse(self.listing("favorites")["items"])
        self.call(server.api_favorites_enabled, enabled=True)
        self.call(server.api_recording, enabled=False)
        self.assertTrue(self.call(server.api_favorite, blueprint_id=self.bid, on=True)["favorited"])
        self.assertEqual(self.listing("history")["total"], 1)

    def test_expired_placeholder_preferences_are_removed(self):
        uid = self.db.create_user("unclaimed", "unused", "未认领", is_author=1)
        personal.set_recording(self.db, uid, False)
        personal.set_favorites_enabled(self.db, uid, False)
        self.db.set_setting("formal_release_at", "1")
        self.assertIn(uid, authors.expire_unclaimed_authors(self.db)["ids"])
        self.assertIsNone(self.db.get_setting(f"record_history:{uid}"))
        with self.db.conn() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM user_favorite_pauses WHERE user_id=?", (uid,)).fetchone())

    def test_favorites_are_private_idempotent_and_free(self):
        with patch("dspm.personal.time") as clock:
            for instant in (123, 456):
                clock.time.return_value = instant
                saved = self.call(server.api_favorite, blueprint_id=self.bid, on=True)
                self.assertTrue(saved["favorited"])
        items = self.listing("favorites")["items"]
        self.assertEqual([(x["id"], x["saved_at"]) for x in items], [(self.bid, 123)])
        self.assertFalse(self.listing("favorites", user=self.author, user_id=self.uid)["items"])
        self.call(server.api_favorite, user=self.author, user_id=self.uid, blueprint_id=self.bid, on=False)
        self.call(server.api_recording, enabled=True)
        bp = self.call(server.api_blueprint_detail, str(self.bid))["blueprint"]
        self.assertTrue(bp["favorited"] and bp["history_enabled"])
        self.assertFalse(self.listing("history")["items"])  # 读详情本身不写入历史
        self.call(server.api_record_visit, blueprint_id=self.bid)
        self.assertTrue(self.listing("history")["items"][0]["favorited"])
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertEqual(self.db.get_wallet(self.author["id"])["points"], 0)
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))
        self.assertEqual(self.db.get_blueprint(self.bid)["use_count"], 0)

    def test_hidden_blueprint_can_still_be_removed(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        self.db.update_blueprint(self.bid, status="hidden")
        for collection in ("favorites", "history"):
            self.assertEqual(self.listing(collection)["total"], 0)
        with self.assertRaises(server.ApiError) as err:
            self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.assertEqual(err.exception.status, 404)
        self.assertFalse(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        for _ in range(2):
            self.assertFalse(self.call(server.api_favorite, blueprint_id=self.bid, on=False)["favorited"])
        self.assertEqual(self.call(server.api_history_remove, str(self.bid))["removed"], 1)
        self.db.update_blueprint(self.bid, status="published")
        self.assertFalse(self.listing("favorites")["items"])

    def test_history_default_on_pause_and_delete_are_account_scoped(self):
        for user in (self.author, self.reader):
            state = self.call(server.api_blueprint_detail, str(self.bid), user=user)["blueprint"]
            self.assertTrue(state["history_enabled"] and state["favorites_enabled"])
            self.assertTrue(self.call(server.api_record_visit, user=user, blueprint_id=self.bid)["recorded"])
            self.assertEqual(self.listing("favorites", user=user)["total"], 0)
        self.call(server.api_recording, enabled=False)
        self.assertFalse(self.call(server.api_record_visit, blueprint_id=self.bid)["recorded"])
        self.assertFalse(self.listing("history")["history_enabled"])
        for count in (1, 0):
            self.assertEqual(self.call(server.api_history_remove, str(self.bid))["removed"], count)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        with self.assertRaises(server.ApiError):
            self.call(server.api_history_clear)
        self.assertEqual(self.call(server.api_history_clear, confirm=True)["removed"], 1)
        self.assertEqual(self.listing("history")["total"], 0)
        other = self.listing("history", user=self.author)
        self.assertTrue(other["history_enabled"])
        self.assertEqual(other["items"][0]["id"], self.bid)

    def test_recent_100_distinct_same_second_and_filtered_pages(self):
        ids = [self.bid] + [self.db.insert_blueprint({
            "fingerprint": f"{i:032X}", "title": f"Beta {i}", "author_name": "北极星",
            "kind": "mecha" if i % 2 else "factory"}) for i in range(1, 101)]
        with patch("dspm.personal.time") as clock:
            clock.time.return_value = 123
            self.call(server.api_record_visit, user=self.author, blueprint_id=self.bid)
            for bid in ids:
                self.call(server.api_favorite, blueprint_id=bid, on=True)
            for bid in [*ids, ids[5]]:
                self.call(server.api_record_visit, blueprint_id=bid)
        first = self.listing("history", page_size=999)
        last = self.listing("history", page=99, page_size=50)
        self.assertEqual((first["total"], first["page_size"], last["page"], last["pages"]), (100, 50, 2, 2))
        self.assertEqual([x["id"] for x in first["items"] + last["items"]],
                         [ids[5]] + [bid for bid in reversed(ids[1:]) if bid != ids[5]])
        filtered = self.listing("history", q=" bETA ", kind="mecha", page_size=2)
        self.assertEqual(filtered["total"], 50)
        self.assertEqual([x["id"] for x in filtered["items"]], [ids[5], ids[99]])
        self.assertEqual(self.listing("history", q="北极星", kind="factory")["total"], 50)
        self.assertEqual(self.listing("history", user=self.author)["items"][0]["id"], self.bid)
        self.call(server.api_favorites_enabled, enabled=False)
        self.assertEqual(self.call(server.api_history_clear, confirm=True)["removed"], 100)
        self.assertEqual(self.listing("favorites")["total"], 101)

    def test_zip_keeps_favorites_but_not_history_or_recording_preference(self):
        self.call(server.api_favorite, blueprint_id=self.bid, on=True)
        self.call(server.api_favorites_enabled, enabled=False)
        self.call(server.api_recording, enabled=True)
        self.call(server.api_record_visit, blueprint_id=self.bid)
        self.call(server.api_recording, user=self.author, enabled=False)
        archive, dest = self.root / "蓝图库.zip", self.root / "恢复"
        create_backup(self.app.data_dir, archive)
        restore_backup(archive, dest)
        restored = Store(dest / "dspm.db")
        self.assertEqual(next((dest / "uploads").glob("*.txt")).read_text(encoding="utf-8"), self.code)
        self.assertEqual(personal.detail_state(restored, self.uid, self.bid),
                         {"favorited": True, "history_enabled": False, "favorites_enabled": False})
        self.assertEqual(restored.get_setting(f"record_history:{self.uid}"), "0")
        self.assertFalse(personal.record_visit(restored, self.author["id"], self.bid))
        self.assertTrue(personal.favorite(restored, self.author["id"], self.bid, True))
        new = restored.create_user("new", "unused", "新用户")
        self.assertTrue(personal.record_visit(restored, new, self.bid))
        self.assertFalse(personal.detail_state(restored, new, self.bid)["favorited"])
        self.assertTrue(personal.favorite(restored, new, self.bid, True))
        self.assertEqual(personal.list_personal(restored, self.uid, history=True)["total"], 0)
        self.assertTrue(self.listing("history")["history_enabled"])
        self.assertEqual(self.listing("history")["total"], 1)
