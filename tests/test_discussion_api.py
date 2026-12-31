"""以三个独立远程会话验证讨论区的可见性和操作边界。"""

import tempfile
import threading
import unittest
from pathlib import Path

from dspm import auth, server
from dspm.desktop.api import ApiClient, ApiError
from dspm.store import Store


class DiscussionApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Store(Path(tmp.name) / "dspm.db")
        password = auth.hash_password("discussion-test")
        admin = db.create_user("admin", password, "管理者", role="admin")
        author = db.create_user("author", password, "蓝图作者")
        self.judge = db.create_user("judge", password, "评审人", level=3)
        self.peer = db.create_user("peer", password, "另一位")
        db.update_user(self.judge, avatar="default:2")
        bid = db.insert_blueprint({"fingerprint": "original", "author_id": author})
        rid = db.create_report(db.get_user(admin), bid, "蓝图反馈")["id"]
        self.cid = db.create_arbitration(rid, db.get_user(author))["id"]
        self.path = f"/api/arbitration/{self.cid}"
        self.blocks = "/api/arbitration/blocks"
        self.reports = "/api/admin/discussion-reports"
        srv = server.create_server(tmp.name, port=0, remote=True)
        self.addCleanup(srv.server_close)
        thread = threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(srv.shutdown)

        def login(name):
            client = ApiClient(f"http://127.0.0.1:{srv.server_port}", remote=True)
            self.addCleanup(client.close)
            client.login(name, "discussion-test")
            return client

        self.admin = login("admin")
        self.writer = login("judge")
        self.reader = login("peer")

    def denied(self, status, method, *args):
        with self.assertRaises(ApiError) as exc:
            method(*args)
        self.assertEqual(exc.exception.status, status, str(exc.exception))

    def test_legacy_vote_and_block_validation(self):
        case = self.writer.post(self.path + "/vote", {"vote": 1, "comment": None})["case"]
        self.assertEqual(case["votes"][0]["comment"], "")
        for target in (self.judge, 987654):
            self.denied(400, self.writer.post, self.blocks, {"target_id": target, "blocked": True})

    def test_block_is_scoped_to_viewer_and_keeps_tallies_in_vote_response(self):
        self.writer.post(self.path + "/comments", {"text": "测试发言"})
        self.writer.post(self.path + "/vote", {"vote": 1, "comment": "测试理由"})
        avatars = self.reader.get(f"/api/arbitration/avatars?users={self.judge},{self.judge}")
        self.assertEqual(avatars, {"avatars": {str(self.judge): "default:2"}})
        for bad in ("0", "-1", "1,,2", str(2**63), ",".join(["1"] * 21)):
            self.denied(400, self.reader.get, "/api/arbitration/avatars?users=" + bad)

        block = {"target_id": self.judge, "blocked": True, "expected_user_id": self.peer}
        self.denied(409, self.writer.post, self.blocks, block)
        self.assertTrue(self.reader.post(self.blocks, block)["blocked"])
        self.assertEqual(self.reader.get(self.blocks)["items"][0]["user_id"], self.judge)
        self.assertEqual(self.writer.get(self.blocks)["items"], [])
        self.assertEqual(self.reader.get(self.path + "/comments")["items"], [])
        self.assertEqual(self.writer.get(self.path + "/comments")["items"][0]["text"], "测试发言")
        case = self.reader.get("/api/arbitration")["cases"][0]
        self.assertEqual((case["comment_count"], case["votes"][0]["comment"]), (0, ""))
        case = self.reader.post(self.path + "/vote", {"vote": -1, "expected_revision": 0})["case"]
        self.assertEqual((case["juror_count"], case["problem_weight"], case["ok_weight"]), (2, 10, 1))
        self.assertFalse(any(v["comment"] for v in case["votes"]))
        self.reader.post(self.blocks, dict(block, blocked=False))
        case = self.reader.get("/api/arbitration")["cases"][0]
        self.assertEqual(case["comment_count"], 1)
        self.assertIn("测试理由", [v["comment"] for v in case["votes"]])

    def test_report_keeps_original_evidence_and_moderation_respects_revision(self):
        vote = {"vote": 1, "comment": "原发言", "expected_revision": 0}
        self.writer.post(self.path + "/vote", vote)
        target = {"kind": "vote", "target_id": self.judge, "revision": 1}
        report = dict(target, reason="举报说明", text="不得用客户端提供的证据", reporter_id=self.judge)
        result = self.reader.post(self.path + "/report", report)
        self.assertTrue(result["created"])
        self.assertFalse(self.reader.post(self.path + "/report", report)["created"])
        url = f"{self.reports}/{result['id']}/resolve"
        self.denied(403, self.reader.get, self.reports)
        self.denied(403, self.reader.post, url, {"status": "resolved"})
        self.denied(409, self.writer.post, self.path + "/vote", vote)
        self.writer.post(self.path + "/vote", dict(vote, comment="修订内容", expected_revision=1))
        self.denied(409, self.writer.post, self.path + "/delete", target)
        evidence, = self.admin.get(self.reports)["items"]
        self.assertEqual((evidence["text"], evidence["reporter_id"]), ("原发言", self.peer))
        self.assertFalse(self.admin.post(url, {"status": "resolved"})["removed"])
        self.assertEqual(self.admin.get(self.reports)["items"], [])
        case = self.reader.get("/api/arbitration")["cases"][0]
        self.assertEqual(case["votes"][0]["comment"], "修订内容")
        self.writer.post(self.path + "/delete", dict(target, revision=2))
        case = self.reader.get("/api/arbitration")["cases"][0]
        self.assertEqual((case["juror_count"], case["problem_weight"], case["votes"][0]["comment"]), (1, 10, ""))

    def test_comment_removal_and_invalid_targets(self):
        comment = self.writer.post(self.path + "/comments", {"text": "公开内容", "request_id": "once"})
        target = {"kind": "comment", "target_id": comment["id"], "revision": 1}
        for bad in ({"target_id": True}, {"revision": None}, {"revision": 2**63}, {"kind": "case"}):
            self.denied(400, self.writer.post, self.path + "/delete", {**target, **bad})
        self.denied(409, self.writer.post, self.path + "/delete", dict(target, expected_user_id=self.peer))
        self.denied(400, self.reader.post, self.path + "/delete", dict(target, user_id=self.judge))
        report = self.reader.post(self.path + "/report", dict(target, reason="需要核查"))
        url = f"{self.reports}/{report['id']}/resolve"
        self.denied(400, self.admin.post, url, {"status": "other"})
        self.denied(400, self.admin.get, self.reports + "?before=0")
        self.assertTrue(self.admin.post(url, {"status": "resolved"})["removed"])
        self.assertEqual(self.reader.get(self.path + "/comments")["items"], [])
        self.assertEqual(self.reader.get("/api/arbitration")["cases"][0]["comment_count"], 0)
