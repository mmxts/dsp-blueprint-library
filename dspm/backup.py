"""蓝图库便携备份。只带 SQLite 快照和它引用的原件，不复制本机运行目录。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
import zlib
from contextlib import closing, contextmanager
from pathlib import Path, PurePath
from time import monotonic

from . import personal
from .bpcheck import MAX_TEXT_BYTES
from .kinds import KIND_EXT
from .originals import validate_original
from .paths import publish_new_file

_DB = "dspm.db"
_MANIFEST = "manifest.json"
_FORMAT = "dspm-library"
_VERSION = 1
_UPLOAD = re.compile(r"uploads/(?:[0-9A-F]{32}\.txt|[0-9A-F]{64}\.mecha)")
_LOCAL_SETTINGS = "key NOT IN ('formal_release_at', 'level_names') OR key IS NULL"
_LOCK_TIMEOUT = 15


class BackupError(Exception):
    """备份或恢复未完成，可直接显示给用户。"""


@contextmanager
def _workdir(destination: Path, action: str):
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".dspm-", dir=destination.parent) as tmp:
            yield Path(tmp)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, EOFError, NotImplementedError) as exc:
        raise BackupError(f"{action}失败，压缩包不受支持、不完整或已损坏。") from exc
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise BackupError(f"{action}失败，备份清单或文件名格式错误。") from exc
    except sqlite3.Error as exc:
        raise BackupError(f"{action}失败，数据库无法读取或格式不兼容：{exc}") from exc
    except (OSError, ValueError) as exc:
        raise BackupError(f"{action}失败：{exc}") from exc


def sqlite_uri(path: PurePath) -> str:
    """SQLite 的 file: URI 需要空主机名，UNC 的双斜杠应属于路径。"""
    uri = path.as_uri()
    if uri.startswith("file://") and not uri.startswith("file:///"):
        return "file:////" + uri.removeprefix("file://")
    return uri


def _check_database(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA trusted_schema=OFF")
    if db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",):
        raise BackupError("数据库完整性校验失败。")
    # SQLite 认为零字节文件是有效空库，不能把它当作蓝图库备份成功。
    try:
        db.execute("SELECT id, username, password_hash FROM users LIMIT 0")
        db.execute("SELECT id, fingerprint FROM blueprints LIMIT 0")
    except sqlite3.OperationalError as exc:
        raise BackupError("数据库缺少有效的账号表或蓝图表。") from exc


def copy_database_snapshot(source: Path, db: sqlite3.Connection) -> None:
    """复制至新建的暂存数据库。原始快照仍含登录会话和本机状态。"""
    if not source.is_file() or source.resolve() != source:
        raise BackupError("找不到蓝图库数据库 dspm.db，或它指向了其他位置。")
    deadline = monotonic() + _LOCK_TIMEOUT

    def check_lock(status, remaining, total):
        # backup() 会无限重试 SQLITE_BUSY / SQLITE_LOCKED，Python 3.10 未导出这两个常量。
        if status in (5, 6) and monotonic() >= deadline:
            raise BackupError("数据库持续被占用，请结束其他写入后重试。")

    with closing(sqlite3.connect(sqlite_uri(source) + "?mode=ro", uri=True, timeout=0.25)) as original:
        original.backup(db, progress=check_lock)
    db.execute("PRAGMA journal_mode=DELETE")
    _check_database(db)


def _database(path: Path, source: Path | None = None) -> dict:
    """备份时只修改临时副本。恢复时以只读方式核对同一套约束。"""
    uri = sqlite_uri(path.absolute()) + ("?mode=rwc" if source else "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if source:
            copy_database_snapshot(source, db)
        else:
            _check_database(db)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('view', 'trigger')"
                      " OR sql LIKE 'CREATE VIRTUAL TABLE%' LIMIT 1").fetchone():
            raise BackupError("数据库含有无法识别的视图、触发器或虚拟表。")
        for query in ("SELECT user_id, blueprint_id FROM subscriptions",
                      "SELECT blueprint_id, data FROM blueprint_previews"):
            db.execute(query + " LIMIT 0")
        old_password = any(col[1] == "initial_password" for col in db.execute("PRAGMA table_info(users)"))
        # 旧库可能没有浏览记录表。收藏随账号迁移，访问记录仅保留在本机。
        history = db.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                             " AND name='blueprint_history' COLLATE NOCASE").fetchone()
        if source:
            if db.execute("SELECT 1 FROM settings WHERE key='beta_until'").fetchone():
                raise BackupError("临时灰测库不能导出整库备份。")
            with db:
                db.execute("DELETE FROM sessions")
                db.execute("DELETE FROM audit_log")
                db.execute(f"DELETE FROM settings WHERE {_LOCAL_SETTINGS}")
                if history:
                    db.execute("DELETE FROM blueprint_history")
                if old_password:
                    db.execute("UPDATE users SET initial_password='' WHERE initial_password<>''")
            db.execute("VACUUM")  # 清除空闲页里残留的会话和旧密码。
        elif (db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone()
              or db.execute("SELECT 1 FROM audit_log LIMIT 1").fetchone()
              or db.execute(f"SELECT 1 FROM settings WHERE {_LOCAL_SETTINGS} LIMIT 1").fetchone()
              or (history and db.execute("SELECT 1 FROM blueprint_history LIMIT 1").fetchone())
              or (old_password and db.execute(
                  "SELECT 1 FROM users WHERE initial_password<>'' LIMIT 1").fetchone())):
            raise BackupError("备份包含旧会话、本机设置、浏览历史、日志或明文密码，无法恢复。")

        refs = {}
        for bid, fp, kind, size in db.execute("SELECT id, fingerprint, kind, size_bytes FROM blueprints"):
            if kind not in KIND_EXT or not isinstance(fp, str):
                raise BackupError(f"蓝图 #{bid} 的类型或指纹不合法。")
            name = f"uploads/{fp}{KIND_EXT[kind]}"
            if not _UPLOAD.fullmatch(name) or not isinstance(size, int) or not 0 <= size <= MAX_TEXT_BYTES:
                raise BackupError(f"蓝图 #{bid} 的原件文件名或大小不合法。")
            refs[name] = (kind, size)
        return refs


def _copy_database(src, dst) -> dict:
    digest = hashlib.sha256()
    size = 0
    while chunk := src.read(1024 * 1024):
        dst.write(chunk)
        digest.update(chunk)
        size += len(chunk)
    return {"size": size, "sha256": digest.hexdigest()}


def _metadata(content: bytes) -> dict:
    return {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def _summary(files: dict) -> dict:
    return {"blueprints": len(files) - 1, "files": len(files),
            "bytes": sum(item["size"] for item in files.values())}


def create_backup(data_dir, destination, *, progress=None) -> dict:
    """备份到新的 ZIP 文件。进度和返回值包含数据库，不计清单，字节数按未压缩大小统计。"""
    dest = Path(destination)
    if dest.exists() or dest.is_symlink():
        raise BackupError("备份文件已存在，请换一个文件名。")
    with _workdir(dest, "备份") as tmp:
        root = Path(data_dir).resolve()
        snapshot = tmp / _DB
        refs = _database(snapshot, root / _DB)
        total = len(refs) + 1
        if progress:
            progress(0, total)
        archive = tmp / "library.zip"
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
            with snapshot.open("rb") as src, zf.open(_DB, "w", force_zip64=True) as dst:
                files = {_DB: _copy_database(src, dst)}
            if progress:
                progress(1, total)
            for name, ref in refs.items():
                path = root / name
                if not path.is_file() or path.resolve() != path:
                    raise BackupError(f"蓝图原件缺失或指向其他位置：{name}")
                with path.open("rb") as src:
                    data = src.read(MAX_TEXT_BYTES + 1)
                validate_original(name, data, *ref)
                zf.writestr(name, data)
                files[name] = _metadata(data)
                if progress:
                    progress(len(files), total)
            manifest = {"format": _FORMAT, "version": _VERSION, "files": files}
            zf.writestr(_MANIFEST, json.dumps(manifest, separators=(",", ":")))
        publish_new_file(archive, dest)
        return _summary(files)


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise BackupError("备份清单存在重复字段。")
    return obj


def _read_manifest(zf: zipfile.ZipFile) -> dict:
    entries = {}
    for entry in zf.infolist():
        name = entry.filename
        if (name != entry.orig_filename or name in entries
                or (name not in (_MANIFEST, _DB) and not _UPLOAD.fullmatch(name))
                or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                or entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or (name.startswith("uploads/") and entry.file_size > MAX_TEXT_BYTES)):
            raise BackupError(f"备份中有重复、不支持或不安全的文件：{name[:120]}")
        entries[name] = entry
    if _MANIFEST not in entries or _DB not in entries:
        raise BackupError("备份缺少清单或数据库。")
    # 清单仅含格式、版本和每个文件的固定长度文件名、大小、摘要。
    if entries[_MANIFEST].file_size > 1024 + 256 * len(entries):
        raise BackupError("备份清单大小异常。")
    manifest = json.loads(zf.read(_MANIFEST), object_pairs_hook=_unique_keys)
    if (not isinstance(manifest, dict) or manifest.get("format") != _FORMAT
            or type(manifest.get("version")) is not int or manifest["version"] != _VERSION):
        raise BackupError("无法识别备份格式或版本，请使用匹配的蓝图库版本。")
    files = manifest.get("files")
    if not isinstance(files, dict) or files.keys() != entries.keys() - {_MANIFEST}:
        raise BackupError("备份内容与清单的文件列表不一致。")
    for name, meta in files.items():
        if (not isinstance(meta, dict) or type(meta.get("size")) is not int
                or meta["size"] != entries[name].file_size or not isinstance(meta.get("sha256"), str)
                or not re.fullmatch("[0-9a-f]{64}", meta["sha256"])):
            raise BackupError(f"备份清单中的文件大小或摘要不合法：{name}")
    return files


def _require_empty(dest: Path) -> None:
    if dest.is_symlink() or (dest.exists() and dest.resolve() != dest.parent.resolve() / dest.name):
        raise BackupError("恢复目录指向其他位置，请直接选择独立的空目录。")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise BackupError("请为恢复选择一个新目录或空目录，已有数据不会被覆盖。")


def restore_backup(archive, destination, *, progress=None) -> dict:
    """在同级临时目录校验全部内容后启用。不会切换运行中的蓝图库。"""
    dest = Path(destination)
    with _workdir(dest, "恢复") as tmp:
        _require_empty(dest)
        stage = tmp / "library"
        stage.mkdir(mode=0o700)
        (stage / "uploads").mkdir()
        with zipfile.ZipFile(archive) as zf:
            files = _read_manifest(zf)
            summary = _summary(files)
            if summary["bytes"] > shutil.disk_usage(tmp).free:
                raise BackupError("恢复位置的磁盘空间不足。")
            if progress:
                progress(0, len(files))
            with zf.open(_DB) as src, (stage / _DB).open("xb") as dst:
                if _copy_database(src, dst) != files[_DB]:
                    raise BackupError("备份数据库校验失败。")
            refs = _database(stage / _DB)
            if refs.keys() != files.keys() - {_DB}:
                raise BackupError("备份中的原件列表与数据库记录不一致。")
            if progress:
                progress(1, len(files))
            # 只使用已核对的数据库原件名，不将压缩包中的路径直接交给解压工具。
            for i, (name, ref) in enumerate(refs.items(), 2):
                data = zf.read(name)
                if _metadata(data) != files[name]:
                    raise BackupError(f"备份原件校验失败：{name}")
                validate_original(name, data, *ref)
                (stage / name).write_bytes(data)
                if progress:
                    progress(i, len(files))
        # 历史及其开关从不进入 ZIP。仅在校验后的暂存副本写入保守的本机初值。
        with closing(sqlite3.connect(stage / _DB)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            personal.pause_restored_history(db)
        _require_empty(dest)
        if os.name == "nt" and dest.exists():
            dest.rmdir()  # Windows 不能用 rename 覆盖一个空目录。
            try:
                stage.rename(dest)
            except OSError:
                dest.mkdir(exist_ok=True)
                raise
        else:
            stage.rename(dest)
        return summary
