"""灰测期限由服务器独立执行。测试只用独立的临时服务。"""

from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from dspm import auth, server
from dspm.desktop.api import ApiClient, ApiError
from dspm.store import Store, StoreError


class BetaDeadlineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = Store(self.root / "dspm.db")
        self.admin = self.db.create_user("owner", auth.hash_password("demo-credential"), "管理", role="admin")
        self.end = int(time.time()) + 600

    def test_standard_and_temporary_libraries_are_not_interchangeable(self):
        with self.assertRaises(ValueError):
            server.App(self.root, remote=True, beta_until=self.end)
        self.db.set_setting("beta_until", str(self.end))
        for options in ({}, {"remote": True}, {"beta_until": self.end},
                        {"remote": True, "beta_until": self.end + 1},
                        {"remote": True, "beta_until": self.end, "allow_registration": True}):
            with self.assertRaises(ValueError):
                server.App(self.root, **options)
        self.db.set_setting("beta_until", "1")
        with self.assertRaises(ValueError):
            server.App(self.root, remote=True, beta_until=1)

    def test_portable_backup_cannot_strip_the_deadline_from_a_trial(self):
        from dspm.backup import BackupError, create_backup

        self.db.set_setting("beta_until", str(self.end))
        (self.root / "uploads").mkdir(exist_ok=True)
        target = self.root / "trial.zip"
        with self.assertRaisesRegex(BackupError, "临时灰测库"):
            create_backup(self.root, target)
        self.assertFalse(target.exists())

    def test_session_expiry_is_clamped_and_checked_even_before_shutdown(self):
        self.db.set_setting("beta_until", str(self.end))
        srv = server.create_server(self.root, remote=True, port=0, beta_until=self.end)
        self.addCleanup(srv.server_close)
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)
        api = ApiClient(f"http://127.0.0.1:{srv.server_port}", remote=True)
        self.addCleanup(api.close)
        self.assertRegex(api.me()["beta_instance"], r"^[a-f0-9]{32}$")
        api.login("owner", "demo-credential")
        self.assertEqual(api.me()["user"]["id"], self.admin)
        with self.db.conn() as db:
            self.assertEqual(db.execute("SELECT expires_at FROM sessions").fetchone()[0], self.end)
        with patch.object(srv.app, "beta_until", 1):
            for action in (api.me, lambda: api.login("owner", "demo-credential")):
                with self.assertRaises(ApiError) as caught:
                    action()
                self.assertEqual(caught.exception.status, 410)
        with self.assertRaises(StoreError):
            self.db.create_session(self.admin, "unused", expires_by=1)
