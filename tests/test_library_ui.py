"""用独立 Qt 进程跑完整的备份、恢复和切回原库流程。"""

import errno
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, closing
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(find_spec("PySide6"), "需要 PySide6")
class LibraryUiTest(unittest.TestCase):
    def test_database_only_export_is_complete_without_hardlinks(self):
        from dspm.desktop.library import _database_copy
        from dspm.store import Store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = Store(root / "dspm.db")
            copy = root / "仅数据库 #1%.db"
            with source.conn() as db:
                db.execute("INSERT INTO settings (key, value) VALUES ('example', 'persist')")
                db.commit()
                with patch("dspm.paths.os.link", side_effect=OSError(errno.ENOTSUP, "unsupported")):
                    _database_copy(root, copy)
            with closing(sqlite3.connect(copy)) as db:
                self.assertEqual(db.execute("SELECT value FROM settings WHERE key='example'").fetchone(),
                                 ("persist",))
            with self.assertRaises(FileExistsError):
                _database_copy(root, copy)
            self.assertFalse(list(root.glob(".dspm-*")))

    def test_database_export_failure_preserves_concurrent_file(self):
        from dspm.desktop.library import _database_copy

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dest = root / "snapshot.db"

            def unavailable(*args, **kwargs):
                dest.write_bytes(b"other")
                raise sqlite3.OperationalError("source unavailable")

            with patch.object(sqlite3, "connect", side_effect=unavailable):
                with self.assertRaises(sqlite3.OperationalError):
                    _database_copy(root, dest)
            self.assertEqual(dest.read_bytes(), b"other")
            self.assertFalse(list(root.glob(".dspm-*")))

    def test_database_only_export_rejects_empty_source(self):
        from dspm.backup import BackupError
        from dspm.desktop.library import _database_copy

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "dspm.db").touch()
            dest = root / "snapshot.db"
            with self.assertRaises(BackupError):
                _database_copy(root, dest)
            self.assertFalse(dest.exists())
            self.assertFalse(list(root.glob(".dspm-*")))

    def test_library_cannot_mix_database_or_originals_from_other_folder(self):
        from dspm.backup import BackupError
        from dspm.desktop.library import _database_copy, check_library
        from dspm.store import Store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            other = root / "另一份库"
            Store(other / "dspm.db")
            (other / "uploads").mkdir()
            (root / "uploads").mkdir()
            try:
                (root / "dspm.db").symlink_to(other / "dspm.db")
            except OSError as exc:
                self.skipTest(f"当前系统不能创建符号链接：{exc}")
            with self.assertRaises(OSError):
                check_library(root)
            with self.assertRaises(BackupError):
                _database_copy(root, root / "copy.db")
            self.assertFalse((root / "copy.db").exists())
            (root / "dspm.db").unlink()
            Store(root / "dspm.db")
            (root / "uploads").rmdir()
            (root / "uploads").symlink_to(other / "uploads", target_is_directory=True)
            with self.assertRaises(OSError):
                check_library(root)

    def test_moved_library_is_not_recreated_as_empty_on_switch(self):
        self._switch_to_missing_library(move_original=False)

    def test_restore_does_not_follow_selected_directory_link(self):
        from dspm.backup import BackupError, create_backup
        from dspm.desktop import library
        from dspm.store import Store

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source, archive = root / "原库", root / "原库.zip"
            target, link = root / "其他目录", root / "所选目录"
            target.mkdir()
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"当前系统不能创建符号链接：{exc}")
            Store(source / "dspm.db")
            create_backup(source, archive)
            panel = SimpleNamespace(w=SimpleNamespace(data_dir=source))
            with (patch.object(library.QFileDialog, "getOpenFileName", return_value=(str(archive), "")),
                  patch.object(library.QFileDialog, "getExistingDirectory", return_value=str(link)),
                  patch.object(library, "run_operation") as run):
                library.LibraryPanel._restore(panel)
                with self.assertRaises(BackupError):
                    run.call_args.args[3](None)
            self.assertTrue(link.is_symlink())
            self.assertEqual(list(target.iterdir()), [])

    def test_missing_original_is_not_recreated_after_failed_switch(self):
        self._switch_to_missing_library(move_original=True)

    def _switch_to_missing_library(self, move_original):
        from dspm.desktop import main
        from dspm.store import Store

        with tempfile.TemporaryDirectory() as td:
            source = Path(td).resolve() / "原库"
            target = source.parent / "移动前"
            for path in (source, target):
                Store(path / "dspm.db")
                (path / "uploads").mkdir()
            visits = []

            def run(app, path, port):
                visits.append(path)
                if len(visits) == 1:
                    main.check_library(target)
                    target.rename(target.with_name("已移走"))
                    if move_original:
                        source.rename(source.with_name("原库已移走"))
                    return 0, target
                return 0, None

            with (patch.object(main, "QApplication"), patch.object(main, "apply_theme"),
                  patch.object(main, "_run_library", side_effect=run),
                  patch.object(main.QMessageBox, "warning") as warning):
                self.assertEqual(main._main(["--data-dir", str(source)]), 1 if move_original else 0)
            self.assertTrue(warning.called)
            self.assertEqual(visits, [source] if move_original else [source, source])
            self.assertFalse(target.exists())

    def test_backup_restore_and_reopen(self):
        # main() 会创建 QApplication 并多次进入事件循环，不能复用其他测试的实例。
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, USERPROFILE=home, LOCALAPPDATA=home,
                       APPDATA=home, TMPDIR=home, TMP=home, TEMP=home, PYTHONPATH=str(ROOT),
                       QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8", PYTHONOPTIMIZE="0",
                       NO_PROXY="127.0.0.1", no_proxy="127.0.0.1",
                       DSPM_DATA=home, DSP_GAME_DIR="", DSPM_UPDATE_URL="")
            result = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--probe"],
                cwd=ROOT, env=env, timeout=40, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def _exercise(root):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton
    from shiboken6 import isValid

    from dspm import dysonmod, paths
    from dspm.desktop import main
    from dspm.desktop.app import MainWindow
    from dspm.desktop.library import LibraryPanel

    original, restored, archive = root / "原库", root / "副本", root / "备份.zip"
    restored.mkdir()
    fixture = (ROOT / "tests" / "fixtures" / "blueprint1.txt").read_text(encoding="utf-8")
    opened, servers = [], []
    start_server, show_box = main.create_server, QMessageBox.exec

    def start(*args, **kwargs):
        if servers:
            assert servers[-1].socket.fileno() == -1, "切换时旧服务仍在监听"
        servers.append(start_server(*args, **kwargs))
        return servers[-1]

    def click(panel, name):
        next(b for b in panel.findChildren(QPushButton) if b.text() == name).click()

    def schedule(ms, widget, callback):
        # Qt 6.5 只支持双参数形式，切换库后跳过已关闭或销毁的控件。
        QTimer.singleShot(ms, lambda: callback() if isValid(widget) and widget.isVisible() else None)

    def saved(panel, title, message):
        assert title == "完整备份已保存" and archive.is_file(), message
        # 当前库和库内子目录都必须在启动后台恢复前被拒绝。
        with patch.object(QMessageBox, "warning") as warning, patch("dspm.desktop.library.run_operation") as run:
            for path in (original, original / "uploads"):
                with patch.object(QFileDialog, "getExistingDirectory", return_value=str(path)):
                    click(panel, "从备份恢复…")
            assert warning.call_count == 2
            run.assert_not_called()
        # 让原库和快照可区分，防止只切换了窗口上的目录名。
        panel.w.backend.store.update_blueprint(1, title="备份后修改")
        schedule(0, panel, lambda: click(panel, "从备份恢复…"))

    def confirm(box):
        destination = restored if len(opened) == 1 else original
        assert str(destination) in box.text(), box.text()
        assert box.defaultButton().text() == "留在当前库"
        yes = next(b for b in box.buttons() if b.text() == "现在打开")
        schedule(0, yes, yes.click)
        return show_box(box)

    def ready(win):
        if win.catalog_page.request.loading:
            schedule(10, win, lambda: ready(win))
            return
        assert win.backend.data_dir == win.data_dir
        assert Path(win.api.cookie_path).parent == win.data_dir
        win.show_page("settings")
        panel = win.settings_page.findChild(LibraryPanel)
        assert panel is not None
        if len(opened) == 1:
            win.set_user(win.api.setup_admin("owner", "管理员", "secret1")["user"])
            win.set_unit_pref("sec")
            win.api.post("/api/blueprints", {"category": "工厂", "text": fixture, "title": "备份时版本"})
            click(panel, "完整备份…")
        elif len(opened) == 2:
            assert win.data_dir == restored and win.user is None and not win.needs_setup
            assert win.unit_pref == "min" and win.api.blueprint(1)["title"] == "备份时版本"
            win.api.login("owner", "secret1")
            assert win.api.get_raw("/api/blueprints/1/download").decode() == fixture.strip()
            click(panel, "打开其他蓝图库…")
        else:
            assert win.data_dir == original and win.user["username"] == "owner"
            assert win.unit_pref == "sec" and win.api.blueprint(1)["title"] == "备份后修改"
            win.close()

    def open_window(*args):
        win = MainWindow(*args)
        win.announcement.stop()
        opened.append(win.data_dir)
        schedule(0, win, lambda: ready(win))
        return win

    def fail(*exc):
        sys.__excepthook__(*exc)
        QApplication.exit(1)

    def unexpected_warning(_, title, message):
        raise AssertionError(f"{title} {message}")

    with ExitStack() as stack:
        mock = stack.enter_context
        mock(patch.object(sys, "excepthook", fail))
        mock(patch.object(dysonmod, "init_protocol_dir"))
        mock(patch.object(dysonmod, "is_plugin_installed", return_value=False))
        mock(patch.object(paths, "find_game_dir", return_value=None))
        mock(patch.object(paths, "documents_dir", return_value=root / "Documents"))
        mock(patch.object(paths, "is_game_running", return_value=False))
        mock(patch("urllib.request.urlopen", side_effect=AssertionError("不应访问外网")))
        mock(patch.object(main, "create_server", start))
        mock(patch.object(main, "MainWindow", open_window))
        mock(patch.object(QFileDialog, "getSaveFileName", return_value=(str(archive.with_suffix("")), "")))
        mock(patch.object(QFileDialog, "getOpenFileName", return_value=(str(archive), "")))
        mock(patch.object(QFileDialog, "getExistingDirectory", side_effect=[str(restored), str(original)]))
        mock(patch.object(QMessageBox, "information", saved))
        mock(patch.object(QMessageBox, "warning", unexpected_warning))
        mock(patch.object(QMessageBox, "exec", confirm))
        status = main.main(["--data-dir", str(original)])
    assert status == 0 and opened == [original, restored, original], (status, opened)
    assert len(servers) == 3 and servers[-1].socket.fileno() == -1


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        with tempfile.TemporaryDirectory() as directory:
            _exercise(Path(directory).resolve())
    else:
        unittest.main()
