import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dspm import sample_library, sync
from dspm.originals import read_original
from dspm.store import Store


class SampleLibraryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        local = self.root / "已有库"
        local.mkdir()
        self.sentinel = local / "dspm.db"
        self.sentinel.write_bytes(b"existing library")
        for change in (patch.dict(os.environ, DSPM_DATA=str(local), DSP_GAME_DIR=str(local)),
                       patch.object(tempfile, "tempdir", str(self.root))):
            change.start()
            self.addCleanup(change.stop)

    def test_originals_purposes_and_filter(self):
        data = sample_library.create_sample_library()
        db = Store(data / "dspm.db")
        self.assertEqual(db.count_users(), 0)
        items = db.list_blueprints(category="功能测试")["items"]
        self.assertCountEqual([x["file_name"] for x in items], sample_library.SAMPLES)
        self.assertEqual(len({x["description"] for x in items}), 5)
        self.assertEqual(len(list((data / "uploads").iterdir())), 5)
        for item in items:
            self.assertTrue(item["title"].startswith("【测试】"))
            self.assertTrue(item["description"].startswith("测试目的："))
            self.assertEqual(item["price"], 0)
            original = (sample_library.FIXTURES / item["file_name"]).read_bytes()
            if item["kind"] != "mecha":
                original = original.decode("utf-8-sig").strip().encode("utf-8")
            self.assertEqual(read_original(data / "uploads", item), original)
        sphere, = db.list_blueprints(kind="dyson_sphere", dyson_equivalent="42")["items"]
        self.assertEqual(sphere["dyson_equivalent_source"], "title")

    def test_each_run_has_separate_storage_and_sync_target(self):
        first = sample_library.create_sample_library()
        marker = first / "keep.txt"
        marker.write_bytes(b"keep")
        second = sample_library.create_sample_library()
        self.assertNotEqual(first.parent, second.parent)
        for data in (first, second):
            self.assertEqual(data.parent.parent, self.root)
            locations = sync.get_locations(data, strict=True)
            self.assertTrue(locations["exists"])
            self.assertEqual(Path(locations["blueprint_dir"]), data.parent / "game" / "Blueprint")
        self.assertEqual(marker.read_bytes(), b"keep")
        self.assertEqual(self.sentinel.read_bytes(), b"existing library")

    def test_only_named_fixtures_and_no_partial_library(self):
        samples = self.root / "样例"
        samples.mkdir()
        for name in sample_library.SAMPLES:
            shutil.copyfile(sample_library.FIXTURES / name, samples / name)
        with patch.object(sample_library, "FIXTURES", samples):
            (samples / "other.mecha").write_bytes(b"DSPMechaAppearance extra")
            data = sample_library.create_sample_library()
            self.assertEqual(Store(data / "dspm.db").list_blueprints()["total"], 5)
            (samples / "blueprint1.txt").write_bytes(b"BLUEPRINT:broken")
            with self.assertRaises(ValueError):
                sample_library.create_sample_library()
            self.assertEqual(list(self.root.glob("DSPM-test-*")), [data.parent])
            self.assertEqual(self.sentinel.read_bytes(), b"existing library")
