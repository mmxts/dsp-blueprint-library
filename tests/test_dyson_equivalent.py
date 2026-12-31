"""只用临时库和仓库内的蓝图样例检查标题当量。"""

import shutil
import tempfile
import unittest
from pathlib import Path

from dspm import server
from dspm.equivalent import title_equivalent
from dspm.importer import import_directory
from dspm.originals import read_original
from dspm.store import Store

SPHERE = Path(__file__).parent / "fixtures" / "blueprint_dyson.txt"


class DysonEquivalentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = server.App(self.root, local_enabled=False, auto_sync=False)
        self.db = self.app.store
        uid = self.db.create_user("owner", "unused", "作者", role="admin")
        self.user = self.db.get_user(uid)

    def insert(self, title, **fields):
        data = {"title": title, "fingerprint": title, "kind": "dyson_sphere",
                "author_id": self.user["id"], **fields}
        return self.db.insert_blueprint(data)

    def assert_equivalent(self, bp, value, source):
        self.assertEqual((bp["dyson_equivalent"], bp["dyson_equivalent_source"]), (value, source))

    def test_exact_ascii_suffix_only(self):
        for title in ("单层", "球-42", "球---42", "球--+42", "球-- 42", "球--42节点", "球--42.5",
                      "球--42 版", "球--１２", "球—42", "球--", "球--42\n", "球--42.txt"):
            self.assertEqual(title_equivalent(title), (None, None), title)
        for title, value in (("球--0", 0), ("球--00042", 42), ("球--1--12", 12),
                             ("球--" + "0" * 5200 + "7", 7), ("球--9223372036854775807", 2**63 - 1)):
            self.assertEqual(title_equivalent(title), (value, "title"))
        for digits in ("9223372036854775808", "9" * 5200):
            self.assertEqual(title_equivalent("球--" + digits), (None, "overflow"))

    def test_upgrade_includes_hidden_rows_and_old_client_title_changes(self):
        bid = self.insert("旧稿--42", status="hidden", category="单层")
        overflow = self.insert("待核对--" + "8" * 5000)
        unknown = self.insert("没有数字", description="说明--11", file_name="球--42.txt")
        others = [self.insert(kind + "--9", kind=kind) for kind in ("factory", "mecha")]
        with self.db.conn() as c:
            c.execute("ALTER TABLE blueprints DROP COLUMN dyson_equivalent_source")
            c.execute("ALTER TABLE blueprints DROP COLUMN dyson_equivalent")
            c.execute("UPDATE blueprints SET updated_at=123")
        db = Store(self.db.db_path)
        bp = db.get_blueprint(bid)
        self.assert_equivalent(bp, 42, "title")
        self.assertEqual((bp["title"], bp["category"], bp["updated_at"]), ("旧稿--42", "单层", 123))
        self.assert_equivalent(db.get_blueprint(overflow), None, "overflow")
        for item in [unknown, *others]:
            self.assert_equivalent(db.get_blueprint(item), None, None)
        db.update_blueprint(bid, dyson_equivalent=0)
        with db.conn() as c:
            c.execute("UPDATE blueprints SET title='旧客户端改名--7' WHERE kind='dyson_sphere'")
        db = Store(self.db.db_path)
        self.assert_equivalent(db.get_blueprint(bid), 0, "manual")
        for item in (unknown, overflow):
            self.assert_equivalent(db.get_blueprint(item), 7, "title")

    def test_editor_priority_clear_and_unchanged_original(self):
        body = {"category": "戴森球", "kind": "dyson_sphere", "text": SPHERE.read_text(encoding="utf-8"),
                "title": "球--12", "price": 0, "dyson_equivalent": "0005"}
        bp = server.api_upload(self.app, {"user": self.user, "body": body})["blueprint"]
        self.assert_equivalent(bp, 5, "manual")
        original = read_original(self.app.upload_dir, bp)
        bid = str(bp["id"])
        owner = server.api_my_blueprint_edit
        admin = server.api_admin_blueprint_edit
        for edit, changes, value, source in (
                (owner, {"title": "新题--7"}, 5, "manual"),
                (admin, {"dyson_equivalent": None}, 7, "title"),
                (owner, {"title": "去除后缀"}, None, None),
                (owner, {"dyson_equivalent": 0}, 0, "manual"),
                (admin, {"title": "改名--8", "kind": "dyson_sphere"}, 0, "manual"),
                (owner, {"dyson_equivalent": ""}, 8, "title"),
                (admin, {"title": "再改--9"}, 9, "title")):
            result = edit(self.app, {"user": self.user, "body": changes}, bid)["blueprint"]
            self.assert_equivalent(result, value, source)
        detail = server.api_blueprint_detail(self.app, {"user": None}, bid)["blueprint"]
        self.assert_equivalent(detail, 9, "title")
        self.assertEqual(detail["price"], 0)
        self.assertEqual(detail["fingerprint"], bp["fingerprint"])
        self.assertEqual(read_original(self.app.upload_dir, detail), original)

    def test_invalid_values_do_not_write_original_or_change_metadata(self):
        body = {"category": "戴森球", "kind": "dyson_sphere", "text": SPHERE.read_text(encoding="utf-8")}
        for invalid in (True, False, -1, 1.5, "1.0", "1e8", "+42", [], {}, "４２", 2**63):
            req = {"user": self.user, "body": dict(body, dyson_equivalent=invalid)}
            with self.assertRaises(server.ApiError) as err:
                server.api_upload(self.app, req)
            self.assertEqual(err.exception.status, 400)
        self.assertFalse(list(self.app.upload_dir.iterdir()))
        for kind in ("factory", "mecha"):
            bid = self.insert(kind + "--5", kind=kind)
            req = {"user": self.user, "body": {"title": "改名", "dyson_equivalent": 8}}
            with self.assertRaises(server.ApiError):
                server.api_my_blueprint_edit(self.app, req, str(bid))
            self.assertEqual(self.db.get_blueprint(bid)["title"], kind + "--5")
        bid = self.insert("作者--5")
        req = {"user": {"id": 90, "level": 5}, "body": {"dyson_equivalent": 88}}
        with self.assertRaises(server.ApiError) as err:
            server.api_my_blueprint_edit(self.app, req, str(bid))
        self.assertEqual(err.exception.status, 403)
        self.assert_equivalent(self.db.get_blueprint(bid), 5, "title")

    def test_facets_and_filters_use_same_published_spheres_before_pagination(self):
        self.insert("球--02", category="单层")
        self.insert("球--2", category="多层")
        self.insert("球--0")
        self.insert("球", dyson_equivalent=42)
        self.insert("球--8层")
        self.insert("球--" + "9" * 20)
        self.insert("球--12", status="hidden")
        self.insert("球--32", kind="mecha")
        self.insert("球--36", kind="factory")
        self.insert("其他--88")
        req = {"user": None, "args": {"q": ["球"]}}
        options = server.api_facets(self.app, req)["dyson_equivalents"]
        self.assertEqual({x["name"]: x["count"] for x in options},
                         {"known": 4, "unknown": 2, "overflow": 1, "0": 1, "2": 2, "42": 1})
        for option in options:
            req["args"].update(dyson_equivalent=[option["name"]], page_size=["1"])
            result = server.api_blueprints(self.app, req)
            self.assertEqual(result["total"], option["count"])
            self.assertEqual(result["items"][0]["kind"], "dyson_sphere")
        req["args"].update(dyson_equivalent=["002"], category_path=["单层"])
        self.assertEqual(server.api_blueprints(self.app, req)["total"], 1)
        req = {"user": self.user, "args": {"dyson_equivalent": ["12"]}}
        self.assertEqual(server.api_my_uploads(self.app, req)["total"], 1)
        req["args"]["dyson_equivalent"] = ["-1"]
        with self.assertRaises(server.ApiError):
            server.api_blueprints(self.app, req)

    def test_import_long_name_and_deduplicate_preserve_manual_value(self):
        folder = self.root / "input"
        folder.mkdir()
        title = "A" * 96 + "--12345"
        shutil.copyfile(SPHERE, folder / (title + ".txt"))
        self.assertEqual(import_directory(self.db, self.app.upload_dir, folder)["imported"], 1)
        bp, = self.db.list_blueprints()["items"]
        self.assertEqual(bp["title"], title)
        self.assert_equivalent(bp, 12345, "title")
        self.db.update_blueprint(bp["id"], dyson_equivalent=8)
        self.assertEqual(import_directory(self.db, self.app.upload_dir, folder)["skipped_existing"], 1)
        self.assert_equivalent(self.db.get_blueprint(bp["id"]), 8, "manual")

    def test_upload_uses_filename_only_if_used_as_title(self):
        body = {"category": "戴森球", "kind": "dyson_sphere", "text": SPHERE.read_text(encoding="utf-8"),
                "file_name": "A" * 96 + "--12345.txt"}
        bp = server.api_upload(self.app, {"user": self.user, "body": body})["blueprint"]
        self.assert_equivalent(bp, 12345, "title")
