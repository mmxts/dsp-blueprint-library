"""通过临时回环服务器验证云备份，所有账号和库均在测试期间创建。"""

import base64
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm import auth, cloud, server
from dspm.desktop.api import ApiClient, ApiError
from dspm.kinds import upload_path
from dspm.store import Store
from tests.original_samples import original_sample


CLOUD = "/api/me/cloud"


class CloudApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = Store(self.root / "server" / "dspm.db")
        password = auth.hash_password("cloud-test-password")
        self.admin = self.db.create_user("admin", password, "管理员", role="admin")
        self.uid = self.db.create_user("reader", password, "读者")
        self.author = self.db.create_user("author", password, "作者")
        self.srv = server.create_server(self.root / "server", port=0, remote=True)
        self.url = self.start(self.srv)
        self.api = self.login("reader")

    def start(self, srv):
        self.addCleanup(srv.server_close)
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}"

    def login(self, username):
        api = ApiClient(self.url, remote=True)
        self.addCleanup(api.close)
        api.login(username, "cloud-test-password")
        return api

    def post(self, action, **body):
        return self.api.post(CLOUD + "/" + action, {"expected_user_id": self.uid, **body})

    def items(self):
        result = self.api.get(CLOUD)
        self.assertEqual(result["owner_id"], self.uid)
        return result["items"]

    def denied(self, status, method, *args, **kwargs):
        with self.assertRaises(ApiError) as exc:
            method(*args, **kwargs)
        self.assertEqual(exc.exception.status, status, str(exc.exception))
        return exc.exception.message

    def publish(self, kind, price, owner=None):
        fp, data = original_sample(kind)
        path = upload_path(self.srv.app.upload_dir, fp, kind)
        path.write_bytes(data)
        bid = self.db.insert_blueprint({"kind": kind, "fingerprint": fp, "title": "原件" + kind,
                                        "size_bytes": len(data), "price": price,
                                        "author_id": owner or self.author})
        return bid, path

    @staticmethod
    def metadata(kind="factory", reference=True):
        return {"name": "生产线", "kind": kind, "fingerprint": original_sample(kind)[0],
                "reference_only": reference}

    def test_private_round_trip_replay_account_isolation_and_delete(self):
        meta = self.metadata(reference=False)
        self.assertEqual(self.post("put", **meta), {"status": "need_data"})
        self.assertFalse(self.items())
        data = base64.b64encode(original_sample()[1]).decode()
        self.assertEqual(self.post("put", **meta, data=data)["status"], "saved")
        self.assertEqual(self.post("put", **meta, data=data)["status"], "exists")
        self.assertEqual(self.post("put", **meta)["status"], "exists")
        item, = self.items()
        self.assertFalse(item["reference"])
        self.assertEqual(set(item), {"id", "kind", "fingerprint", "reference", "name"})
        self.assertEqual(self.post("restore", id=item["id"]), {"status": "ok", "data": data})
        self.assertFalse(list(self.srv.app.upload_dir.iterdir()))
        self.assertEqual(self.db.list_blueprints()["total"], 0)

        other = self.login("admin")
        self.assertEqual(other.get(CLOUD + f"?user_id={self.uid}"), {"owner_id": self.admin, "items": []})
        for action in ("restore", "delete"):
            body = {"id": item["id"], "user_id": self.uid, "expected_user_id": self.admin}
            path = CLOUD + "/" + action
            error = self.denied(400, other.post, path, body)
            self.assertEqual(error, self.denied(400, other.post, path, dict(body, id=999999)))
        self.assertEqual(self.items(), [item])
        self.assertTrue(self.post("delete", id=item["id"])["deleted"])
        self.assertFalse(self.items())
        self.denied(400, self.post, "restore", id=item["id"])

    def test_paid_reference_rechecks_entitlement_and_never_recharges(self):
        bid, path = self.publish("factory", 3)
        self.db.add_points(self.uid, 10)
        self.assertEqual(self.post("put", **self.metadata())["status"], "saved")
        item, = self.items()
        self.assertTrue(item["reference"])
        self.assertEqual(self.post("restore", id=item["id"]), {"status": "payment"})
        self.assertFalse(self.db.is_subscribed(self.uid, bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 10)
        subscribe = f"/api/blueprints/{bid}/subscribe"
        self.api.post(subscribe, {"on": True})
        self.api.post(subscribe, {"on": False})
        for _ in range(2):
            result = self.post("restore", id=item["id"])
            self.assertEqual(result["status"], "ok")
            self.assertEqual(base64.b64decode(result["data"]), path.read_bytes())
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 7)
        self.assertTrue(self.db.is_subscribed(self.uid, bid))
        self.post("delete", id=item["id"])
        self.assertTrue(path.exists())
        self.assertTrue(self.db.is_subscribed(self.uid, bid))

    def test_admin_paid_reference_rechecks_role_after_reading(self):
        bid, path = self.publish("factory", 3)
        self.db.update_user(self.uid, level=2)
        self.db.set_subscription(self.uid, bid, True, charge=True)
        self.post("library")
        item, = self.items()
        self.db.set_subscription(self.uid, bid, False)
        result = self.post("restore", id=item["id"])
        self.assertEqual(base64.b64decode(result["data"]), path.read_bytes())
        self.assertTrue(self.db.is_subscribed(self.uid, bid))
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 0)
        self.db.set_subscription(self.uid, bid, False)

        def revoke(*args):
            self.db.update_user(self.uid, level=5)
            return path.read_bytes()

        with patch.object(cloud, "read_original", side_effect=revoke):
            self.assertEqual(self.post("restore", id=item["id"]), {"status": "payment"})
        self.assertFalse(self.db.is_subscribed(self.uid, bid))

    def test_hidden_upload_can_be_backed_up_only_from_owners_local_file(self):
        bid, path = self.publish("factory", 3, self.uid)
        self.post("library")
        old, = self.items()
        self.db.update_blueprint(bid, status="hidden")
        private = self.metadata(reference=False)
        data = base64.b64encode(path.read_bytes()).decode()
        self.assertEqual(self.post("restore", id=old["id"]), {"status": "unavailable"})
        self.assertEqual(self.post("put", **self.metadata()), {"status": "unavailable"})
        self.assertEqual(self.post("put", **private), {"status": "need_data"})
        self.db.update_blueprint(bid, author_id=self.author)
        self.assertEqual(self.post("put", **private, data=data), {"status": "unavailable"})
        self.assertEqual(self.items(), [old])
        with self.db.conn() as db:
            db.execute("UPDATE blueprints SET uploader_id=? WHERE id=?", (self.uid, bid))
        self.assertEqual(self.post("put", **private, data=data), {"status": "saved"})
        item, = self.items()
        self.assertFalse(item["reference"])
        self.assertNotEqual(item["id"], old["id"])
        self.denied(400, self.post, "delete", id=old["id"])
        path.unlink()
        self.assertEqual(self.post("restore", id=item["id"]), {"status": "ok", "data": data})
        self.assertFalse(self.db.is_subscribed(self.uid, bid))

    def test_hidden_third_party_and_ambiguous_or_mistyped_records_never_accept_upload(self):
        bid, _ = self.publish("factory", 0)
        self.db.update_blueprint(bid, status="hidden")
        meta = self.metadata(reference=False)
        self.assertEqual(self.post("put", **meta), {"status": "unavailable"})
        self.db.update_blueprint(bid, author_id=self.uid)
        self.assertEqual(self.post("put", **dict(meta, kind="dyson_sphere")), {"status": "unavailable"})
        self.assertEqual(self.post("put", **meta), {"status": "need_data"})
        self.db.insert_blueprint({"fingerprint": meta["fingerprint"].lower(), "author_id": self.uid})
        self.assertEqual(self.post("put", **meta), {"status": "unavailable"})
        self.assertFalse(self.items())

    def test_library_records_only_own_and_subscribed_items_without_copying_bytes(self):
        own, _ = self.publish("dyson_sphere", 5, self.uid)
        free, path = self.publish("factory", 0)
        self.publish("mecha", 0)
        self.db.set_subscription(self.uid, free, True)
        self.assertEqual(self.post("library")["count"], 2)
        self.post("library")
        items = {item["kind"]: item for item in self.items()}
        self.assertEqual(set(items), {"factory", "dyson_sphere"})
        with self.db.conn() as db:
            rows = db.execute("SELECT blueprint_id, data FROM cloud_items WHERE user_id=?", (self.uid,))
            self.assertEqual({tuple(row) for row in rows}, {(free, None), (own, None)})
        self.db.set_subscription(self.uid, free, False)
        result = self.post("restore", id=items["factory"]["id"])
        self.assertEqual(base64.b64decode(result["data"]), path.read_bytes())
        self.assertTrue(self.db.is_subscribed(self.uid, free))
        self.assertEqual(self.post("restore", id=items["dyson_sphere"]["id"])["status"], "ok")
        self.assertEqual(self.db.get_wallet(self.uid)["points"], 0)

    def test_unavailable_corrupt_or_unpublished_reference_cannot_resubscribe(self):
        meta = self.metadata()
        self.assertEqual(self.post("put", **meta), {"status": "unavailable"})
        self.assertFalse(self.items())
        bid, path = self.publish("factory", 0)
        self.assertEqual(self.post("put", **dict(meta, reference_only=False))["status"], "saved")
        item, = self.items()
        self.assertTrue(item["reference"])
        self.db.update_blueprint(bid, status="hidden")
        self.assertEqual(self.post("restore", id=item["id"]), {"status": "unavailable"})
        self.db.update_blueprint(bid, status="published")
        path.write_bytes(b"x" * path.stat().st_size)
        self.assertEqual(self.post("restore", id=item["id"]), {"status": "unavailable"})
        self.assertFalse(self.db.is_subscribed(self.uid, bid))

    def test_only_remote_authenticated_members_with_matching_session_can_write(self):
        local = server.create_server(self.root / "local", port=0, local_enabled=False, auto_sync=False)
        desktop = ApiClient(self.start(local))
        self.addCleanup(desktop.close)
        desktop.setup_admin("owner", "本地", "cloud-test-password")
        self.denied(404, desktop.get, CLOUD)
        anonymous = ApiClient(self.url, remote=True)
        self.addCleanup(anonymous.close)
        self.denied(401, anonymous.get, CLOUD)
        for action in ("library", "put", "restore", "delete"):
            path = CLOUD + "/" + action
            self.denied(404, desktop.post, path, {})
            self.denied(409, self.api.post, path, {})
            for invalid in (self.admin, str(self.uid), True, None):
                self.denied(409, self.api.post, path, {"expected_user_id": invalid})
        self.db.update_user(self.uid, level=6)
        self.denied(403, self.api.get, CLOUD)
        self.denied(403, self.post, "library")

    def test_invalid_original_version_or_metadata_never_stored(self):
        meta = self.metadata(reference=False)
        original = base64.b64encode(original_sample()[1]).decode()
        for bad in ({"kind": "other"}, {"fingerprint": "A" * 64}, {"name": "\x00"}, {"name": "A" * 101},
                    {"name": "不可见\u200b分隔"}, {"name": "空\u3000格"},
                    {"reference_only": 1}, {"reference_only": True, "data": original},
                    {"data": "broken!"}, {"data": "YWJj"}, {"data": []}, {"data": None},
                    {"data": original, "fingerprint": "A" * 32}, {"data": original, "kind": "dyson_sphere"}):
            with self.subTest(fields=tuple(bad)):
                self.denied(400, self.post, "put", **{**meta, **bad})
        for invalid in (True, -1, 0, 2**63, "1", None):
            self.denied(400, self.post, "restore", id=invalid)
            self.denied(400, self.post, "delete", id=invalid)
        with patch.object(cloud, "MAX_BYTES", len(original_sample()[1]) - 1):
            self.denied(400, self.post, "put", **meta, data=original)
        self.assertFalse(self.items())

    def test_failed_resubscription_rolls_back_and_can_be_retried(self):
        bid, _ = self.publish("factory", 0)
        self.post("put", **self.metadata())
        item, = self.items()
        with self.db.conn() as db:
            db.execute("CREATE TRIGGER fail_restore AFTER INSERT ON subscriptions BEGIN "
                       "SELECT RAISE(ABORT, 'synthetic write failure'); END")
        message = self.denied(503, self.post, "restore", id=item["id"])
        self.assertNotIn("synthetic", message)
        self.assertFalse(self.db.is_subscribed(self.uid, bid))
        self.assertEqual(self.items(), [item])
        with self.db.conn() as db:
            db.execute("DROP TRIGGER fail_restore")
        self.assertEqual(self.post("restore", id=item["id"])["status"], "ok")
        self.assertTrue(self.db.is_subscribed(self.uid, bid))
