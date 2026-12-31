"""只在选择本机库后验证本机账号。绝不把本机身份和远程账号编号关联。"""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .. import auth, paths, permissions
from ..backup import sqlite_uri
from ..originals import read_original
from ..kinds import KINDS, upload_path


def check_path(path):
    if (not path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts[1:]) or any(
            paths.is_link_or_junction(part) for part in (*reversed(path.parents), path))):
        raise OSError("不能使用链接路径。")


def _personal_rows(database: Path, username: str, password: str):
    with closing(sqlite3.connect(sqlite_uri(database) + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        account = db.execute("SELECT id,level,password_hash FROM users WHERE username=?",
                             (username.strip(),)).fetchone()
        if (not account or not password or permissions.level_of(dict(account)) == 6
                or not auth.verify_password(password, account["password_hash"])):
            raise ValueError("本机库用户名、密码不正确，或账号无权备份。")
        return db.execute(
            "SELECT b.title, b.fingerprint, b.kind, b.size_bytes, "
            "(b.uploader_id=:uid OR b.author_id=:uid) AS own FROM blueprints b "
            "WHERE b.uploader_id=:uid OR b.author_id=:uid OR EXISTS "
            "(SELECT 1 FROM subscriptions s WHERE s.user_id=:uid AND s.blueprint_id=b.id) "
            "ORDER BY b.id LIMIT 2001", {"uid": account["id"]}).fetchall()


def local_entries(directory: Path, username: str, password: str):
    """先关闭只读库再传输。不读取他人订阅原件、会话、草稿或账号设置。"""
    root = Path(directory)
    try:
        check_path(root)
        root = root.resolve(strict=True)  # 展开 Windows 短路径，再交给原件读取器。
        db, uploads = root / "dspm.db", root / "uploads"
        check_path(db)
        check_path(uploads)
        if not db.is_file() or db.stat().st_nlink > 1 or not uploads.is_dir():
            raise ValueError("请选择包含 dspm.db 和 uploads 的本机蓝图库，不能使用链接。")
        rows = _personal_rows(db, username, password)
    except (sqlite3.Error, OSError, RuntimeError) as exc:
        raise ValueError("本机库无法读取，请检查库版本和文件完整性。") from exc
    if len(rows) > 2000:
        raise ValueError("本机个人库超过 2000 项，请改用手动选择文件分批备份所需项目。")
    for record in rows:
        row = dict(record)
        title, kind, fp = row["title"], row["kind"], row["fingerprint"]
        name = ((title.strip() if isinstance(title, str) else "") or "未命名蓝图")[:100]
        try:
            length = 64 if kind == "mecha" else 32
            if (kind not in KINDS or not isinstance(fp, str) or len(fp) != length
                    or not re.fullmatch("[0-9a-fA-F]+", fp)):
                raise ValueError("记录无效")
            data = None
            if row["own"]:
                source = upload_path(uploads, fp, kind)
                if paths.is_link_or_junction(source) or source.stat().st_nlink > 1:
                    raise OSError("不能读取链接。")
                data = read_original(uploads, row)
            yield name, kind, fp.upper(), data
        except (OSError, RuntimeError, ValueError):
            # 空字节串会由传输层按单项校验失败处理，不能和订阅引用的 None 混用。
            yield name, kind, fp, b""
