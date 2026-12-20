"""批量导入文件夹的测试（三种类型、分类、去重）。"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import auth  # noqa: E402
from dspm.importer import import_directory  # noqa: E402
from dspm.store import Store  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"


class ImporterTest(unittest.TestCase):
    def test_import_three_kinds_and_dedupe(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "collection"
            (src / "Blueprint" / "D-糖").mkdir(parents=True)
            (src / "Dyson Sphere Blueprint 戴森球球体蓝图" / "单层").mkdir(parents=True)
            (src / "Customize" / "Mecha").mkdir(parents=True)

            shutil.copy(FIX / "blueprint1.txt", src / "Blueprint" / "D-糖" / "风电十二台.txt")
            shutil.copy(FIX / "blueprint_dyson.txt",
                        src / "Dyson Sphere Blueprint 戴森球球体蓝图" / "单层" / "450节点.txt")
            shutil.copy(FIX / "blueprint_mecha.mecha", src / "Customize" / "Mecha" / "Giant Sword.mecha")
            (src / "Blueprint" / "说明.txt").write_text("这不是蓝图", encoding="utf-8")
            (src / "Blueprint" / "图.png").write_bytes(b"\x89PNG...")

            store = Store(base / "dspm.db")
            uid = store.create_user("admin", auth.hash_password("secret1"), "慢慢下天山", role="admin")
            uploads = base / "uploads"
            rep = import_directory(store, uploads, src, author_id=uid, author_name="慢慢下天山")
            self.assertEqual(rep["imported"], 3, rep)
            self.assertEqual(rep["by_kind"], {"factory": 1, "dyson_sphere": 1, "mecha": 1})
            self.assertEqual(rep["invalid"], 0)
            self.assertEqual(rep["ignored"], 2)

            items = store.list_blueprints(sort="new", page_size=10)["items"]
            self.assertEqual(len(items), 3)
            by_kind = {b["kind"]: b for b in items}
            self.assertEqual(by_kind["factory"]["category"], "D-糖")
            self.assertEqual(by_kind["dyson_sphere"]["category"], "单层")
            self.assertEqual(by_kind["factory"]["author_name"], "慢慢下天山")
            self.assertEqual(by_kind["mecha"]["kind_label"], "机甲")
            self.assertEqual(len(list(uploads.glob("*.txt"))), 2)
            self.assertEqual(len(list(uploads.glob("*.mecha"))), 1)

            # 再扫一遍 → 全部跳过
            rep2 = import_directory(store, uploads, src, author_id=uid, author_name="慢慢下天山")
            self.assertEqual(rep2["imported"], 0)
            self.assertEqual(rep2["skipped_existing"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
