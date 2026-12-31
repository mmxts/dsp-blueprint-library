"""云备份传输只访问临时目录和指定的样例文件。"""

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from dspm.desktop import cloud
from dspm.desktop.api import ApiError
from tests.original_samples import original_sample


def item(name="物流", kind="factory", *, number=1, reference=False):
    fp, _ = original_sample(kind)
    return {"id": number, "name": name, "kind": kind, "fingerprint": fp, "reference": reference}


def response(data):
    return {"status": "ok", "data": base64.b64encode(data).decode("ascii")}


class CloudFilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.api = Mock(remote=True)
        self.uid = 71
        self.fp, self.data = original_sample()

    def test_only_probed_missing_file_is_sent_even_after_interruption(self):
        one, two = self.root / "工厂.TXT", self.root / "机甲.mecha"
        one.write_bytes(self.data)
        two.write_bytes(original_sample("mecha")[1])
        (self.root / "不应读取.txt").write_bytes(self.data)
        self.api.post.side_effect = [{"status": "need_data"}, ApiError("private details"),
                                     {"status": "exists"}, {"status": "saved"}]
        report = cloud.backup(self.api, self.uid, [one, two])
        self.assertTrue(report[0].startswith("失败"))
        self.assertNotIn("private details", str(report))
        self.assertEqual(self.api.post.call_count, 2)
        report = cloud.backup(self.api, self.uid, [one, two])
        self.assertEqual([s.split(" · ")[0] for s in report], ["已有", "完成"])
        bodies = [c.args[1] for c in self.api.post.call_args_list]
        self.assertEqual([b["name"] for b in bodies], ["工厂", "工厂", "工厂", "机甲"])
        self.assertTrue(all(b["expected_user_id"] == self.uid for b in bodies))
        self.assertNotIn(str(self.root), str(bodies))
        self.assertEqual([b["data"] for b in bodies if "data" in b], [response(self.data)["data"]])

    def test_local_credentials_and_subscription_bytes_never_sent(self):
        local = (self.root, "private-account", "private-pass")

        def selected(*args):
            self.assertEqual(args, local)
            yield "其他人　工厂", "factory", self.fp, None
            raise ValueError("private-pass")

        self.api.post.side_effect = [{"count": 1}, {"status": "need_data"}]
        with patch.object(cloud, "local_entries", selected):
            report = cloud.backup(self.api, self.uid, local=local, library=True)
        self.assertEqual([s.split(" · ")[0] for s in report], ["完成", "跳过", "失败"])
        self.assertEqual(self.api.post.call_args_list, [
            call("/api/me/cloud/library", {"expected_user_id": self.uid}),
            call("/api/me/cloud/put", {"expected_user_id": self.uid, "name": "其他人 工厂",
                                       "kind": "factory", "fingerprint": self.fp, "reference_only": True}),
        ])
        self.assertNotIn("private-pass", str(report))

    def test_unusable_sources_do_not_contact_service(self):
        invalid = self.root / "bad.txt"
        invalid.write_bytes(b"invalid")
        temporary = self.root / "temp.tmp"
        temporary.write_bytes(self.data)
        huge = self.root / "huge.txt"
        with huge.open("wb") as f:
            f.truncate(cloud.MAX_TEXT_BYTES + 1)
        linked = self.root / "linked.txt"
        linked.write_bytes(self.data)
        with patch.object(cloud.paths, "is_link_or_junction", side_effect=lambda p: p == linked):
            lines = cloud.backup(self.api, self.uid, [invalid, temporary, huge, linked])
        self.assertEqual(len(lines), 4)
        self.assertTrue(all(s.startswith("失败") for s in lines))
        self.api.post.assert_not_called()

    def test_manually_chosen_sync_copies_never_upload_data(self):
        directory = self.root / "订阅" / "子目录"
        directory.mkdir(parents=True)
        selected = [directory / "工厂.txt", self.root / "[订阅] 机甲.mecha",
                    self.root / f"保存 [{self.fp[:8].lower()}].TXT"]
        for path in selected:
            path.write_bytes(self.data if path.suffix.lower() == ".txt" else original_sample("mecha")[1])
        self.api.post.return_value = {"status": "need_data"}
        lines = cloud.backup(self.api, self.uid, selected)
        self.assertEqual(self.api.post.call_count, 3)
        for request in self.api.post.call_args_list:
            self.assertIs(request.args[1]["reference_only"], True)
            self.assertNotIn("data", request.args[1])
        self.assertTrue(all(line.startswith("跳过") for line in lines))

    def test_wrong_owner_or_invalid_items_do_not_reach_file_or_delete_operations(self):
        valid = item()
        for owner in (None, True, self.uid + 1):
            self.api.get.return_value = {"owner_id": owner, "items": [valid]}
            with self.assertRaises(ValueError):
                cloud.entries(self.api, self.uid)
        for items in ([valid, valid], [dict(valid, id=True)], [dict(valid, kind="../")],
                      [dict(valid, reference="yes")], [dict(valid, fingerprint="x")], [dict(valid, name="\0")]):
            with self.assertRaises(ValueError):
                cloud.restore(self.api, self.uid, items, self.root)
            with self.assertRaises(ValueError):
                cloud.delete(self.api, self.uid, items)
        self.api.post.assert_not_called()
        self.api.get.return_value = {"owner_id": self.uid, "items": [valid]}
        self.assertEqual(cloud.entries(self.api, self.uid), [valid])
        self.api.post.return_value = {"deleted": True}
        cloud.delete(self.api, self.uid, [valid])
        self.api.post.assert_called_once_with("/api/me/cloud/delete", {"expected_user_id": self.uid, "id": 1})
        self.api.remote = False
        with self.assertRaises(ValueError):
            cloud.backup(self.api, self.uid, library=True)

    def test_restore_merges_case_conflicts_and_skips_existing_contents_on_retry(self):
        (self.root / "PILOT.TXT").write_bytes(b"local")
        (self.root / "pilot (2).txt").write_bytes(b"other")
        existing = self.root / "另存.mecha"
        existing.write_bytes(original_sample("mecha")[1])
        selected = [item("pilot"), item("机甲", "mecha", number=2)]
        self.api.post.return_value = response(self.data)
        for _ in range(2):
            cloud.restore(self.api, self.uid, selected, self.root)
        self.api.post.assert_called_once_with("/api/me/cloud/restore", {"expected_user_id": self.uid, "id": 1})
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()},
                         {"PILOT.TXT": b"local", "pilot (2).txt": b"other", "pilot (3).txt": self.data,
                          existing.name: original_sample("mecha")[1]})

    def test_existing_reference_rechecks_permission_and_never_buys_or_overwrites(self):
        old = self.root / "old.txt"
        old.write_bytes(self.data)
        self.api.post.side_effect = [{"status": s} for s in ("payment", "denied", "unavailable")] + [
            response(self.data)]
        for result in ("跳过", "跳过", "跳过", "已有"):
            lines = cloud.restore(self.api, self.uid, [item(reference=True)], self.root)
            self.assertTrue(lines[0].startswith(result), lines)
        self.assertEqual(self.api.post.call_args_list, [
            call("/api/me/cloud/restore", {"expected_user_id": self.uid, "id": 1})] * 4)
        self.assertEqual(list(self.root.iterdir()), [old])
        self.assertEqual(old.read_bytes(), self.data)

    def test_bad_payload_and_wrong_fingerprint_never_create_files(self):
        for result in ({"status": "ok", "data": "!!"}, response(b"broken"), response(original_sample("mecha")[1]),
                       {"status": "ok"}, {"status": "unknown"}):
            self.api.post.return_value = result
            self.assertTrue(cloud.restore(self.api, self.uid, [item()], self.root)[0].startswith("失败"))
        self.api.post.return_value = response(self.data)
        other = dict(item(), fingerprint="0" * 32)
        self.assertTrue(cloud.restore(self.api, self.uid, [other], self.root)[0].startswith("失败"))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_remote_names_never_select_a_path_or_device(self):
        self.api.post.return_value = response(self.data)
        for number, name in enumerate(("CON", "LPT¹.log", "COM0", "NUL.txt", r"..\..\test", "C:/bad:name")):
            destination = self.root / str(number)
            destination.mkdir()
            lines = cloud.restore(self.api, self.uid, [item(name)], destination)
            self.assertTrue(lines[0].startswith("完成"), lines)
            target, = destination.iterdir()
            self.assertEqual(target.suffix, ".txt")
            self.assertNotIn(":", target.name)
            self.assertEqual(target.read_bytes(), self.data)
            if number < 4:
                self.assertTrue(target.name.startswith("_"))

    def test_new_file_created_during_publish_is_preserved_and_temp_files_removed(self):
        publish = cloud.paths.publish_new_file

        def racing_write(tmp, path):
            if path.name == "物流.txt":
                path.write_bytes(b"created by user")
            publish(tmp, path)

        self.api.post.return_value = response(self.data)
        with patch.object(cloud.paths, "publish_new_file", side_effect=OSError("disk full")):
            self.assertTrue(cloud.restore(self.api, self.uid, [item()], self.root)[0].startswith("失败"))
        self.assertEqual(list(self.root.iterdir()), [])
        with patch.object(cloud.paths, "publish_new_file", racing_write):
            cloud.restore(self.api, self.uid, [item()], self.root)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()},
                         {"物流.txt": b"created by user", "物流 (2).txt": self.data})

    def test_directory_link_changed_during_download_is_rejected(self):
        self.api.post.return_value = response(self.data)
        with patch.object(cloud.paths, "is_link_or_junction",
                          side_effect=lambda p: p == self.root and self.api.post.called):
            lines = cloud.restore(self.api, self.uid, [item()], self.root)
        self.assertTrue(lines[0].startswith("失败"))
        self.assertEqual(list(self.root.iterdir()), [])
