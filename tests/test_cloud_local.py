"""在临时多账号库中验证个人备份边界。"""

import tempfile
import unittest
from pathlib import Path

from dspm import auth
from dspm.cloud_format import identify
from dspm.desktop.cloud_local import local_entries
from dspm.kinds import upload_path
from dspm.store import Store
from tests.original_samples import original_sample


class CloudLocalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.uploads = self.root / "uploads"
        self.uploads.mkdir()
        self.store = Store(self.root / "dspm.db")
        secret = auth.hash_password("local-sample")
        self.other = self.store.create_user("other", secret, "他人")
        self.uid = self.store.create_user("pilot", secret, "本人")
        self.store.create_user("visitor", secret, "游客", level=6)

    def test_only_own_records_and_subscription_references(self):
        def add(kind, uid):
            fp, data = original_sample(kind)
            self.assertEqual(identify(data), (kind, fp))
            return self.store.insert_blueprint(dict(title=kind, kind=kind, uploader_id=uid,
                                                    fingerprint=fp, size_bytes=len(data)))

        add("factory", self.uid)
        factory, raw = original_sample()
        upload_path(self.uploads, factory, "factory").write_bytes(raw)
        # 不放置他人原件，若代码误读则本测试失败。
        followed = add("mecha", self.other)
        add("dyson_sphere", self.other)
        self.store.set_subscription(self.uid, followed, True)
        before = (self.root / "dspm.db").read_bytes()
        rows = list(local_entries(self.root, "pilot", "local-sample"))
        self.assertEqual(rows, [("factory", "factory", factory, raw),
                                ("mecha", "mecha", original_sample("mecha")[0], None)])
        self.assertEqual(before, (self.root / "dspm.db").read_bytes())

    def test_missing_original_is_reported_without_blocking_the_next_item(self):
        from unittest.mock import Mock
        from dspm.desktop.cloud import backup

        self.store.insert_blueprint(dict(title="缺失", uploader_id=self.uid,
                                         fingerprint=original_sample()[0]))
        fp, data = original_sample("mecha")
        self.store.insert_blueprint(dict(kind="mecha", title="完好", uploader_id=self.uid, fingerprint=fp))
        upload_path(self.uploads, fp, "mecha").write_bytes(data)
        api = Mock(remote=True)
        api.post.return_value = {"status": "saved"}
        report = backup(api, 9, local=(self.root, "pilot", "local-sample"))
        self.assertIn("失败 · 缺失", report[0])
        self.assertIn("完成 · 完好", report[1])
        api.post.assert_called_once()
        self.assertEqual(api.post.call_args.args[1]["fingerprint"], fp)

    def test_wrong_local_credentials_do_not_grant_access(self):
        for user, password in (("pilot", "other"), ("missing", "local-sample"), ("visitor", "local-sample")):
            with self.assertRaises(ValueError):
                list(local_entries(self.root, user, password))
        with self.assertRaises(ValueError):
            list(local_entries(self.root / "missing", "pilot", "local-sample"))
        self.assertFalse((self.root / "missing").exists())

    def test_reject_non_blueprint_files(self):
        for invalid in (b"", b"SQLite format 3\x00", b"BLUEPRINT:broken", b"\xff\x01"):
            with self.assertRaises(ValueError):
                identify(invalid)
