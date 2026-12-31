"""只有可用蓝图才能结算，首次购买和订阅应同时成功或回滚。"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from dspm import economy, server
from tests.original_samples import original_sample


class PurchaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(Path(tmp.name), local_enabled=False, auto_sync=False)
        self.db = self.app.store
        self.owner = self.db.create_user("author", "unused", "作者")
        self.uid = self.db.create_user("reader", "unused", "读者")
        fp, self.data = original_sample()
        self.src = self.app.upload_dir / f"{fp}.txt"
        self.bid = self.db.insert_blueprint({"fingerprint": fp, "size_bytes": len(self.data), "price": 3,
                                             "author_id": self.owner})
        self.req = {"user": self.db.get_user(self.uid), "body": {"on": True}}

    def test_same_size_corruption_does_not_charge_or_deliver(self):
        self.db.add_points(self.uid, 10)
        self.src.write_bytes(self.data[:15] + b"!" + self.data[16:])
        for func in (server.api_download, server.api_subscribe):
            with self.assertRaises(server.ApiError):
                func(self.app, self.req, str(self.bid))
        self.assertNotIn("_raw_file", self.req)
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))

    def test_upload_never_overwrites_conflicting_original_or_named_tmp(self):
        author = self.db.get_user(self.owner)
        author["can_upload"] = 1
        req = {"user": author, "body": {"category": "工厂", "text": self.data.decode("utf-8")}}
        with self.db.conn() as db:
            db.execute("DELETE FROM blueprints WHERE id=?", (self.bid,))
        self.src.write_bytes(b"existing")
        tmp = self.src.with_name(self.src.name + ".tmp")
        tmp.write_bytes(b"unrelated")
        with self.assertRaises(server.ApiError):
            server.api_upload(self.app, req)
        self.assertEqual(self.src.read_bytes(), b"existing")
        self.assertEqual(tmp.read_bytes(), b"unrelated")
        self.assertIsNone(self.db.find_by_fingerprint(self.src.stem))
        self.src.write_bytes(self.data)
        server.api_upload(self.app, req)
        self.assertEqual(tmp.read_bytes(), b"unrelated")

    def test_missing_file_or_hidden_does_not_charge(self):
        self.db.add_points(self.uid, 10)
        for func in (server.api_download, server.api_subscribe):
            with self.assertRaises(server.ApiError):
                func(self.app, self.req, str(self.bid))
        self.src.write_bytes(self.data)
        self.db.update_blueprint(self.bid, status="hidden")
        with self.assertRaises(server.ApiError):
            server.api_subscribe(self.app, self.req, str(self.bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertEqual(self.db.get_wallet(self.owner)["points"], 0)
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))

    def test_hidden_during_download_is_not_charged_or_delivered(self):
        self.db.add_points(self.uid, 10)
        self.src.write_bytes(self.data)
        read = server._read_original

        def read_then_hide(app, bp):
            data = read(app, bp)
            self.db.update_blueprint(bp["id"], status="hidden")
            return data

        with patch.object(server, "_read_original", read_then_hide):
            with self.assertRaises(server.ApiError) as err:
                server.api_download(self.app, self.req, str(self.bid))
        self.assertEqual(err.exception.status, 404)
        self.assertNotIn("_raw_file", self.req)
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertEqual(self.db.get_wallet(self.owner)["points"], 0)

    def test_insufficient_points_rolls_back_subscription(self):
        self.src.write_bytes(self.data)
        with self.assertRaises(server.ApiError) as err:
            server.api_subscribe(self.app, self.req, str(self.bid))
        self.assertEqual(err.exception.status, 402)
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))

    def test_failed_experience_update_rolls_back_purchase_and_subscription(self):
        self.db.add_points(self.uid, 10)
        self.src.write_bytes(self.data)
        with patch.object(economy, "author_experience", side_effect=RuntimeError("模拟经验更新失败")):
            with self.assertRaises(RuntimeError):
                server.api_subscribe(self.app, self.req, str(self.bid))
        self.assertFalse(self.db.is_subscribed(self.uid, self.bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        self.assertEqual(self.db.get_wallet(self.owner)["points"], 0)
        with self.db.conn() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM blueprint_purchases").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM point_logs").fetchone()[0], 1)
        server.api_subscribe(self.app, self.req, str(self.bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 7)
        self.assertEqual(self.db.get_wallet(self.owner)["points"], 3)
        self.assertEqual(self.db.get_wallet(self.owner)["author_exp"], economy.author_experience(1, {}))

    def test_failed_experience_update_rolls_back_rating_and_cancellation(self):
        self.db.rate(self.uid, self.bid, 4)
        with patch.object(economy, "author_experience", side_effect=RuntimeError("模拟经验更新失败")):
            with self.assertRaises(RuntimeError):
                self.db.rate(self.uid, self.bid, 5)
            with self.assertRaises(RuntimeError):
                self.db.clear_rating(self.uid, self.bid)
        self.assertEqual(self.db.get_blueprint(self.bid, self.uid)["my_rating"], 4)
        self.assertEqual(self.db.get_wallet(self.owner)["author_exp"], economy.author_experience(0, {4: 1}))

    def test_concurrent_purchase_and_subscription_charge_once(self):
        self.db.add_points(self.uid, 10)
        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = [pool.submit(self.db.use_blueprint, self.uid, self.bid) for _ in range(3)]
            pending.append(pool.submit(self.db.set_subscription, self.uid, self.bid, True, charge=True))
            for future in pending:
                future.result()
        self.assertTrue(self.db.is_subscribed(self.uid, self.bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 7)
        self.assertEqual(self.db.get_wallet(self.owner)["points"], 3)
