"""桌面服务隔离、账户权限和数据校验。测试只使用临时库、回环地址及本地模拟响应。"""

import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from dspm import auth, cli, dysonmod, server, updates
from dspm.desktop.api import ApiClient, ApiError
from tests.original_samples import original_sample


class HttpBoundaryTest(unittest.TestCase):
    def test_desktop_client_uses_memory_only_key_for_api_and_download(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        key = auth.new_token()
        srv = server.create_server(data, port=0, auto_sync=False, desktop_token=key)
        self.addCleanup(srv.server_close)
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_port}"
        cookies = data / "cookies.txt"
        desktop = ApiClient(base, str(cookies), desktop_token=key)
        with self.assertRaises(ApiError) as exc:
            desktop.register("reader", "读者", "temporary")
        self.assertEqual(exc.exception.status, 409)
        self.assertTrue(desktop.me()["needs_setup"])
        desktop.setup_admin("admin", "管理员", "temporary")
        _, sample = original_sample()
        blueprint = desktop.post("/api/blueprints", {"category": "工厂", "text": sample.decode()})["blueprint"]
        path = f"/api/blueprints/{blueprint['id']}/download"
        self.assertEqual(desktop.get_raw(path), sample)
        invite = desktop.post("/api/admin/invites")["code"]
        desktop.delete(f"/api/admin/invites/{invite}")
        other = ApiClient(base, str(cookies))
        for call in (other.me, lambda: other.get_raw(path)):
            with self.assertRaises(ApiError) as exc:
                call()
            self.assertEqual(exc.exception.status, 403)
        self.assertNotIn(key, cookies.read_text())
        log = (data / "logs" / "server.log").read_text()
        self.assertNotIn(key, log)
        self.assertNotIn(invite, log)
        desktop.logout()
        self.assertIsNone(desktop.me()["user"])

    def setUp(self):
        self.handler = server.Handler.__new__(server.Handler)
        self.handler.server = SimpleNamespace(loopback=True, desktop_token="",
                                             server_address=("127.0.0.1", 1234))
        self.handler.client_address = ("127.0.0.1", 5678)
        self.handler.headers = Message()
        self.handler.headers["Host"] = "127.0.0.1:1234"

    def test_request_origin_matches_service_and_port(self):
        h = self.handler
        h._check_api_request("/api/me")
        h.headers["Origin"] = "http://127.0.0.1:1234"
        h.headers["Referer"] = "http://127.0.0.1:1234/"
        h._check_api_request("/api/me")
        for name, value in (("Origin", "null"), ("Origin", "https://example.invalid"),
                            ("Referer", "http://127.0.0.1:1235/"), ("Host", "other.invalid:1234"),
                            ("Sec-Fetch-Site", "cross-site")):
            with self.subTest(header=name, value=value):
                saved = h.headers
                h.headers = Message()
                h.headers["Host"] = "127.0.0.1:1234" if name != "Host" else value
                if name != "Host":
                    h.headers[name] = value
                with self.assertRaises(server.ApiError) as exc:
                    h._check_api_request("/api/blueprints/1/download")
                self.assertEqual(exc.exception.status, 403)
                h.headers = saved

    def test_non_loopback_listener_disables_local_operations(self):
        # 用模拟的监听地址，不开放网络端口。
        app = SimpleNamespace(local_enabled=True, auto_sync=True)
        with patch.object(server.ThreadingHTTPServer, "__init__", return_value=None), \
                patch.object(server.Server, "server_address", ("0.0.0.0", 8000), create=True):
            srv = server.Server(("0.0.0.0", 8000), app)
        self.assertFalse(app.local_enabled)
        self.assertFalse(app.auto_sync)
        self.handler.server = srv
        for path in ("/api/setup", "/api/update/check", "/api/update/announced"):
            with self.assertRaises(server.ApiError):
                self.handler._check_api_request(path)

    def test_body_validation(self):
        def read(data, length, mime="application/json"):
            h = self.handler
            h.headers = Message()
            h.headers["Content-Type"] = mime
            h.headers["Content-Length"] = str(length)
            h.rfile = io.BytesIO(data)
            return h._read_body()

        self.assertEqual(read(b"{}", 2, "application/json; charset=utf-8"), {})
        for data, length, mime, status in (
             (b"{}", -1, "application/json", 400),
             (b"{}", 4, "application/json", 400),
             (b"{}", 2, "text/plain", 415),
             (b"[]", 2, "application/json", 400),
             (b'{"qty":NaN}', 11, "application/json", 400),
             (b"", server.MAX_BODY + 1, "application/json", 413)):
            with self.subTest(body=data, length=length), self.assertRaises(server.ApiError) as exc:
                read(data, length, mime)
            self.assertEqual(exc.exception.status, status)

    def test_logout_on_invalid_json_forgets_session(self):
        client = ApiClient("http://127.0.0.1:1234")
        with patch.object(client.opener, "open") as opened:
            response = opened.return_value.__enter__.return_value
            response.headers = Message()
            response.headers["Content-Type"] = "application/json"
            response.read.return_value = b"{"
            with self.assertRaises(ApiError):
                client.me()
            client.logout()
        self.assertIn("未能确认", client.session_warning)


class AccountBoundaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = server.App(tmp.name, auto_sync=False)
        self.addCleanup(self.app.stop)
        self.db = self.app.store
        self.owner = self.db.create_user("owner", "unused", "管理员", role="admin", level=1)
        self.reader = self.db.create_user("reader", "unused", "读者")
        self.req = {"user": self.db.get_user(self.reader), "body": {}}

    def test_local_status_requires_sign_in(self):
        with self.assertRaises(server.ApiError) as exc:
            server.api_local_status(self.app, {"user": None})
        self.assertEqual(exc.exception.status, 401)

    def test_cli_extra_admin_does_not_get_owner_permissions(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["init-admin", "--username", "second", "--password",
                                       "temporary", "--data-dir", str(self.app.data_dir)]), 0)
        admin = self.db.get_user_by_username("second")
        self.assertEqual(admin["level"], 2)
        self.assertEqual(self.db.get_user(self.owner)["level"], 1)
        with self.assertRaises(server.ApiError) as exc:
            server.api_admin_user_upload(self.app, {"user": admin, "body": {"can_upload": False}},
                                         str(self.owner))
        self.assertEqual(exc.exception.status, 403)

    def test_public_views_omit_wallet_and_preserve_self_view(self):
        self.db.add_points(self.reader, 5)
        self.db.follow(self.owner, self.reader, True)
        self.db.set_sponsor(self.reader, True)
        self.assertEqual(server.api_user_profile(self.app, self.req, str(self.reader))["user"]["points"], 5)
        public = {"user": None, "args": {}}
        for result in (server.api_user_profile(self.app, public, str(self.reader))["user"],
                       server.api_user_following(self.app, public, str(self.owner))["users"][0],
                       server.api_sponsors(self.app, public)["sponsors"][0]):
            self.assertEqual(result["id"], self.reader)
            self.assertFalse({"points", "author_points", "max_price", "password_hash"} & result.keys())

    def test_guest_is_read_only_and_hidden_metadata_is_not_returned(self):
        self.db.update_user(self.reader, level=6, can_upload=1)
        guest = self.db.get_user(self.reader)
        self.assertFalse(server.public_user(guest)["can_upload"])
        with self.assertRaises(server.ApiError) as exc:
            server.api_checkin(self.app, {"user": guest})
        self.assertEqual(exc.exception.status, 403)
        self.db.update_user(self.reader, level=5)
        self.req["user"] = self.db.get_user(self.reader)
        fp, sample = original_sample()
        bid = self.db.insert_blueprint({"fingerprint": fp, "title": "仅内部可见", "author_id": self.owner})
        self.db.set_subscription(self.reader, bid, True)
        self.db.update_blueprint(bid, status="hidden")
        self.req["body"] = {"category": "工厂", "text": sample.decode()}
        with self.assertRaises(server.ApiError) as exc:
            server.api_upload(self.app, self.req)
        self.assertEqual(exc.exception.status, 409)
        self.assertNotIn("existing", exc.exception.extra)
        self.app.local_enabled = False
        self.req["body"] = {"on": False}
        result = server.api_subscribe(self.app, self.req, str(bid))
        self.assertFalse(result["blueprint"]["subscribed"])
        self.assertNotIn("title", result["blueprint"])

    def test_invalid_numeric_inputs_do_not_change_existing_data(self):
        bid = self.db.insert_blueprint({"fingerprint": "sample", "author_id": self.reader, "price": 2})
        for fields in ({"price": 1.8}, {"price": True}, {"per_minute": "inf"},
                       {"per_minute": "NaN"}, {"inputs": [{"product": "铁", "per_minute": True}]}):
            self.req["body"] = fields
            with self.subTest(fields=fields), self.assertRaises(server.ApiError):
                server.api_my_blueprint_edit(self.app, self.req, str(bid))
        self.assertEqual(self.db.get_blueprint(bid)["price"], 2)
        self.req["body"] = {"on": "false"}
        with self.assertRaises(server.ApiError):
            server.api_subscribe(self.app, self.req, str(bid))
        self.assertFalse(self.db.is_subscribed(self.reader, bid))

    def test_image_type_and_contents_match(self):
        for data in ("data:image/png;base64,YWJj", "data:image/svg+xml;base64,YWJj",
                     "data:image/jpeg;base64,not-an-image"):
            with self.assertRaises(server.ApiError):
                server.api_account_avatar(self.app, {"user": self.req["user"], "body": {"avatar": data}})
        self.assertFalse(self.db.get_user(self.reader)["avatar"])

    def test_update_feed_is_bounded_and_requires_network_urls(self):
        with patch("urllib.request.build_opener") as opener:
            self.db.set_setting("update_feed_url", "file:///unavailable")
            with self.assertRaises(ValueError):
                updates.check_for_update(self.db)
            opener.assert_not_called()
            self.db.set_setting("update_feed_url", "https://example.invalid/latest")
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"version": "2.0.0", "notes": "one\ntwo"}).encode()
            self.assertEqual(updates.check_for_update(self.db)["notes"], ["one", "two"])
            response.read.assert_called_once_with(updates._MAX_FEED_BYTES + 1)
            response.read.return_value = b" " * (updates._MAX_FEED_BYTES + 1)
            with self.assertRaises(ValueError):
                updates.check_for_update(self.db)

    def test_plugin_writes_leave_unrelated_temporary_files_untouched(self):
        root = self.app.data_dir
        request = root / dysonmod.REQUEST_NAME
        pending = request.with_name(request.name + ".tmp")
        pending.write_bytes(b"keep")
        with patch.object(dysonmod, "apply_dir", return_value=root):
            stamp = dysonmod.write_apply_request("sample")
        self.assertEqual(json.loads(request.read_bytes())["ts"], stamp)
        self.assertEqual(pending.read_bytes(), b"keep")
