"""固定版部署包的边界检查。普通单测不读取 Git 对象或工作区源码。"""

import hashlib
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools import pr1_bundle as bundle


class Pr1BundleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.archive = self.root / "pr1-server.zip"
        self.dest = self.root / "新服务"
        self.files = {
            "dspm/server.py": b"VERSION = 1\n",
            "dspm/desktop/main.py": "# 桌面入口\r\n".encode("utf-8"),
            "dspbp/__init__.py": b"",
        }
        source = patch.object(bundle, "sources", side_effect=self.files.copy)
        source.start()
        self.addCleanup(source.stop)

    def test_pinned_revision_exact_bytes_and_digest(self):
        self.assertEqual(bundle.REVISION, "01366ca2c1c9c58dbbe929cb6566e29f263022e5")
        digest = bundle.build(self.archive)
        self.assertEqual(digest, hashlib.sha256(self.archive.read_bytes()).hexdigest())
        with zipfile.ZipFile(self.archive) as package:
            self.assertCountEqual(package.namelist(), self.files)
            self.assertEqual({name: package.read(name) for name in package.namelist()}, self.files)
        self.assertEqual(bundle.extract(self.archive, self.dest), digest)
        extracted = {path.relative_to(self.dest).as_posix(): path.read_bytes()
                     for path in self.dest.rglob("*") if path.is_file()}
        self.assertEqual(extracted, self.files)

    def test_build_preserves_existing_file(self):
        self.archive.write_bytes(b"existing")
        with self.assertRaises((OSError, ValueError)):
            bundle.build(self.archive)
        self.assertEqual(self.archive.read_bytes(), b"existing")

    def test_extract_requires_a_new_destination(self):
        bundle.build(self.archive)
        self.dest.write_bytes(b"existing")
        with self.assertRaises((OSError, ValueError)):
            bundle.extract(self.archive, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"existing")
        self.dest.unlink()
        self.dest.mkdir()
        with self.assertRaises((OSError, ValueError)):
            bundle.extract(self.archive, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])
        original = self.dest / "dspm" / "server.py"
        original.parent.mkdir()
        original.write_bytes(b"existing")
        with self.assertRaises((OSError, ValueError)):
            bundle.extract(self.archive, self.dest)
        self.assertEqual(original.read_bytes(), b"existing")
        self.assertFalse((self.dest / "dspbp").exists())

    def assert_rejected(self, entries):
        with zipfile.ZipFile(self.archive, "w") as package:
            for name, data in entries:
                entry = zipfile.ZipInfo(name)
                entry.filename = name  # Windows 的 ZipInfo 构造器默认把反斜线替换为斜线。
                package.writestr(entry, data)
        with self.assertRaises((OSError, ValueError)):
            bundle.extract(self.archive, self.dest)
        self.assertFalse(self.dest.exists())

    def test_rejects_modified_missing_unexpected_or_duplicate_entries(self):
        entries = list(self.files.items())
        for case, changed in (
                ("同长度篡改", [(entries[0][0], b"VERSION = 2\n"), *entries[1:]]),
                ("缺失空文件", entries[:-1]),
                ("额外源码", [*entries, ("dspm/extra.py", b"")]),
                ("运行数据", [*entries, ("dspm/data/dspm.db", b"data")]),
                ("重复文件", [*entries, entries[0]])):
            with self.subTest(case=case), warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
                self.assert_rejected(changed)

    def test_rejects_unsafe_paths_without_writing_outside_destination(self):
        outside = self.root / "outside.py"
        outside.write_bytes(b"existing")
        for name in ("../outside.py", "dspm/../../outside.py", r"..\outside.py",
                     outside.as_posix(), "dspm/./server.py", "dspm//server.py",
                     "DSPM/SERVER.PY", "dspm/server.py:extra"):
            with self.subTest(name=name):
                self.assert_rejected([*self.files.items(), (name, b"unexpected")])
                self.assertEqual(outside.read_bytes(), b"existing")
                self.assertEqual(set(self.root.iterdir()), {outside, self.archive})

    def test_truncated_zip_never_creates_a_service(self):
        bundle.build(self.archive)
        self.archive.write_bytes(self.archive.read_bytes()[:12])
        with self.assertRaises((OSError, ValueError)):
            bundle.extract(self.archive, self.dest)
        self.assertFalse(self.dest.exists())
