"""官方初始库清理仅在临时目录和自带样例上验证。"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm.backup import BackupError, create_backup, restore_backup
from dspm.importer import import_directory
from dspm.initial_library import prepare
from dspm.store import Store


class InitialLibraryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "初始库"
        self.before = self.root / "原始备份.zip"
        self.after = self.root / "清理版.zip"
        self.approved = self.root / "已审核.txt"
        self.store = Store(self.source / "dspm.db")
        samples = self.root / "samples"
        for category, name in (("仙术", "blueprint1.txt"), ("蓝图博物馆", "blueprint_dyson.txt"),
                               ("仙术展示", "blueprint_mecha.mecha")):
            (samples / category).mkdir(parents=True)
            shutil.copy(Path(__file__).parent / "fixtures" / name, samples / category)
        self.assertEqual(import_directory(self.store, self.source / "uploads", samples)["imported"], 3)
        with self.store.conn() as db:
            self.rows = {cat: (bid, fp) for bid, fp, cat in
                         db.execute("SELECT id,fingerprint,category FROM blueprints")}
        for bid, _ in self.rows.values():
            self.store.set_preview(bid, "preview")
        self.fps = [self.rows[cat][1] for cat in ("仙术", "蓝图博物馆")]
        self.approved.write_text("\n".join(self.fps), encoding="utf-8")

    def clean(self):
        return prepare(self.before, approved=self.approved, output=self.after)

    def test_preview_publish_verify_and_restore_backup(self):
        admin = self.store.create_user("owner", "test-hash", "初始管理员", role="admin")
        with self.store.conn() as db:
            db.execute("UPDATE blueprints SET author_id=?,uploader_id=?", (admin, admin))
        # 桌面应用初始化官方库时会自动写入默认标签视图和商城配置。
        self.store.add_tag_view("生产线", {}, position=0)
        self.store.ensure_shop_items()
        create_backup(self.source, self.before)
        original = self.before.read_bytes()
        preview = prepare(self.before)
        self.assertTrue(preview["contains_admin"])
        self.assertFalse(preview["verified_copy"])
        self.assertCountEqual([row["fingerprint"] for row in preview["remove"]], self.fps)
        self.assertFalse(self.after.exists())
        self.assertEqual(self.clean(), dict(preview, verified_copy=True))
        self.assertEqual(self.before.read_bytes(), original)
        for archive, categories in ((self.after, ["仙术展示"]), (self.before, list(self.rows))):
            restored = self.root / archive.stem
            restore_backup(archive, restored)
            expected = {self.rows[cat] for cat in categories}
            with Store(restored / "dspm.db").conn() as db:
                self.assertEqual(set(map(tuple, db.execute("SELECT id,fingerprint FROM blueprints"))), expected)
                self.assertEqual({r[0] for r in db.execute("SELECT blueprint_id FROM blueprint_previews")},
                                 {bid for bid, _ in expected})
            self.assertEqual(Store(restored / "dspm.db").list_tag_views()[0]["name"], "生产线")
            originals = list((restored / "uploads").iterdir())
            self.assertEqual({p.stem for p in originals}, {fp for _, fp in expected})
            for path in originals:
                self.assertEqual(path.read_bytes(), (self.source / "uploads" / path.name).read_bytes())

    def test_mecha_approval_accepts_lowercase_hex(self):
        bid, fp = self.rows["仙术展示"]
        self.store.update_blueprint(bid, category="仙术")
        self.approved.write_text("\n".join(self.fps + [fp.lower()]), encoding="utf-8")
        create_backup(self.source, self.before)
        self.assertEqual(self.clean()["after"], 0)

    def test_missing_duplicate_or_extra_approval_and_existing_output_fail_closed(self):
        create_backup(self.source, self.before)
        for lines in ([], self.fps[:1], self.fps * 2, self.fps + [self.rows["仙术展示"][1]]):
            self.approved.write_text("\n".join(lines), encoding="utf-8")
            with self.assertRaisesRegex(BackupError, "指纹清单"):
                self.clean()
            self.assertFalse(self.after.exists())
        self.approved.write_text("\n".join(self.fps), encoding="utf-8")
        self.after.write_bytes(b"existing")
        with self.assertRaisesRegex(BackupError, "已存在"):
            self.clean()
        self.assertEqual(self.after.read_bytes(), b"existing")

    def test_user_submission_in_exact_category_blocks_cleanup(self):
        member = self.store.create_user("user", "test-hash", "投稿人")
        with self.store.conn() as db:
            db.execute("UPDATE blueprints SET uploader_id=? WHERE category='仙术'", (member,))
        create_backup(self.source, self.before)
        original = self.before.read_bytes()
        with self.assertRaisesRegex(BackupError, "初始管理员"):
            self.clean()
        self.assertEqual(self.before.read_bytes(), original)
        self.assertFalse(self.after.exists())

    def test_links_to_other_versions_block_cleanup(self):
        with self.store.conn() as db:
            db.execute("INSERT INTO blueprint_versions(old_blueprint_id,new_blueprint_id,created_at)"
                       " VALUES (?,?,1)", (self.rows["仙术"][0], self.rows["仙术展示"][0]))
        create_backup(self.source, self.before)
        with self.assertRaisesRegex(BackupError, "业务记录"):
            self.clean()
        self.assertFalse(self.after.exists())

    def test_failed_verification_never_publishes(self):
        create_backup(self.source, self.before)
        with patch("dspm.initial_library.create_backup", side_effect=lambda _, path: path.write_bytes(b"broken")):
            with self.assertRaises(BackupError):
                self.clean()
        self.assertFalse(self.after.exists())
        self.assertEqual(restore_backup(self.before, self.root / "回滚")["blueprints"], 3)
