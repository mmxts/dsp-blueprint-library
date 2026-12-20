"""路径检测 / path.txt / 迁移的离线测试（不碰真实游戏目录）。"""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dspm import migrate, paths  # noqa: E402


def make_fake_game(base: Path):
    """假游戏目录 + 假文档目录 + 旧数据。返回 (game_dir, docs_dir, old_data_root)。"""
    game = base / "game"
    (game / "Configs").mkdir(parents=True)
    (game / "DSPGAME.exe").write_bytes(b"MZ fake")
    docs = base / "docs"
    data = docs / "Dyson Sphere Program"
    (data / "Blueprint" / "sub").mkdir(parents=True)
    (data / "Blueprint" / "a.txt").write_text("BLUEPRINT:aaaa", encoding="utf-8")
    (data / "Blueprint" / "sub" / "b.txt").write_text("BLUEPRINT:bbbb", encoding="utf-8")
    (data / "Save").mkdir()
    (data / "Save" / "s1.sav").write_bytes(b"save-data")
    (data / "Customize").mkdir()
    (data / "Customize" / "c.txt").write_bytes(b"custom")
    (game / "Configs" / "path.txt").write_text(str(docs), encoding="utf-8")
    # 给 Windows 的临目录用 Path.replace / 路径写法
    return game, docs, data


class PathsTest(unittest.TestCase):
    def test_default_without_path_txt(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game = base / "game"
            (game / "Configs").mkdir(parents=True)
            loc = paths.resolve_blueprint_dir(game, documents_root=base / "docs")
            self.assertEqual(loc.source, "default")
            self.assertEqual(Path(loc.blueprint_dir),
                             (base / "docs" / "Dyson Sphere Program" / "Blueprint").resolve())
            self.assertFalse(loc.exists)

    def test_path_txt_override(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            custom = base / "H盘数据"
            (custom / "Dyson Sphere Program" / "Blueprint").mkdir(parents=True)
            (game / "Configs" / "path.txt").write_text(str(custom) + "\n", encoding="utf-8")
            loc = paths.resolve_blueprint_dir(game, documents_root=base / "docs")
            self.assertEqual(loc.source, "path.txt")
            self.assertEqual(Path(loc.blueprint_dir),
                             (custom / "Dyson Sphere Program" / "Blueprint"))
            self.assertEqual(loc.override_raw, str(custom))
            self.assertTrue(loc.exists)

    def test_path_txt_direct_data_root(self):
        """迁移工具直接把数据目录写进 path.txt 也能认。"""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            (game / "Configs" / "path.txt").write_text(str(data), encoding="utf-8")
            loc = paths.resolve_blueprint_dir(game, documents_root=base / "docs")
            self.assertEqual(Path(loc.blueprint_dir), data / "Blueprint")

    def test_manual_override_wins(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            manual = base / "手选"
            manual.mkdir()
            loc = paths.resolve_blueprint_dir(
                game, documents_root=base / "docs", manual_blueprint_dir=manual)
            self.assertEqual(loc.source, "manual")
            self.assertEqual(loc.blueprint_dir, str(manual))

    def test_read_path_txt_handles_bom_and_quotes(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "game"
            (game / "Configs").mkdir(parents=True)
            (game / "Configs" / "path.txt").write_bytes(
                "\ufeff  \"D:\\My Data\"  \n".encode("utf-8"))
            self.assertEqual(paths.read_path_txt(game), "D:\\My Data")
            (game / "Configs" / "path.txt").write_text("   \n", encoding="utf-8")
            self.assertIsNone(paths.read_path_txt(game))

    def test_backup_and_write(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "game"
            (game / "Configs").mkdir(parents=True)
            (game / "Configs" / "path.txt").write_text("OLD", encoding="utf-8")
            backup = paths.backup_and_write_path_txt(game, "NEW")
            self.assertIsNotNone(backup)
            self.assertEqual(Path(backup).read_text(encoding="utf-8"), "OLD")
            self.assertEqual((game / "Configs" / "path.txt").read_text(encoding="utf-8"), "NEW")
            backup2 = paths.backup_and_write_path_txt(game, None)
            self.assertEqual(Path(backup2).read_text(encoding="utf-8"), "NEW")
            self.assertIsNone(paths.read_path_txt(game))


class MigrateTest(unittest.TestCase):
    def test_migrate_success(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            new_home = base / "新位置"
            rep = migrate.migrate_blueprint_dir(game, new_home, ignore_running_game=True)
            new_data = new_home / "Dyson Sphere Program"
            self.assertEqual(Path(rep.new_blueprint_dir), new_data / "Blueprint")
            self.assertTrue((new_data / "Blueprint" / "sub" / "b.txt").is_file())
            self.assertTrue((new_data / "Save" / "s1.sav").is_file())
            self.assertTrue((new_data / "Customize" / "c.txt").is_file())
            # path.txt 改了，备份还在
            self.assertEqual((game / "Configs" / "path.txt").read_text(encoding="utf-8"),
                             str(new_home))
            self.assertTrue(Path(rep.path_backup).exists())
            # 旧的还在
            self.assertTrue((data / "Blueprint" / "a.txt").is_file())
            # 回读生效目录
            loc = paths.resolve_blueprint_dir(game, documents_root=base / "docs")
            self.assertEqual(Path(loc.blueprint_dir), new_data / "Blueprint")
            # 再搬一次同位置会拒绝
            with self.assertRaises(migrate.MigrationError):
                migrate.migrate_blueprint_dir(game, new_home, ignore_running_game=True)

    def test_target_not_empty(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            target = base / "occupied"
            (target / "Dyson Sphere Program" / "x").mkdir(parents=True)
            with self.assertRaises(migrate.MigrationError) as cm:
                migrate.migrate_blueprint_dir(game, target, ignore_running_game=True)
            self.assertIn("已经有内容", str(cm.exception))
            self.assertEqual(paths.read_path_txt(game), str(docs))

    def test_nested_target_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            with self.assertRaises(migrate.MigrationError):
                migrate.migrate_blueprint_dir(
                    game, data / "Blueprint" / "inside", ignore_running_game=True)

    def test_game_running_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            with mock.patch.object(migrate, "is_game_running", return_value=True):
                with self.assertRaises(migrate.MigrationError) as cm:
                    migrate.migrate_blueprint_dir(game, base / "new")
                self.assertIn("正在运行", str(cm.exception))

    def test_rollback_when_verify_fails(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            game, docs, data = make_fake_game(base)
            real = paths.resolve_blueprint_dir
            calls = {"n": 0}

            def bad_resolve(*a, **k):
                calls["n"] += 1
                if calls["n"] >= 2:
                    raise RuntimeError("假装回读失败")
                return real(*a, **k)

            before = (game / "Configs" / "path.txt").read_text(encoding="utf-8")
            with mock.patch.object(migrate, "resolve_blueprint_dir", side_effect=bad_resolve):
                with self.assertRaises(migrate.MigrationError):
                    migrate.migrate_blueprint_dir(game, base / "new", ignore_running_game=True)
            self.assertEqual((game / "Configs" / "path.txt").read_text(encoding="utf-8"), before)
            self.assertFalse((base / "new" / "Dyson Sphere Program").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
