"""维护者离线整理官方初始库。只读取指定的便携备份，永不更新在用库。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .backup import BackupError, create_backup, restore_backup
from .kinds import RETIRED_CATEGORIES
from .paths import publish_new_file


def _inspect(db):
    db.execute("PRAGMA trusted_schema=OFF")
    # 兼容批量导入时指定初始管理员的库。不能用管理员身份代替逐图来源确认。
    accounts = db.execute("SELECT id, level FROM users LIMIT 2").fetchall()
    if len(accounts) > 1 or (accounts and accounts[0][1] != 1):
        raise BackupError("初始库须无账号或仅含初始管理员。")
    admin = accounts[0][0] if accounts else None
    # 禁止从混合库剥离用户数据。含收藏、订阅、购买、版本、裁决或未知关联的库均停止。
    allowed = {"users", "blueprints", "blueprint_previews", "settings", "shop_items", "tag_views", "sqlite_sequence"}
    for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if name not in allowed:
            quoted = name.replace('"', '""')
            if db.execute(f'SELECT 1 FROM "{quoted}" LIMIT 1').fetchone():
                raise BackupError("发现业务记录或未知数据，请提供独立的官方初始库备份。")
    if db.execute("SELECT 1 FROM blueprint_previews p LEFT JOIN blueprints b ON p.blueprint_id=b.id"
                  " WHERE b.id IS NULL LIMIT 1").fetchone():
        raise BackupError("发现无所属蓝图的预览，请先核对来源。")

    items = {}
    remove = []
    for bid, fp, category, author, uploader in db.execute(
            "SELECT id,fingerprint,category,author_id,uploader_id FROM blueprints ORDER BY id"):
        if author not in (None, admin) or uploader not in (None, admin):
            raise BackupError("库中含非初始管理员的投稿，请先核对来源。")
        items[bid] = fp
        if category in RETIRED_CATEGORIES:
            remove.append({"id": bid, "category": category, "fingerprint": fp})
    return items, remove, bool(accounts)


def prepare(archive: Path, *, approved: Path | None = None, output: Path | None = None) -> dict:
    """默认只预览。两个选项齐全且指纹逐一匹配后，才生成另一个可恢复的 ZIP。"""
    if (approved is None) != (output is None):
        raise BackupError("生成副本须同时指定已核准的指纹清单和新备份文件名。")
    if output is not None and (output.exists() or output.is_symlink()):
        raise BackupError("目标已存在，不会覆盖原备份或其他文件。")
    with tempfile.TemporaryDirectory(dir=output.parent if output else None) as tmp:
        work = Path(tmp)
        source = work / "source"
        restore_backup(archive, source)
        with closing(sqlite3.connect(source / "dspm.db")) as db, db:
            items, remove, admin = _inspect(db)
            report = {"before": len(items), "after": len(items) - len(remove),
                      "contains_admin": admin, "remove": remove, "verified_copy": False}
            if output is None:
                return report
            lines = [line.strip().upper() for line in approved.read_text(encoding="utf-8-sig").splitlines()
                     if line.strip()]
            if not remove or sorted(lines) != sorted(row["fingerprint"].upper() for row in remove):
                raise BackupError("候选为空或与核准指纹清单不一致，未生成副本。")
            ids = [(row["id"],) for row in remove]
            db.executemany("DELETE FROM blueprint_previews WHERE blueprint_id=?", ids)
            db.executemany("DELETE FROM blueprints WHERE id=?", ids)
            for bid, in ids:
                del items[bid]

        # 备份器仅打包保留行引用的原件。保留输入 ZIP 供回滚，连临时目录中也不手工删原件。
        candidate = work / "candidate.zip"
        create_backup(source, candidate)
        verify = work / "verify"
        restore_backup(candidate, verify)
        with closing(sqlite3.connect(verify / "dspm.db")) as db:
            if _inspect(db) != (items, [], admin):
                raise BackupError("新备份的蓝图清单核对失败，未发布。")
        publish_new_file(candidate, output)
        report["verified_copy"] = True
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="维护者确认的官方初始库 ZIP 副本")
    parser.add_argument("--approved", type=Path, help="已审核的待移除蓝图指纹，每行一个")
    parser.add_argument("--output", type=Path, help="新的备份 ZIP，省略两个选项仅预览")
    args = parser.parse_args()
    try:
        report = prepare(args.archive, approved=args.approved, output=args.output)
    except (BackupError, OSError, sqlite3.Error, UnicodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
