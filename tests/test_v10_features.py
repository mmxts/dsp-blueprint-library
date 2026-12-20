import unittest
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class FeatureV10Test(unittest.TestCase):
    def test_dsq_icon_picker_assets_cover_all_products(self):
        from dspm.product_data import GROUP_ORDER, PRODUCT_GROUPS
        from dspm.product_icons import PRODUCT_ICON_FILES

        names = [n for g in GROUP_ORDER for n in PRODUCT_GROUPS[g]]
        self.assertEqual(len(names), 152)
        self.assertEqual(set(names), set(PRODUCT_ICON_FILES))
        root = ROOT / "assets" / "product_icons"
        for name, fn in PRODUCT_ICON_FILES.items():
            p = root / fn
            self.assertTrue(p.is_file(), f"missing icon for {name}")
            self.assertGreater(p.stat().st_size, 200)

    def test_item_id_label_map(self):
        from dspm.item_ids import ITEM_NAMES

        self.assertEqual(ITEM_NAMES[2001], "传送带")
        self.assertEqual(ITEM_NAMES[2003], "极速传送带")
        self.assertEqual(ITEM_NAMES[2309], "化工厂")

    def test_author_sponsor_flag_only_for_sponsor_author(self):
        from dspm.store import Store
        from dspm import auth

        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "dspm.db")
            uid = st.create_user("sponsor_author", auth.hash_password("pass1234"), "星冕作者")
            with st.conn() as c:
                c.execute("UPDATE users SET sponsor_since=? WHERE id=?",
                          (int(time.time()), uid))
            bid = st.insert_blueprint({
                "fingerprint": "VIPTEST1", "title": "VIP 测试图",
                "author_name": "星冕作者", "author_id": uid, "uploader_id": uid,
                "kind": "factory",
            })
            got = st.get_blueprint(bid)
            self.assertTrue(got["author_sponsor_active"])
            # 佚名：上传者是会员也不能挂 VIP
            anon = st.insert_blueprint({
                "fingerprint": "VIPTEST2", "title": "佚名测试图",
                "author_name": "佚名", "uploader_id": uid, "kind": "factory",
            })
            self.assertFalse(st.get_blueprint(anon)["author_sponsor_active"])

    def test_unclassified_product_filter(self):
        from dspm.store import Store

        with tempfile.TemporaryDirectory() as td:
            st = Store(Path(td) / "dspm.db")
            for i, fp in enumerate(("", "未分类", "宇宙矩阵")):
                st.insert_blueprint({"fingerprint": f"UNCLS{i}", "title": f"图{i}",
                                     "author_name": "测试", "kind": "factory",
                                     "final_product": fp})
            self.assertEqual(st.list_blueprints(product="未分类", page_size=10)["total"], 2)
            self.assertEqual(st.list_blueprints(product="宇宙矩阵", page_size=10)["total"], 1)


if __name__ == "__main__":
    unittest.main()
