"""在独立临时库验证裁决发言的升级、快照与计票隔离。"""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dspm import discussion
from dspm.store import Store, StoreError, VersionConflict


class DiscussionStoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Store(Path(tmp.name) / "test.db")

        def member(name, level=5):
            return self.db.create_user(name, "unused", name, level=level)

        self.owner = member("投稿人")
        self.viewer = member("反馈人")
        self.voter = member("风纪委员", 3)
        self.admin = member("管理员", 2)
        bp = self.db.insert_blueprint({"fingerprint": "fixture", "author_id": self.owner})
        report = self.db.create_report(self.db.get_user(self.viewer), bp, "产出不足")
        self.case = self.db.create_arbitration(report["id"], self.db.get_user(self.owner))["id"]

    def vote(self, reason, revision=None):
        case = self.db.vote_arbitration(self.case, self.db.get_user(self.voter), 1, reason,
                                        expected_revision=revision)
        return case["votes"][0]["revision"]

    def test_legacy_vote_migration_preserves_original_reason_and_weight(self):
        self.vote("旧版判词")
        with self.db.conn() as c:
            c.execute("ALTER TABLE arbitration_votes DROP COLUMN revision")
            c.execute("DROP TABLE discussion_reports")
            c.execute("DROP TABLE discussion_blocks")
        self.db = Store(self.db.db_path)
        case = self.db.get_arbitration_case(self.case)
        self.assertEqual((case["votes"][0]["comment"], case["votes"][0]["revision"], case["problem_weight"]),
                         ("旧版判词", 1, 10))
        self.assertEqual(self.vote("新版判词", 1), 2)
        self.assertEqual(discussion.reports(self.db, self.admin)["items"], [])
        self.assertEqual(discussion.blocks(self.db, self.viewer)["items"], [])

    def test_concurrent_reports_and_deleted_comment_retry(self):
        msg = self.db.comment_arbitration(self.case, self.voter, "证据原文", "unique")
        target = (self.case, "comment", msg["id"], 1)

        def report(_):
            return discussion.report(self.db, self.viewer, *target, "请核查")

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(report, range(3)))
        self.assertEqual(sum(r["created"] for r in results), 1)
        self.assertEqual(len({r["id"] for r in results}), 1)
        discussion.delete(self.db, self.voter, *target)
        self.assertFalse(self.db.comment_arbitration(self.case, self.voter, "证据原文", "unique")["created"])
        self.assertEqual(self.db.list_arbitration_comments(self.case)["items"], [])
        self.assertFalse(report(None)["created"])
        evidence, = discussion.reports(self.db, self.admin)["items"]
        self.assertEqual(evidence["text"], "证据原文")
        self.assertFalse(discussion.resolve(self.db, self.admin, evidence["id"], "resolved")["removed"])

    def test_vote_edit_conflicts_and_admin_review_never_clear_a_new_version(self):
        first = self.vote("原判词", 0)
        target = (self.case, "vote", self.voter, first)
        report = discussion.report(self.db, self.viewer, *target, "请复核")
        self.vote("新判词", first)
        with self.assertRaises(VersionConflict):
            self.vote("陈旧的客户端", first)
        with self.assertRaises(VersionConflict):
            discussion.delete(self.db, self.voter, *target)
        with self.assertRaises(VersionConflict):
            discussion.report(self.db, self.owner, *target, "过时内容")
        self.assertFalse(discussion.resolve(self.db, self.admin, report["id"], "resolved")["removed"])
        self.assertEqual(self.db.get_arbitration_case(self.case)["votes"][0]["comment"], "新判词")

    def test_rollback_to_old_writer_does_not_invalidate_evidence(self):
        rev = self.vote("原内容")
        report = discussion.report(self.db, self.viewer, self.case, "vote", self.voter, rev, "复核")
        with self.db.conn() as c:
            c.execute("UPDATE arbitration_votes SET comment='旧版写入' WHERE case_id=?", (self.case,))
        self.assertFalse(discussion.resolve(self.db, self.admin, report["id"], "resolved")["removed"])
        self.assertEqual(self.db.get_arbitration_case(self.case)["votes"][0]["comment"], "旧版写入")

    def test_delete_after_settlement_keeps_result_and_vote(self):
        rev = self.vote("公开理由")
        msg = self.db.comment_arbitration(self.case, self.voter, "个人补充")
        closed = self.db.admin_close_arbitration(self.case)
        discussion.delete(self.db, self.voter, self.case, "vote", self.voter, rev)
        discussion.delete(self.db, self.voter, self.case, "comment", msg["id"], 1)
        after = self.db.get_arbitration_case(self.case)
        self.assertEqual(after["comment_count"], 0)
        self.assertEqual(after["votes"][0]["comment"], "")
        for field in ("closed_at", "result", "problem_weight", "ok_weight", "juror_count"):
            self.assertEqual(after[field], closed[field])

    def test_admin_role_rechecked_in_review_transaction(self):
        rev = self.vote("原内容")
        report = discussion.report(self.db, self.viewer, self.case, "vote", self.voter, rev, "复核")
        self.db.update_user(self.admin, level=5)
        with self.assertRaises(StoreError):
            discussion.reports(self.db, self.admin)
        with self.assertRaises(StoreError):
            discussion.resolve(self.db, self.admin, report["id"], "resolved")
        self.assertEqual(self.db.get_arbitration_case(self.case)["votes"][0]["comment"], "原内容")
