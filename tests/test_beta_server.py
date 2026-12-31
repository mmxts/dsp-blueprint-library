"""验证灰测账号、会话和文件全部限定在临时库内。"""

import io
import json
import os
import socket
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dspm import auth, beta_server, server
from dspm.store import Store


class BetaServerTest(unittest.TestCase):
    def test_issuance_separates_accounts_and_preserves_neighboring_library(self):
        with tempfile.TemporaryDirectory() as base:
            neighbor = Path(base) / "existing"
            other = Store(neighbor / "dspm.db")
            uid = other.create_user("existing", "unused", "已有账号")
            other.create_session(uid, "kept")
            with patch.dict(os.environ, DSPM_DATA=str(neighbor)), patch.object(tempfile, "tempdir", base):
                with beta_server._trial(5, 2, 0, samples=True) as (srv, folder, _):
                    root = folder.parent
                    self.assertEqual(root.parent, Path(base).resolve())
                    self.assertTrue(srv.remote)
                    self.assertEqual(srv.server_address[0], "127.0.0.1")
                    self.assertFalse(srv.app.local_enabled or srv.app.auto_sync or srv.app.allow_registration)
                    self.assertEqual({p.name for p in folder.iterdir()}, {"admin.json", "user-001.json", "user-002.json"})
                    accounts = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.iterdir())]
                    self.assertEqual([a["role"] for a in accounts], ["admin", "member", "member"])
                    self.assertEqual(len({a["password"] for a in accounts}), 3)
                    self.assertEqual(len({a["username"] for a in accounts}), 3)
                    for row in accounts:
                        self.assertEqual(row["expires_at"], srv.app.beta_until)
                        result = server.api_login(srv.app, {"body": row})
                        self.assertEqual(result["user"]["role"], row["role"])
                    with srv.app.store.conn() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM blueprints WHERE price=0").fetchone()[0], 5)
                        self.assertEqual(db.execute("SELECT max(expires_at) FROM sessions").fetchone()[0],
                                         srv.app.beta_until)
                    member = srv.app.store.get_user_by_username(accounts[1]["username"])
                    first = srv.app.store.list_blueprints()["items"][0]
                    srv.app.store.set_subscription(member["id"], first["id"], True, charge=True)
                    self.assertTrue(srv.app.store.is_subscribed(member["id"], first["id"]))
                    with self.assertRaises(server.ApiError) as denied:
                        server.api_register(srv.app, {"body": {}})
                    self.assertEqual(denied.exception.status, 403)
                    with self.assertRaises(ValueError):
                        server.App(srv.app.data_dir, remote=True)
                self.assertFalse(root.exists())
            self.assertEqual(other.get_user_by_session("kept")["id"], uid)

    def test_expiry_blocks_new_sessions_and_stops_accepting_requests(self):
        with beta_server._trial(1, 1, 0) as (srv, folder, deadline):
            credentials = json.loads((folder / "user-001.json").read_text(encoding="utf-8"))
            token = server.api_login(srv.app, {"body": credentials})["token"]
            key = auth.remote_session_key(token)
            self.assertIsNotNone(srv.app.store.get_user_by_session(key))
            with patch("time.time", return_value=srv.app.beta_until), patch.object(srv, "handle_request") as handle:
                beta_server._serve(srv, deadline)
                self.assertIsNone(srv.app.store.get_user_by_session(key))
                with self.assertRaises(server.ApiError) as denied:
                    server.api_login(srv.app, {"body": credentials})
                self.assertEqual(denied.exception.status, 410)
                handle.assert_not_called()
            with patch.object(srv, "handle_request") as handle:
                beta_server._serve(srv, time.monotonic() - 1)
                handle.assert_not_called()
        self.assertFalse(folder.parent.exists())

    def test_interrupt_cleans_credentials_and_does_not_print_secrets(self):
        output = io.StringIO()
        issued = []

        def interrupt(srv, deadline):
            root = srv.app.data_dir.parent
            for path in (root / "credentials").iterdir():
                issued.append((root, json.loads(path.read_text(encoding="utf-8"))))
            raise KeyboardInterrupt

        with patch.object(beta_server, "_serve", side_effect=interrupt), redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(beta_server.main(["--port", "0", "--count", "1"]), 0)
        self.assertEqual(len(issued), 2)
        self.assertIn("到期时间", output.getvalue())
        for root, entry in issued:
            self.assertFalse(root.exists())
            self.assertNotIn(entry["username"], output.getvalue())
            self.assertNotIn(entry["password"], output.getvalue())

    def test_shutdown_disconnects_idle_client(self):
        with beta_server._trial(1, 1, 0) as (srv, folder, _):
            idle = socket.create_connection(srv.server_address, timeout=3)
            self.addCleanup(idle.close)
            srv.timeout = 3
            srv.handle_request()
        self.assertFalse(folder.parent.exists())
        try:
            self.assertEqual(idle.recv(1), b"")
        except ConnectionResetError:
            pass

    def test_invalid_parameters_and_foreign_directories_never_enter_provisioning(self):
        with patch.object(beta_server, "_issue") as issue, redirect_stderr(io.StringIO()):
            for flag in ("--minutes", "--count"):
                self.assertEqual(beta_server.main([flag, "0"]), 1)
            self.assertEqual(beta_server.main(["--port", "65536"]), 1)
            with self.assertRaises(SystemExit):
                beta_server.main(["--data-dir", "existing"])
            issue.assert_not_called()
