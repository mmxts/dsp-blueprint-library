"""两个 Beta 包的真实回环会话和启动流程，仅使用临时测试库。"""

import hashlib
import io
import sys
import tempfile
import threading
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from dspm import auth, server
from dspm.desktop.api import ApiClient, ApiError
from dspm.store import Store


def edition(name):
    return patch.object(sys, "_dspm_edition", name, create=True)


class BetaClientTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "client"
        data = Path(temp.name) / "server"
        self.store = Store(data / "dspm.db")
        password = auth.hash_password("test-beta-pass")
        self.store.create_user("owner", password, "库管理员", role="admin")
        self.reader = self.store.create_user("reader", password, "读者")
        self.srv = server.create_server(data, remote=True, port=0)
        self.addCleanup(self.srv.server_close)
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def client(self):
        client = ApiClient(self.base, remote=True)
        self.addCleanup(client.close)
        return client

    def assert_signed_out(self, api):
        self.assertFalse(api._remote_token)
        with self.store.conn() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_user_rejects_admin_and_revokes_promoted_session(self):
        with edition("user"):
            api = self.client()
            self.assertIsNone(api.me()["user"])
            with self.assertRaisesRegex(ApiError, "Beta 管理员端") as denied:
                api.login("owner", "test-beta-pass")
            self.assertEqual(denied.exception.status, 403)
            self.assert_signed_out(api)
            self.assertEqual(api.login("reader", "test-beta-pass")["user"]["id"], self.reader)
            self.assertEqual(api.list_blueprints(q="分类 / 用户")["total"], 0)
            self.store.update_user(self.reader, level=2)
            with self.assertRaisesRegex(ApiError, "Beta 管理员端"):
                api.get("/api/me?refresh=1")
            self.assert_signed_out(api)
            self.assertIsNone(api.me()["user"])

    def test_user_blocks_admin_before_sending_including_raw_download(self):
        with edition("user"):
            api = self.client()
            with patch.object(api.opener, "open") as send:
                for method in (api.get, api.post, api.delete, api.get_raw):
                    for path in ("/api/admin", "/api/admin/users?level=1", "/api/%61dmin/users",
                                 "/api/me/../admin/users", "/api//admin/users"):
                        with self.subTest(method=method.__name__, path=path), self.assertRaises(ApiError) as error:
                            method(path)
                        self.assertEqual(error.exception.status, 403)
                send.assert_not_called()

    def test_admin_and_standard_respect_server_permissions(self):
        for name in ("admin", "standard"):
            with self.subTest(name=name), edition(name):
                api = self.client()
                api.login("reader", "test-beta-pass")
                with self.assertRaises(ApiError) as error:
                    api.get("/api/admin/users")
                self.assertEqual(error.exception.status, 403)
                api.logout()
                api.login("owner", "test-beta-pass")
                self.assertEqual(len(api.get("/api/admin/users")["users"]), 2)
                api.close()

    def test_instance_change_at_login_or_refresh_requires_new_window(self):
        with edition("user"):
            for old, new in ((None, "a" * 32), ("a" * 32, "b" * 32), ("b" * 32, None)):
                with self.subTest(old=old, new=new):
                    self.srv.app.beta_instance = old
                    api = self.client()
                    api.me()
                    self.srv.app.beta_instance = new
                    with self.assertRaisesRegex(ApiError, "重新打开"):
                        api.login("reader", "test-beta-pass")
                    self.assert_signed_out(api)
                    fresh = self.client()
                    fresh.login("reader", "test-beta-pass")
                    self.assertEqual(fresh.me()["user"]["id"], self.reader)
                    self.srv.app.beta_instance = old
                    with self.assertRaisesRegex(ApiError, "重新打开"):
                        fresh.me()
                    self.assert_signed_out(fresh)

    def test_invalid_instance_never_becomes_a_profile(self):
        with edition("admin"):
            for value in ("../bad", "a" * 31, "A" * 32, 123):
                with self.subTest(value=value), self.assertRaisesRegex(ApiError, "编号无效"):
                    self.srv.app.beta_instance = value
                    self.client().me()

    @unittest.skipUnless(find_spec("PySide6"), "需要 PySide6")
    def test_beta_prompt_can_retry_or_cancel_and_never_starts_local_server(self):
        from dspm.desktop import main

        argv = ["--data-dir", str(self.root)]
        for name in ("user", "admin"):
            with self.subTest(name=name), edition(name), patch.object(main, "QApplication") as qt, \
                    patch.object(main, "apply_theme"), patch.object(main, "create_server") as local, \
                    patch.object(main, "MainWindow") as window, patch.object(main, "QInputDialog") as prompt, \
                    patch.object(main.QMessageBox, "warning") as warning:
                qt.return_value.exec.return_value = 0
                prompt.getText.side_effect = [("", False), ("http://example.org", True), (self.base, True)]
                self.assertEqual(main._main(argv), 0)
                window.assert_not_called()
                self.assertTrue(prompt.getText.call_args.args[1].startswith("DSP蓝图库 · Beta "))
                with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as failed:
                    main._main(argv + ["--port", "0"])
                self.assertEqual(failed.exception.code, 2)
                with self.assertRaises(ValueError):
                    ApiClient(self.base)
                self.assertEqual(main._main(argv), 0)
                warning.assert_called_once()
                window.assert_called_once()
                self.assertTrue(window.call_args.args[0].remote)
                self.assertFalse(window.call_args.args[1].local_enabled)
                local.assert_not_called()
        self.assertFalse((self.root / "dspm.db").exists())
        self.assertFalse((self.root / "desktop_cookies.txt").exists())
        self.assertFalse((self.root / "remote").exists())

    @unittest.skipUnless(find_spec("PySide6"), "需要 PySide6")
    def test_profiles_separate_editions_and_temporary_libraries(self):
        from dspm.desktop import main

        profiles = set()
        with patch.object(main, "QApplication") as qt, patch.object(main, "apply_theme"), \
                patch.object(main, "MainWindow") as window, patch.object(main, "QInputDialog") as prompt:
            qt.return_value.exec.return_value = 0
            for name in ("standard", "user", "admin"):
                with edition(name):
                    for instance in (None, "a" * 32, "b" * 32):
                        self.srv.app.beta_instance = instance
                        self.assertEqual(main._main(["--data-dir", str(self.root), "--server", self.base]), 0)
                        profile = window.call_args.args[2]
                        self.assertEqual(profile, main.remote_data_dir(self.root, self.base + "/", instance or ""))
                        self.assertRegex(profile.name, r"^[a-f0-9]{32}$")
                        if name == "standard" and instance is None:
                            old = hashlib.sha256(self.base.encode("ascii")).hexdigest()[:32]
                            self.assertEqual(profile, self.root.resolve() / "remote" / old)
                        profiles.add(profile)
            prompt.getText.assert_not_called()
        self.assertEqual(len(profiles), 9)
