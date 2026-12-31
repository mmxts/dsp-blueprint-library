"""远程桌面模式。所有网络请求只连接测试创建的回环服务，使用临时库。"""

import http.client
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from dspm import auth, cli, server
from dspm.desktop.api import ApiClient, ApiError, normalize_server_url
from dspm.store import Store
from tests.original_samples import original_sample


class RemoteAddressTest(unittest.TestCase):
    def test_only_https_origins_or_loopback_development(self):
        for supplied, expected in (
                ("https://LIBRARY.example.org:443/", "https://library.example.org"),
                ("https://library.example.org:444", "https://library.example.org:444"),
                ("http://localhost:8765", "http://localhost:8765"),
                ("http://[::1]:80/", "http://[::1]")):
            self.assertEqual(normalize_server_url(supplied), expected)
        for invalid in ("", "http://library.example.org", "http://127.0.0.1.example.org",
                        "https://user:password@library.example.org", "https://host/path",
                        "https://host?query", "https://host#part", "https://host:0",
                        "https://host:65536", "https://host:bad", "https://host\n",
                        "https://host\\path", "file:///tmp", "https://[::1]other"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ApiClient(invalid, remote=True)
        for kwargs in ({"cookie_path": "local.txt"}, {"desktop_token": auth.new_token()}):
            with self.assertRaises(ValueError):
                ApiClient("https://library.example.org", remote=True, **kwargs)

    def test_serve_cli_passes_explicit_remote_options(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "serve") as serve:
            self.assertEqual(cli.main(["serve", "--remote", "--allow-registration",
                                       "--data-dir", tmp]), 0)
            self.assertEqual(serve.call_args.args[0], Path(tmp).resolve())
            self.assertEqual(serve.call_args.kwargs["host"], "127.0.0.1")
            self.assertTrue(serve.call_args.kwargs["remote"])
            self.assertTrue(serve.call_args.kwargs["allow_registration"])

    def test_remote_requires_local_bootstrap_and_loopback_gateway(self):
        with tempfile.TemporaryDirectory() as tmp:
            for kwargs in ({"remote": True}, {"remote": True, "host": "0.0.0.0"},
                           {"remote": True, "web_enabled": True}, {"allow_registration": True}):
                with self.subTest(options=kwargs), self.assertRaises(ValueError):
                    server.create_server(tmp, port=0, **kwargs)


class RemoteHttpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "server"
        self.client_dir = Path(tmp.name) / "desktop"
        self.client_dir.mkdir()
        self.store = Store(self.data / "dspm.db")
        self.store.create_user("owner", auth.hash_password("test-owner-pass"), "管理员", role="admin")
        self.srv = server.create_server(self.data, remote=True, port=0)
        self.base = self._run(self.srv)
        self.api = self._client()

    def _run(self, srv):
        self.addCleanup(srv.server_close)
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}"

    def _client(self, base=None):
        api = ApiClient(base or self.base, remote=True)
        self.addCleanup(api.close)
        return api

    def _denied(self, status, fn, *args):
        with self.assertRaises(ApiError) as exc:
            fn(*args)
        self.assertEqual(exc.exception.status, status)

    def test_registration_session_storage_revocation_and_close(self):
        self.assertEqual(self.api.me(), {"user": None, "remote": True, "needs_setup": False,
                                         "allow_registration": False})
        self._denied(401, self.api.list_blueprints)
        self._denied(403, self.api.register, "reader", "读者", "test-reader-pass")
        self.srv.app.allow_registration = True
        self.assertTrue(self.api.me()["allow_registration"])
        self.assertTrue(self.api.allow_registration)
        result = self.api.register("reader", "读者", "test-reader-pass")
        self.assertEqual(result["user"]["level"], 5)
        self.assertNotIn("token", result)
        self.assertIsNone(self.api.cookie_path)
        self.assertFalse(list(self.api.jar))
        self.assertIsNone(self.store.active_sync_user_id())
        with self.store.conn() as db:
            session = db.execute("SELECT * FROM sessions").fetchone()
        token = self.api._remote_token
        self.assertEqual(session["token"], auth.remote_session_key(token))
        self.assertEqual(session["expires_at"] - session["created_at"], auth.REMOTE_TTL)
        self.assertEqual(session["can_sync"], 0)
        self.assertNotIn(token, (self.data / "logs" / "server.log").read_text(encoding="utf-8"))
        second = self._client()
        self.assertIsNone(second.me()["user"])
        self.assertNotIn("token", second.login("reader", "test-reader-pass"))
        self.api.post("/api/account/password", {"old_password": "test-reader-pass",
                                                "new_password": "updated-reader-pass"})
        self.assertIsNone(second.me()["user"])
        self._denied(401, second.get, "/api/me/subscriptions")
        self.assertEqual(self.api.me()["user"]["username"], "reader")
        self.api.close()
        self.assertIsNone(self.api.me()["user"])
        self.assertIsNone(self.store.get_user_by_session(session["token"]))

    def test_both_ends_disable_local_operations_also_for_owner(self):
        self.api.login("owner", "test-owner-pass")
        self.assertFalse(self.srv.app.local_enabled)
        self.assertFalse(self.srv.app.auto_sync)
        self.assertFalse(self.srv.app.web_enabled)
        headers = {"X-DSPM-Remote": "1", "Authorization": "Bearer " + self.api._remote_token}
        with patch.object(self.api.opener, "open") as send:
            self._denied(403, self.api.get, "/api/local/status")
            self._denied(403, self.api.post, "/api/setup")
            self._denied(403, self.api.get, "/api/update/check")
            send.assert_not_called()
        for method, path in (("GET", "/api/local/status"), ("POST", "/api/local/migrate"),
                             ("POST", "/api/local/sync"), ("POST", "/api/setup"),
                             ("GET", "/api/update/state")):
            conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
            try:
                conn.request(method, path, headers=headers)
                with conn.getresponse() as response:
                    self.assertEqual(response.status, 403)
                    self.assertIsNone(response.getheader("Set-Cookie"))
            finally:
                conn.close()
        self.assertFalse((self.data / "local.json").exists())

    def test_server_permissions_upload_to_server_and_subscription_without_game_sync(self):
        self.api.login("owner", "test-owner-pass")
        account = self.api.post("/api/admin/users", {"username": "reader",
                                                      "password": "test-reader-pass"})["user"]
        member = self._client()
        member.login("reader", "test-reader-pass")
        self._denied(403, member.get, "/api/admin/users")
        fp, original = original_sample()
        body = {"category": "工厂", "text": original.decode(), "price": 0, "title": "远程投稿"}
        self._denied(403, member.post, "/api/blueprints", body)
        self.assertFalse(list((self.data / "uploads").iterdir()))
        self.api.post(f"/api/admin/users/{account['id']}/upload", {"can_upload": True})
        self.assertIn("工厂", member.get("/api/submission-categories")["categories"])
        self._denied(400, member.post, "/api/blueprints", {"text": original.decode()})
        bp = member.post("/api/blueprints", body)["blueprint"]
        self.assertEqual(bp["uploader_id"], account["id"])
        self.assertEqual((self.data / "uploads" / (fp + ".txt")).read_bytes(), original)
        path = f"/api/blueprints/{bp['id']}"
        self.assertEqual(self.api.get_raw(path + "/download"), original)
        with patch.object(server.sync, "sync_subscriptions") as sync:
            result = self.api.post(path + "/subscribe", {"on": True})
            self.assertTrue(result["blueprint"]["subscribed"])
            self.assertNotIn("sync", result)
            sync.assert_not_called()
        self.api.post(f"/api/admin/users/{account['id']}/level", {"level": 6})
        self._denied(403, member.post, "/api/blueprints", body)
        self._denied(403, member.get_raw, path + "/download")

    def test_remote_does_not_follow_redirect_or_use_cookies(self):
        received = []
        token = auth.new_session_token()

        class Redirect(BaseHTTPRequestHandler):
            def do_POST(handler):
                handler.rfile.read(int(handler.headers["Content-Length"]))
                data = {"user": {"id": 1}, "token": token} if handler.path == "/api/login" else {"ok": True}
                handler.send_response(200)
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Set-Cookie", "sid=unused; Path=/")
                handler.end_headers()
                handler.wfile.write(json.dumps(data).encode())

            def do_GET(handler):
                if handler.path == "/api/blueprints/2/download":
                    handler.send_response(200)
                    handler.send_header("Content-Type", "text/html")
                    handler.end_headers()
                    return
                received.append((handler.path, handler.headers))
                handler.send_response(302)
                handler.send_header("Location", self.base + "/api/me")
                handler.send_header("Set-Cookie", "sid=unused; Path=/")
                handler.end_headers()

            def log_message(self, *args):
                pass

        base = self._run(ThreadingHTTPServer(("127.0.0.1", 0), Redirect))
        client = self._client(base)
        client.login("reader", "temporary")
        self._denied(302, client.me)
        self._denied(302, client.get_raw, "/api/blueprints/1/download")
        with self.assertRaises(ApiError):
            client.get_raw("/api/blueprints/2/download")
        self.assertEqual(len(received), 2)
        for _, headers in received:
            self.assertIsNone(headers.get("Cookie"))
            self.assertIsNone(headers.get("X-DSPM-Desktop"))
            self.assertEqual(headers["X-DSPM-Remote"], "1")
            self.assertEqual(headers["Authorization"], "Bearer " + token)
        self.assertFalse(list(client.jar))

    def test_local_and_remote_modes_cannot_resume_each_others_session(self):
        local = server.create_server(self.client_dir, port=0, auto_sync=False)
        local_base = self._run(local)
        cookies = self.client_dir / "desktop_cookies.txt"
        desktop = ApiClient(local_base, str(cookies))
        desktop.setup_admin("local", "本机", "test-local-pass")
        self._denied(403, self._client(local_base).me)
        self._denied(403, ApiClient(self.base, str(cookies)).me)
        self.assertIsNone(self.api.me()["user"])
        self.assertEqual(desktop.me()["user"]["username"], "local")

    @unittest.skipUnless(find_spec("PySide6"), "需要 PySide6")
    def test_desktop_cli_isolates_drafts_and_never_opens_local_library(self):
        from dspm.desktop import main

        cookies = self.client_dir / "desktop_cookies.txt"
        cookies.write_bytes(b"existing local login")
        with patch.object(main, "QApplication") as qt, patch.object(main, "apply_theme"), \
                patch.object(main, "MainWindow") as window, patch.object(main, "create_server") as local, \
                patch.object(main.dysonmod, "init_protocol_dir") as protocol, \
                patch.object(main.QMessageBox, "warning") as warning:
            qt.return_value.exec.return_value = 0
            argv = ["desktop", "--data-dir", str(self.client_dir), "--server"]
            self.assertEqual(cli.main(argv + [self.base]), 0)
            api, backend, profile = window.call_args.args
            self.assertTrue(api.remote and backend.remote)
            self.assertFalse(backend.local_enabled)
            self.assertEqual(profile, main.remote_data_dir(self.client_dir, self.base + "/"))
            for other in (self.base.replace("127.0.0.1", "localhost"),
                          self.base.replace("http:", "https:"), "http://127.0.0.1:1"):
                self.assertNotEqual(profile, main.remote_data_dir(self.client_dir, other))
            window.return_value.show.assert_called_once()
            warning.assert_not_called()
            self.assertEqual(cli.main(argv + [""]), 1)
            warning.assert_called_once()
            window.assert_called_once()
            protocol.assert_not_called()
            local.assert_not_called()
        self.assertEqual(cookies.read_bytes(), b"existing local login")
        self.assertFalse((self.client_dir / "dspm.db").exists())
