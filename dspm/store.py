"""SQLite 数据层。表：users / invites / sessions / blueprints / ratings / subscriptions / usage / settings。

评分口径（2026-12-09 定，2026-12-18 补细则）：
  - 1~5 星，一人一图一条，可改；
  - 排序有三种：评分（贝叶斯平滑）、使用数、综合（权重临时 0.7 / 0.3）；
  - 使用数：一个人对一张图只计一次（由同步回执写入 usage 表）。
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .kinds import kind_label
from .product_data import GROUP_ORDER, PRODUCT_TO_GROUP

K_BAYES = 5.0
PRIOR_MEAN = 3.0
WEIGHT_RATING = 0.7
WEIGHT_USAGE = 0.3
SORTS = ("composite", "rating", "uses", "new")


class StoreError(Exception):
    """用户能看懂的业务错误。"""


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name  TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'member',
    can_upload    INTEGER NOT NULL DEFAULT 0,
    level         INTEGER NOT NULL DEFAULT 5,
    is_author     INTEGER NOT NULL DEFAULT 0,
    claimed_at    INTEGER,
    last_login_at INTEGER,
    first_login_at INTEGER,
    initial_password TEXT NOT NULL DEFAULT '',
    avatar        TEXT NOT NULL DEFAULT '',
    points        INTEGER NOT NULL DEFAULT 0,
    last_checkin_day TEXT NOT NULL DEFAULT '',
    member_until  INTEGER NOT NULL DEFAULT 0,
    member_plan   TEXT NOT NULL DEFAULT '',
    sponsor_since INTEGER NOT NULL DEFAULT 0,
    author_points INTEGER NOT NULL DEFAULT 0,
    author_exp    INTEGER NOT NULL DEFAULT 0,
    bio           TEXT NOT NULL DEFAULT '',
    bilibili_uid  TEXT NOT NULL DEFAULT '',
    equipped      TEXT NOT NULL DEFAULT '{}',
    created_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    code       TEXT PRIMARY KEY,
    note       TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    used_by    INTEGER,
    used_at    INTEGER
);
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blueprints (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint     TEXT NOT NULL UNIQUE,
    title           TEXT NOT NULL,
    author_name     TEXT NOT NULL DEFAULT '佚名',
    author_id       INTEGER,
    uploader_id     INTEGER,
    description     TEXT NOT NULL DEFAULT '',
    category        TEXT NOT NULL DEFAULT '未分类',
    category_path   TEXT NOT NULL DEFAULT '',
    tags            TEXT NOT NULL DEFAULT '',
    file_name       TEXT NOT NULL DEFAULT '',
    game_version    TEXT NOT NULL DEFAULT '',
    data_version    INTEGER NOT NULL DEFAULT 0,
    header_version  TEXT NOT NULL DEFAULT '',
    buildings       INTEGER NOT NULL DEFAULT 0,
    bounds          TEXT NOT NULL DEFAULT '',
    size_bytes      INTEGER NOT NULL DEFAULT 0,
    original_author TEXT NOT NULL DEFAULT '',
    kind            TEXT NOT NULL DEFAULT 'factory',
    price           INTEGER NOT NULL DEFAULT 1,
    final_product   TEXT NOT NULL DEFAULT '',
    per_minute      REAL NOT NULL DEFAULT 0,
    inputs_json     TEXT NOT NULL DEFAULT '[]',
    outputs_json    TEXT NOT NULL DEFAULT '[]',
    status          TEXT NOT NULL DEFAULT 'published',
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blueprints_status ON blueprints(status);
CREATE TABLE IF NOT EXISTS ratings (
    user_id      INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    stars        INTEGER NOT NULL CHECK(stars BETWEEN 0 AND 5),
    created_at   INTEGER NOT NULL,
    updated_at   INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE TABLE IF NOT EXISTS subscriptions (
    user_id      INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    created_at   INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE TABLE IF NOT EXISTS usage (
    user_id      INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    first_at     INTEGER NOT NULL,
    last_at      INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    actor_id INTEGER,
    action   TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS reports (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    blueprint_id   INTEGER NOT NULL,
    reporter_id    INTEGER,
    reporter_name  TEXT NOT NULL DEFAULT '',
    reporter_level INTEGER NOT NULL DEFAULT 5,
    reason         TEXT NOT NULL DEFAULT '',
    detail         TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'open',
    created_at     INTEGER NOT NULL,
    resolved_at    INTEGER,
    resolved_by    INTEGER,
    new_blueprint_id INTEGER,
    new_version_at INTEGER,
    reporter_ack_at INTEGER
);
CREATE TABLE IF NOT EXISTS arbitration_cases (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id      INTEGER NOT NULL,
    blueprint_id   INTEGER NOT NULL,
    new_blueprint_id INTEGER,
    author_id      INTEGER,
    title          TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'open',
    created_at     INTEGER NOT NULL,
    closed_at      INTEGER
);
CREATE TABLE IF NOT EXISTS arbitration_votes (
    case_id        INTEGER NOT NULL,
    user_id        INTEGER NOT NULL,
    vote           INTEGER NOT NULL,
    weight         INTEGER NOT NULL DEFAULT 1,
    comment        TEXT NOT NULL DEFAULT '',
    user_name      TEXT NOT NULL DEFAULT '',
    user_level     INTEGER NOT NULL DEFAULT 5,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL,
    PRIMARY KEY (case_id, user_id)
);
CREATE TABLE IF NOT EXISTS tag_views (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    criteria   TEXT NOT NULL DEFAULT '{}',
    position   INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blueprint_versions (
    old_blueprint_id INTEGER NOT NULL,
    new_blueprint_id INTEGER NOT NULL,
    created_by       INTEGER,
    created_at       INTEGER NOT NULL,
    PRIMARY KEY (old_blueprint_id, new_blueprint_id)
);
CREATE TABLE IF NOT EXISTS blueprint_previews (
    blueprint_id INTEGER PRIMARY KEY,
    data         TEXT NOT NULL,
    updated_at   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS point_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    delta      INTEGER NOT NULL,
    reason     TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS blueprint_purchases (
    user_id      INTEGER NOT NULL,
    blueprint_id INTEGER NOT NULL,
    price        INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL,
    PRIMARY KEY (user_id, blueprint_id)
);
CREATE TABLE IF NOT EXISTS shop_items (
    code        TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,
    name        TEXT NOT NULL,
    price       INTEGER NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    icon        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS user_items (
    user_id     INTEGER NOT NULL,
    code        TEXT NOT NULL,
    acquired_at INTEGER NOT NULL,
    PRIMARY KEY (user_id, code)
);
CREATE TABLE IF NOT EXISTS membership_orders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    plan        TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  INTEGER NOT NULL,
    paid_at     INTEGER,
    paid_by     INTEGER
);
CREATE TABLE IF NOT EXISTS follows (
    follower_id INTEGER NOT NULL,
    followed_id INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (follower_id, followed_id)
);
"""


def _now() -> int:
    return int(time.time())


def _bp_owner(bp: dict, actor: dict | None) -> bool:
    """作者 / 上传者 / 署名里带自己名字的联合作者 / 管理员。"""
    if not bp or not actor:
        return False
    if int(actor.get("level") or 5) <= 2:
        return True
    if bp.get("author_id") == actor.get("id") or bp.get("uploader_id") == actor.get("id"):
        return True
    dn = (actor.get("display_name") or "").strip()
    return bool(dn) and dn in (bp.get("author_name") or "")


def _tags_to_list(raw: str) -> list[str]:
    return [t.strip() for t in (raw or "").replace("，", ",").split(",") if t.strip()]


def _outputs_of(row) -> list[dict]:
    """蓝图产物列表；老数据没有 outputs_json 时用 final_product/per_minute 兜底。"""
    try:
        outs = json.loads(row["outputs_json"] or "[]")
        outs = [x for x in outs if isinstance(x, dict) and str(x.get("product") or "").strip()]
        if outs:
            return outs
    except Exception:
        pass
    if (row["kind"] or "factory") != "factory":
        return []
    name = str(row["final_product"] or "").strip()
    if name and name != "未分类":
        return [{"product": name, "per_minute": float(row["per_minute"] or 0)}]
    return []


def _version_family(raw: str) -> str:
    """0.10.28.20829 → 0.10.x；'0' / 空 → 未知。"""
    v = (raw or "").strip()
    if not v or v == "0":
        return "未知"
    parts = v.split(".")
    if len(parts) >= 2:
        return parts[0] + "." + parts[1] + ".x"
    return v


def _bayes(avg: float | None, n: int, global_mean: float) -> float:
    if not n or avg is None:
        return global_mean
    return (avg * n + global_mean * K_BAYES) / (n + K_BAYES)


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            self._migrate(c)

    def _migrate(self, c: sqlite3.Connection) -> None:
        """老库加字段：不会丢数据。"""
        ucols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        if "can_upload" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN can_upload INTEGER NOT NULL DEFAULT 0")
        bcols = {r[1] for r in c.execute("PRAGMA table_info(blueprints)")}
        if "kind" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN kind TEXT NOT NULL DEFAULT 'factory'")
        if "category_path" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN category_path TEXT NOT NULL DEFAULT ''")
        # v0.4：权限等级 / 作者认领 / 管理员可见的初始密码
        if "level" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN level INTEGER NOT NULL DEFAULT 5")
            c.execute("UPDATE users SET level=1 WHERE role='admin'")
        if "is_author" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN is_author INTEGER NOT NULL DEFAULT 0")
            c.execute("UPDATE users SET is_author=1 WHERE role<>'admin'")
        if "claimed_at" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN claimed_at INTEGER")
        if "last_login_at" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN last_login_at INTEGER")
        if "initial_password" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN initial_password TEXT NOT NULL DEFAULT ''")
        if "first_login_at" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN first_login_at INTEGER")
            c.execute("UPDATE users SET first_login_at=last_login_at WHERE first_login_at IS NULL")
        if "avatar" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")
        for col, ddl in (
            ("points", "INTEGER NOT NULL DEFAULT 0"),
            ("last_checkin_day", "TEXT NOT NULL DEFAULT ''"),
            ("member_until", "INTEGER NOT NULL DEFAULT 0"),
            ("member_plan", "TEXT NOT NULL DEFAULT ''"),
            ("sponsor_since", "INTEGER NOT NULL DEFAULT 0"),
            ("author_points", "INTEGER NOT NULL DEFAULT 0"),
            ("author_exp", "INTEGER NOT NULL DEFAULT 0"),
            ("bio", "TEXT NOT NULL DEFAULT ''"),
            ("bilibili_uid", "TEXT NOT NULL DEFAULT ''"),
            ("equipped", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if col not in ucols:
                c.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        if "sponsor_since" not in ucols:
            # v0.12: 会员制取消。还在有效期内的原会员转成赞助者（荣誉，不再有功能特权）。
            now = int(time.time())
            c.execute("UPDATE users SET sponsor_since=? WHERE member_until>?", (now, now))
            c.execute("UPDATE users SET level=5 WHERE level=4")
        if "price" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN price INTEGER NOT NULL DEFAULT 1")
        if "final_product" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN final_product TEXT NOT NULL DEFAULT ''")
        if "per_minute" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN per_minute REAL NOT NULL DEFAULT 0")
        if "inputs_json" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN inputs_json TEXT NOT NULL DEFAULT '[]'")
        if "outputs_json" not in bcols:
            c.execute("ALTER TABLE blueprints ADD COLUMN outputs_json TEXT NOT NULL DEFAULT '[]'")
        # 老数据里的单个最终产物 / 产量，迁进多产物列表；未分类或 0 的不硬塞进去。
        for r in c.execute(
            "SELECT id, final_product, per_minute FROM blueprints"
            " WHERE kind='factory' AND TRIM(COALESCE(outputs_json,'')) IN ('', '[]')"
            "   AND TRIM(COALESCE(final_product,'')) NOT IN ('', '未分类')"
            "   AND COALESCE(per_minute,0)>0").fetchall():
            outs = json.dumps([{"product": r["final_product"], "per_minute": float(r["per_minute"])}],
                              ensure_ascii=False)
            c.execute("UPDATE blueprints SET outputs_json=? WHERE id=?", (outs, r["id"]))
        rcols = {r[1] for r in c.execute("PRAGMA table_info(reports)")}
        if "new_blueprint_id" not in rcols:
            c.execute("ALTER TABLE reports ADD COLUMN new_blueprint_id INTEGER")
        if "new_version_at" not in rcols:
            c.execute("ALTER TABLE reports ADD COLUMN new_version_at INTEGER")
        if "reporter_ack_at" not in rcols:
            c.execute("ALTER TABLE reports ADD COLUMN reporter_ack_at INTEGER")
        acols = {r[1] for r in c.execute("PRAGMA table_info(arbitration_cases)")}
        for col, ddl in (
            ("appeal_text", "TEXT NOT NULL DEFAULT ''"),
            ("deadline_at", "INTEGER NOT NULL DEFAULT 0"),
            ("result", "TEXT NOT NULL DEFAULT ''"),
            ("result_at", "INTEGER"),
        ):
            if col not in acols:
                c.execute(f"ALTER TABLE arbitration_cases ADD COLUMN {col} {ddl}")
        c.execute("UPDATE arbitration_cases SET status='voting', deadline_at=created_at+172800"
                  " WHERE status='open' AND deadline_at=0")
        # v0.4：允许打 0 星（原来 CHECK 只让 1~5）
        rs = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='ratings'").fetchone()
        if rs and "BETWEEN 0 AND 5" not in (rs[0] or ""):
            c.execute("ALTER TABLE ratings RENAME TO ratings_old_v03")
            c.execute("""CREATE TABLE ratings (
                user_id INTEGER NOT NULL, blueprint_id INTEGER NOT NULL,
                stars INTEGER NOT NULL CHECK(stars BETWEEN 0 AND 5),
                created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, blueprint_id))""")
            c.execute("INSERT INTO ratings (user_id, blueprint_id, stars, created_at, updated_at)"
                      " SELECT user_id, blueprint_id, stars, created_at, updated_at FROM ratings_old_v03")
            c.execute("DROP TABLE ratings_old_v03")
        # 管理员默认算有上传资格
        c.execute("UPDATE users SET can_upload=1 WHERE role='admin' AND can_upload=0")

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.db_path, timeout=15)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA busy_timeout=15000")
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    # ------------------------------------------------------------------ users

    def count_users(self) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def get_user(self, user_id: int) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(r) if r else None

    def get_user_by_username(self, username: str) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(r) if r else None

    def list_users(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT id, username, display_name, role, can_upload, level, is_author,"
                " claimed_at, last_login_at, first_login_at, initial_password, avatar, created_at,"
                " points, member_until, member_plan, sponsor_since, author_points, author_exp,"
                " bio, bilibili_uid, equipped"
                " FROM users ORDER BY id"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_user(self, username: str, password_hash: str, display_name: str,
                    role: str = "member", can_upload: int = 0,
                    *, level: int = 5, is_author: int = 0,
                    initial_password: str = "") -> int:
        if role == "admin" and level == 5:
            level = 1  # 老调用方式：建 role=admin 的默认就是天尊
        try:
            with self.conn() as c:
                cur = c.execute(
                    "INSERT INTO users (username, display_name, password_hash, role,"
                    " can_upload, created_at, level, is_author, initial_password)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (username, display_name or username, password_hash, role,
                     1 if (can_upload or role == "admin") else 0, _now(),
                     int(level), 1 if is_author else 0, initial_password or ""),
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise StoreError("这个名字已经有人用了，换一个。") from exc

    def claim_upload_invite(self, user_id: int, invite_code: str) -> None:
        """填上传邀请码 → 给这个账号开上传资格，并把邀请码标成已用。"""
        code = (invite_code or "").strip().upper()
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            user = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not user:
                raise StoreError("没有这个用户。")
            if user["role"] == "admin" or user["can_upload"]:
                raise StoreError("这个账号已经有上传资格了。")
            inv = c.execute("SELECT * FROM invites WHERE code=?", (code,)).fetchone()
            if not inv:
                raise StoreError("上传邀请码不存在。")
            if inv["used_by"]:
                raise StoreError("这个上传邀请码已经被用过了。")
            if inv["expires_at"] and inv["expires_at"] < _now():
                raise StoreError("这个上传邀请码过期了。")
            c.execute("UPDATE invites SET used_by=?, used_at=? WHERE code=?",
                      (user_id, _now(), code))
            c.execute("UPDATE users SET can_upload=1 WHERE id=?", (user_id,))

    def set_upload_permission(self, user_id: int, on: bool) -> None:
        with self.conn() as c:
            row = c.execute("SELECT id, role FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise StoreError("没有这个用户。")
            c.execute("UPDATE users SET can_upload=? WHERE id=?", (1 if on else 0, user_id))

    def set_password_hash(self, user_id: int, password_hash: str,
                          plain_password: str | None = None) -> None:
        with self.conn() as c:
            if plain_password is None:
                c.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id))
            else:
                c.execute("UPDATE users SET password_hash=?, initial_password=? WHERE id=?",
                          (password_hash, plain_password, user_id))

    def touch_login(self, user_id: int) -> None:
        """登录成功：记 last_login_at；作者账号第一次登录算认领。"""
        now = _now()
        with self.conn() as c:
            c.execute("UPDATE users SET last_login_at=?, first_login_at=COALESCE(first_login_at, ?),"
                      " claimed_at=COALESCE(claimed_at, CASE WHEN is_author=1 THEN ? ELSE NULL END)"
                      " WHERE id=?", (now, now, now, user_id))

    def update_user(self, user_id: int, **fields) -> None:
        allowed = {"display_name", "can_upload", "role", "level", "is_author",
                   "claimed_at", "last_login_at", "first_login_at", "initial_password", "avatar",
                   "bio", "bilibili_uid", "points", "member_until", "member_plan",
                   "author_points", "author_exp", "equipped", "last_checkin_day"}
        sets = []
        args: list[Any] = []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                args.append(v)
        if not sets:
            return
        args.append(user_id)
        with self.conn() as c:
            c.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", args)

    def delete_other_sessions(self, user_id: int, keep_token: str = "") -> int:
        with self.conn() as c:
            cur = c.execute("DELETE FROM sessions WHERE user_id=? AND token<>?",
                            (user_id, keep_token or ""))
            return cur.rowcount

    # --------------------------------------------------------------- sessions

    def create_session(self, user_id: int, token: str, ttl: int = 30 * 24 * 3600) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE expires_at < ?", (_now(),))
            c.execute(
                "INSERT INTO sessions (token, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                (token, user_id, _now(), _now() + ttl),
            )

    def get_user_by_session(self, token: str) -> dict | None:
        if not token:
            return None
        with self.conn() as c:
            r = c.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id"
                " WHERE s.token=? AND s.expires_at > ?",
                (token, _now()),
            ).fetchone()
        return dict(r) if r else None

    def delete_session(self, token: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM sessions WHERE token=?", (token,))

    # ---------------------------------------------------------------- invites

    def create_invite(self, code: str, created_by: int, note: str = "",
                      expires_at: int | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO invites (code, note, created_by, created_at, expires_at)"
                " VALUES (?,?,?,?,?)",
                (code, note, created_by, _now(), expires_at),
            )

    def list_invites(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT i.*, u.display_name AS used_by_name, cu.display_name AS created_by_name"
                " FROM invites i LEFT JOIN users u ON u.id=i.used_by"
                " LEFT JOIN users cu ON cu.id=i.created_by ORDER BY i.created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def revoke_invite(self, code: str) -> bool:
        with self.conn() as c:
            cur = c.execute("DELETE FROM invites WHERE code=? AND used_by IS NULL", (code,))
            return cur.rowcount > 0

    # ------------------------------------------------------------- blueprints

    def find_by_fingerprint(self, fingerprint: str) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM blueprints WHERE fingerprint=?", (fingerprint,)).fetchone()
        return dict(r) if r else None

    def insert_blueprint(self, data: dict) -> int:
        cols = (
            "fingerprint", "title", "author_name", "author_id", "uploader_id", "description",
            "category", "category_path", "tags", "file_name", "game_version", "data_version", "header_version",
            "buildings", "bounds", "size_bytes", "original_author", "kind", "price",
            "final_product", "per_minute", "inputs_json", "outputs_json", "status",
            "created_at", "updated_at",
        )
        now = _now()
        values = [
            data.get("fingerprint", ""), data.get("title", "未命名蓝图"),
            data.get("author_name", "佚名"), data.get("author_id"), data.get("uploader_id"),
            data.get("description", ""), data.get("category", "未分类"),
            data.get("category_path", ""), data.get("tags", ""),
            data.get("file_name", ""), data.get("game_version", ""),
            data.get("data_version", 0), data.get("header_version", ""),
            data.get("buildings", 0), data.get("bounds", ""), data.get("size_bytes", 0),
            data.get("original_author", ""), data.get("kind", "factory"), data.get("price", 1),
            data.get("final_product", ""), float(data.get("per_minute", 0) or 0),
            data.get("inputs_json", "[]"), data.get("outputs_json", "[]"),
            data.get("status", "published"), now, now,
        ]
        try:
            with self.conn() as c:
                cur = c.execute(
                    f"INSERT INTO blueprints ({','.join(cols)}) VALUES ({','.join(['?'] * len(cols))})",
                    values,
                )
                return int(cur.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise StoreError("这张蓝图已经在库里了。") from exc

    def _mean_rating(self, c: sqlite3.Connection) -> float:
        row = c.execute("SELECT AVG(stars) AS m, COUNT(*) AS n FROM ratings").fetchone()
        return float(row["m"]) if row["n"] else 3.0

    def _decorate(self, rows: list[sqlite3.Row], viewer_id: int | None = None) -> list[dict]:
        with self.conn() as c:
            mean = self._mean_rating(c)
            rstats = {
                r["blueprint_id"]: (r["n"], r["avg"])
                for r in c.execute(
                    "SELECT blueprint_id, COUNT(*) n, AVG(stars) avg FROM ratings GROUP BY blueprint_id")
            }
            ustats = {
                r["blueprint_id"]: r["n"]
                for r in c.execute("SELECT blueprint_id, COUNT(*) n FROM usage GROUP BY blueprint_id")
            }
            max_uses = c.execute(
                "SELECT COALESCE(MAX(n), 0) FROM (SELECT COUNT(*) n FROM usage GROUP BY blueprint_id)"
            ).fetchone()[0]
            my_ratings: dict[int, int] = {}
            my_subs: set[int] = set()
            if viewer_id:
                my_ratings = {
                    r["blueprint_id"]: r["stars"]
                    for r in c.execute("SELECT blueprint_id, stars FROM ratings WHERE user_id=?", (viewer_id,))
                }
                my_subs = {
                    r["blueprint_id"]
                    for r in c.execute("SELECT blueprint_id FROM subscriptions WHERE user_id=?", (viewer_id,))
                }
        out: list[dict] = []
        for row in rows:
            d = dict(row)
            bpid = d["id"]
            n, avg = rstats.get(bpid, (0, None))
            uses = ustats.get(bpid, 0)
            bayes = _bayes(avg, n, PRIOR_MEAN)
            norm = math.log1p(uses) / math.log1p(max_uses) if max_uses > 0 else 0.0
            composite = (WEIGHT_RATING * (bayes / 5.0) + WEIGHT_USAGE * norm) * 5.0
            d.update(
                avg_rating=round(avg, 3) if avg is not None else None,
                rating_count=n,
                bayes_rating=round(bayes, 3),
                use_count=uses,
                composite_score=round(composite, 3),
                tags_list=_tags_to_list(d.get("tags", "")),
                my_rating=my_ratings.get(bpid, 0),
                my_rated=bpid in my_ratings,
                subscribed=bpid in my_subs,
                global_mean=round(mean, 3),
                kind_label=kind_label(d.get("kind")),
            )
            d.pop("tags", None)
            try:
                ins = json.loads(d.get("inputs_json") or "[]")
                d["inputs"] = [x for x in ins if isinstance(x, dict)] if isinstance(ins, list) else []
            except Exception:
                d["inputs"] = []
            d["outputs"] = _outputs_of(d)
            out.append(d)
        # 赞助者标只挂“作者”本人；佚名不能因为上传者是赞助者就冒出一个标。
        sponsor_by_id: dict[int, bool] = {}
        sponsor_by_name: dict[str, bool] = {}
        with self.conn() as c:
            for ur in c.execute("SELECT id, display_name, sponsor_since FROM users"):
                active = int(ur["sponsor_since"] or 0) > 0
                sponsor_by_id[int(ur["id"])] = active
                if (ur["display_name"] or "").strip():
                    sponsor_by_name[ur["display_name"].strip()] = active
        for d in out:
            aid = int(d.get("author_id") or 0)
            aname = (d.get("author_name") or "").strip()
            active = sponsor_by_id.get(aid, False) if aid else sponsor_by_name.get(aname, False)
            d["author_sponsor_active"] = bool(active) if aname and aname != "佚名" else False
        return out

    def get_blueprint(self, blueprint_id: int, viewer_id: int | None = None) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
        if not row:
            return None
        return self._decorate([row], viewer_id)[0]

    def list_blueprints(self, *, q: str = "", sort: str = "composite", category: str = "",
                        category_path: str = "", version_family: str = "", kind: str = "",
                        tag: str = "", without_tag: str = "", product: str = "",
                        author: str = "", owner_id: int | None = None,
                        author_id: int | None = None, page: int = 1, page_size: int = 24,
                        viewer_id: int | None = None, include_hidden: bool = False,
                        uploader_id: int | None = None) -> dict:
        where = []
        args: list[Any] = []
        if not include_hidden:
            where.append("status='published'")
        if q:
            like = f"%{q}%"
            # 故意不搜 description：很多人“整理：XXX”，搜自己的名字会出来一堆不是自己的作者。
            where.append("(title LIKE ? OR author_name LIKE ? OR tags LIKE ? OR final_product LIKE ?"
                         " OR outputs_json LIKE ?)")
            args += [like, like, like, like, like]
        if category:
            where.append("category=?")
            args.append(category)
        if category_path:
            esc = category_path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(category_path = ? OR category_path LIKE ? ESCAPE '\\')")
            args += [category_path, esc + "/%"]
        if kind:
            where.append("kind=?")
            args.append(kind)
        if product:
            if product == "未分类":
                where.append("TRIM(COALESCE(final_product,'')) IN ('', '未分类')")
            else:
                where.append("(final_product=? OR EXISTS (SELECT 1 FROM json_each(outputs_json)"
                             " WHERE json_extract(value,'$.product')=?))")
                args += [product, product]
        if author:
            where.append("author_name LIKE ?")
            args.append(f"%{author}%")
        if uploader_id is not None:
            where.append("uploader_id=?")
            args.append(uploader_id)
        if owner_id is not None:
            where.append(
                "(uploader_id=? OR author_id=?"
                " OR (COALESCE((SELECT display_name FROM users WHERE id=?), '') <> ''"
                " AND author_name LIKE '%' || (SELECT display_name FROM users WHERE id=?) || '%'))")
            args += [owner_id, owner_id, owner_id, owner_id]
        if author_id is not None:
            where.append("author_id=?")
            args.append(author_id)
        sql = "SELECT * FROM blueprints"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self.conn() as c:
            rows = c.execute(sql, args).fetchall()
        if version_family:
            rows = [r for r in rows if _version_family(r["game_version"]) == version_family]
        if tag:
            want = [t.strip() for t in str(tag).split(",") if t.strip()]
            rows = [r for r in rows if all(t in _tags_to_list(r["tags"]) for t in want)]
        if without_tag:
            ban = [t.strip() for t in str(without_tag).split(",") if t.strip()]
            rows = [r for r in rows if not any(t in _tags_to_list(r["tags"]) for t in ban)]
        items = self._decorate(rows, viewer_id)
        if sort == "rating":
            items.sort(key=lambda x: (-x["bayes_rating"], -x["rating_count"], -x["id"]))
        elif sort == "uses":
            items.sort(key=lambda x: (-x["use_count"], -x["bayes_rating"], -x["id"]))
        elif sort == "new":
            items.sort(key=lambda x: (-x["created_at"], -x["id"]))
        elif sort == "composite":
            items.sort(key=lambda x: (-x["composite_score"], -x["bayes_rating"], -x["id"]))
        else:
            sort = "composite"
            items.sort(key=lambda x: (-x["composite_score"], -x["bayes_rating"], -x["id"]))
        total = len(items)
        page = max(1, int(page or 1))
        page_size = max(1, min(100, int(page_size or 24)))
        start = (page - 1) * page_size
        return {"items": items[start:start + page_size], "total": total,
                "page": page, "page_size": page_size, "sort": sort}

    def update_blueprint(self, blueprint_id: int, **fields) -> None:
        allowed = {"title", "description", "category", "category_path", "tags", "author_name", "author_id",
                   "kind", "price", "final_product", "per_minute", "inputs_json", "outputs_json",
                   "status", "updated_at"}
        sets = []
        args: list[Any] = []
        for k, v in fields.items():
            if k in allowed:
                sets.append(f"{k}=?")
                args.append(v)
        if not sets:
            return
        sets.append("updated_at=?")
        args.append(_now())
        args.append(blueprint_id)
        with self.conn() as c:
            c.execute(f"UPDATE blueprints SET {', '.join(sets)} WHERE id=?", args)

    def categories(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT category, COUNT(*) n FROM blueprints WHERE status='published'"
                " GROUP BY category ORDER BY n DESC, category"
            ).fetchall()
        return [dict(r) for r in rows]

    def facets(self, *, kind: str = "", q: str = "") -> dict:
        """分类 / 版本 的筛选框数据（含每项数量）。

        categories: 一级分类 → children（第二级）带数量；
        versions:   "0.10.x" 这种大版本组带数量。
        """
        where = ["status='published'"]
        args: list[Any] = []
        if kind:
            where.append("kind=?")
            args.append(kind)
        if q:
            like = f"%{q}%"
            where.append("(title LIKE ? OR author_name LIKE ? OR tags LIKE ?)")
            args += [like, like, like]
        with self.conn() as c:
            rows = c.execute(
                "SELECT category, category_path, game_version, kind, tags, final_product,"
                " per_minute, outputs_json"
                " FROM blueprints WHERE "
                + " AND ".join(where), args).fetchall()

        tops: dict[str, int] = {}
        children: dict[str, dict[str, int]] = {}
        versions: dict[str, int] = {}
        kinds: dict[str, int] = {}
        tag_counts: dict[str, int] = {}
        product_counts: dict[str, int] = {}
        for r in rows:
            kind_val = r["kind"] or "factory"
            kinds[kind_val] = kinds.get(kind_val, 0) + 1
            path = (r["category_path"] or "").strip()
            if not path:
                path = (r["category"] or "未分类").strip() or "未分类"
            parts = [p for p in path.split("/") if p]
            top = parts[0] if parts else "未分类"
            tops[top] = tops.get(top, 0) + 1
            if len(parts) > 1:
                ch = children.setdefault(top, {})
                suffix = "/".join(parts[1:])
                ch[suffix] = ch.get(suffix, 0) + 1
            vf = _version_family(r["game_version"])
            versions[vf] = versions.get(vf, 0) + 1
            for tg in _tags_to_list(r["tags"] or ""):
                tag_counts[tg] = tag_counts.get(tg, 0) + 1
            outs = _outputs_of(r)
            if outs:
                for o in outs:
                    prod = str(o.get("product") or "").strip()
                    if prod:
                        product_counts[prod] = product_counts.get(prod, 0) + 1
            else:
                product_counts["未分类"] = product_counts.get("未分类", 0) + 1
        cats = []
        # 分类按原文件夹的 A→Z 排（不是按数量）
        for name, n in sorted(tops.items(), key=lambda kv: kv[0].lower()):
            ch = children.get(name, {})
            cats.append({"name": name, "count": n,
                         "children": [{"name": k, "path": name + "/" + k, "count": v}
                                      for k, v in
                                      sorted(ch.items(), key=lambda kv: (-kv[1], kv[0]))]})
        vlist = [{"name": k, "count": v} for k, v in
                 sorted(versions.items(), key=lambda kv: (-kv[1], kv[0]))]
        products = [{"name": k, "count": v,
                     "group": "未分类" if k == "未分类" else PRODUCT_TO_GROUP.get(k, "其他")}
                    for k, v in product_counts.items()]
        products.sort(key=lambda x: (
            GROUP_ORDER.index(x["group"]) if x["group"] in GROUP_ORDER
            else (5 if x["group"] == "未分类" else 4), -x["count"], x["name"]))
        return {"categories": cats, "versions": vlist,
                "kinds": [{"name": k, "count": v} for k, v in
                          sorted(kinds.items(), key=lambda kv: (-kv[1], kv[0]))],
                "tags": [{"name": k, "count": v} for k, v in
                         sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:60]],
                "products": products}

    def stats(self) -> dict:
        with self.conn() as c:
            bp = c.execute("SELECT COUNT(*) FROM blueprints WHERE status='published'").fetchone()[0]
            users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            subs = c.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0]
            uses = c.execute("SELECT COUNT(*) FROM usage").fetchone()[0]
            mean = self._mean_rating(c)
            ratings = c.execute("SELECT COUNT(*) FROM ratings").fetchone()[0]
        return {"blueprints": bp, "users": users, "subscriptions": subs, "uses": uses,
                "ratings": ratings, "global_mean": round(mean, 3)}

    # ----------------------------------------------------------------- ratings

    def rate(self, user_id: int, blueprint_id: int, stars: int) -> dict:
        if not isinstance(stars, int) or not (0 <= stars <= 5):
            raise StoreError("星星只能是 0 到 5。")
        with self.conn() as c:
            row = c.execute("SELECT id FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
            if not row:
                raise StoreError("没有这张蓝图。")
            now = _now()
            c.execute(
                "INSERT INTO ratings (user_id, blueprint_id, stars, created_at, updated_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(user_id, blueprint_id)"
                " DO UPDATE SET stars=excluded.stars, updated_at=excluded.updated_at",
                (user_id, blueprint_id, stars, now, now),
            )
        self.recompute_author_exp(blueprint_id=blueprint_id)
        return self.get_blueprint(blueprint_id, user_id) or {}

    def clear_rating(self, user_id: int, blueprint_id: int) -> dict:
        """取消评分：删掉这一票，回到没打分的状态。"""
        with self.conn() as c:
            c.execute("DELETE FROM ratings WHERE user_id=? AND blueprint_id=?",
                      (user_id, blueprint_id))
        self.recompute_author_exp(blueprint_id=blueprint_id)
        return self.get_blueprint(blueprint_id, user_id) or {}

    # ----------------------------------------------------------- subscriptions

    def is_subscribed(self, user_id: int, blueprint_id: int) -> bool:
        with self.conn() as c:
            r = c.execute(
                "SELECT 1 FROM subscriptions WHERE user_id=? AND blueprint_id=?",
                (user_id, blueprint_id)).fetchone()
        return bool(r)

    def set_subscription(self, user_id: int, blueprint_id: int, on: bool) -> bool:
        with self.conn() as c:
            row = c.execute("SELECT id,status FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
            if not row:
                raise StoreError("没有这张蓝图。")
            if on:
                if row["status"] != "published":
                    raise StoreError("这张蓝图已下架，订阅不了。")
                c.execute(
                    "INSERT OR IGNORE INTO subscriptions (user_id, blueprint_id, created_at)"
                    " VALUES (?,?,?)", (user_id, blueprint_id, _now()))
            else:
                c.execute("DELETE FROM subscriptions WHERE user_id=? AND blueprint_id=?",
                          (user_id, blueprint_id))
        self.recompute_author_exp(blueprint_id=blueprint_id)
        return on

    def list_subscribed(self, user_id: int) -> list[dict]:
        """当前订阅里还 published 的蓝图，带完整元数据。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT b.* FROM subscriptions s JOIN blueprints b ON b.id=s.blueprint_id"
                " WHERE s.user_id=? AND b.status='published' ORDER BY s.created_at, b.id",
                (user_id,)).fetchall()
        return self._decorate(rows, user_id)

    # ------------------------------------------------------------------ reports

    def create_report(self, user: dict, blueprint_id: int, reason: str, detail: str = "") -> dict:
        with self.conn() as c:
            bp = c.execute("SELECT id,title FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
            if not bp:
                raise StoreError("没有这张蓝图。")
            try:
                lvl = int(user.get("level") or 5)
            except (TypeError, ValueError):
                lvl = 5
            cur = c.execute(
                "INSERT INTO reports (blueprint_id, reporter_id, reporter_name, reporter_level,"
                " reason, detail, status, created_at) VALUES (?,?,?,?,?,?,'open',?)",
                (blueprint_id, user.get("id"), user.get("display_name") or user.get("username") or "",
                 lvl, (reason or "")[:80], (detail or "")[:1000], _now()))
            rid = int(cur.lastrowid)
        return self.get_report(rid) or {}

    def get_report(self, report_id: int) -> dict | None:
        with self.conn() as c:
            r = c.execute(
                "SELECT r.*, b.title AS blueprint_title, b.author_name AS blueprint_author,"
                " b.kind AS blueprint_kind FROM reports r"
                " LEFT JOIN blueprints b ON b.id=r.blueprint_id WHERE r.id=?", (report_id,)).fetchone()
        return dict(r) if r else None

    def list_reports(self, status: str | None = "open") -> list[dict]:
        """风纪委员（3 级）的举报排最前面，然后按等级、时间。"""
        sql = ("SELECT r.*, b.title AS blueprint_title, b.author_name AS blueprint_author,"
               " b.kind AS blueprint_kind FROM reports r"
               " LEFT JOIN blueprints b ON b.id=r.blueprint_id")
        args: list[Any] = []
        if status and status != "all":
            sql += " WHERE r.status=?"
            args.append(status)
        sql += (" ORDER BY CASE WHEN r.reporter_level=3 THEN 0 ELSE 1 END,"
                " r.reporter_level ASC, r.created_at DESC, r.id DESC")
        with self.conn() as c:
            rows = c.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def close_report(self, report_id: int, actor_id: int, status: str = "resolved") -> dict | None:
        if status not in ("resolved", "dismissed"):
            raise StoreError("举报状态只能是 resolved 或 dismissed。")
        with self.conn() as c:
            cur = c.execute(
                "UPDATE reports SET status=?, resolved_at=?, resolved_by=? WHERE id=? AND status='open'",
                (status, _now(), actor_id, report_id))
            if not cur.rowcount:
                raise StoreError("举报不存在或已经处理过了。")
        return self.get_report(report_id)

    def list_feedback_for_user(self, user_id: int) -> dict:
        """作者收到的举报/反馈 + 我举报的进度（含新版本通知）。"""
        base = ("SELECT r.*, b.title AS blueprint_title, b.author_name AS blueprint_author,"
                " b.kind AS blueprint_kind, b.author_id AS blueprint_author_id,"
                " b.uploader_id AS blueprint_uploader_id, nb.title AS new_blueprint_title,"
                " nb.fingerprint AS new_blueprint_fp"
                " FROM reports r LEFT JOIN blueprints b ON b.id=r.blueprint_id"
                " LEFT JOIN blueprints nb ON nb.id=r.new_blueprint_id")
        with self.conn() as c:
            allrows = c.execute(base + " ORDER BY r.created_at DESC, r.id DESC").fetchall()
            me = c.execute("SELECT username, display_name FROM users WHERE id=?", (user_id,)).fetchone()
            cases = {r["report_id"]: r["id"] for r in c.execute(
                "SELECT id, report_id FROM arbitration_cases")}
        names = {x for x in ((me["display_name"] if me else ""), (me["username"] if me else "")) if x}
        authored = [r for r in allrows
                    if r["blueprint_author_id"] == user_id
                    or r["blueprint_uploader_id"] == user_id
                    or any(n in (r["blueprint_author"] or "") for n in names)]
        reported = [r for r in allrows if r["reporter_id"] == user_id]
        out = {"authored": [], "reported": []}
        for key, rows in (("authored", authored), ("reported", reported)):
            for r in rows:
                d = dict(r)
                d["arbitration_id"] = cases.get(d["id"])
                out[key].append(d)
        return out

    def set_report_new_version(self, report_id: int, new_blueprint_id: int,
                               actor: dict) -> dict:
        rep = self.get_report(report_id)
        if not rep:
            raise StoreError("没有这条举报。")
        bp = self.get_blueprint(int(rep["blueprint_id"]))
        if not bp:
            raise StoreError("被举报的蓝图不在了。")
        if not _bp_owner(bp, actor):
            raise StoreError("只有这张蓝图的作者能上传新版本消除举报。")
        with self.conn() as c:
            nb = c.execute("SELECT id FROM blueprints WHERE id=?", (new_blueprint_id,)).fetchone()
            if not nb:
                raise StoreError("新版本蓝图不存在。")
            c.execute("UPDATE reports SET new_blueprint_id=?, new_version_at=?,"
                      " status='new_version', reporter_ack_at=NULL WHERE id=?",
                      (new_blueprint_id, _now(), report_id))
        return self.get_report(report_id) or {}

    ARB_VOTE_SECONDS = 48 * 60 * 60
    ARB_MIN_JURORS = 11

    def create_arbitration(self, report_id: int, actor: dict, appeal_text: str = "") -> dict:
        rep = self.get_report(report_id)
        if not rep:
            raise StoreError("没有这条举报。")
        bp = self.get_blueprint(int(rep["blueprint_id"]))
        if not bp:
            raise StoreError("被举报的蓝图不在了。")
        if not _bp_owner(bp, actor):
            raise StoreError("只有作者能申请裁决。")
        with self.conn() as c:
            ex = c.execute("SELECT id FROM arbitration_cases WHERE report_id=?", (report_id,)).fetchone()
            if ex:
                return self.get_arbitration_case(int(ex["id"])) or {}
            now = _now()
            cur = c.execute(
                "INSERT INTO arbitration_cases (report_id, blueprint_id, new_blueprint_id,"
                " author_id, title, description, appeal_text, status, created_at, deadline_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (report_id, rep["blueprint_id"], rep.get("new_blueprint_id"),
                 bp.get("author_id") or actor.get("id"), bp.get("title") or "",
                 f"举报理由：{rep.get('reason') or ''}\n说明：{rep.get('detail') or ''}".strip(),
                 (appeal_text or "").strip()[:2000], "voting", now, now + self.ARB_VOTE_SECONDS))
            cid = int(cur.lastrowid)
            c.execute("UPDATE reports SET status='arbitration' WHERE id=?", (report_id,))
        return self.get_arbitration_case(cid) or {}

    def _arb_case_dict(self, c, row) -> dict:
        d = dict(row)
        votes = [dict(v) for v in c.execute(
            "SELECT * FROM arbitration_votes WHERE case_id=? ORDER BY created_at, user_id",
            (d["id"],)).fetchall()]
        vote_uids = {int(v["user_id"]) for v in votes}
        sponsor_since = {}
        if vote_uids:
            marks = ",".join("?" for _ in vote_uids)
            sponsor_since = {
                int(r["id"]): int(r["sponsor_since"] or 0)
                for r in c.execute(
                    f"SELECT id, sponsor_since FROM users WHERE id IN ({marks})",
                    tuple(vote_uids))}
        for v in votes:
            v["sponsor_active"] = sponsor_since.get(int(v["user_id"]), 0) > 0
        d["votes"] = votes
        d["juror_count"] = len(votes)
        d["problem_weight"] = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) > 0)
        d["ok_weight"] = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) < 0)
        return d

    def get_arbitration_case(self, case_id: int) -> dict | None:
        self.settle_due_arbitrations()
        with self.conn() as c:
            row = c.execute(
                "SELECT a.*, b.title AS blueprint_title, b.author_name AS blueprint_author,"
                " nb.title AS new_blueprint_title, r.reason AS report_reason,"
                " r.detail AS report_detail, r.reporter_id AS reporter_id,"
                " r.reporter_name AS reporter_name"
                " FROM arbitration_cases a LEFT JOIN blueprints b ON b.id=a.blueprint_id"
                " LEFT JOIN blueprints nb ON nb.id=a.new_blueprint_id"
                " LEFT JOIN reports r ON r.id=a.report_id WHERE a.id=?", (case_id,)).fetchone()
            if not row:
                return None
            return self._arb_case_dict(c, row)

    def list_arbitration_cases(self) -> list[dict]:
        self.settle_due_arbitrations()
        with self.conn() as c:
            rows = c.execute(
                "SELECT a.*, b.title AS blueprint_title, b.author_name AS blueprint_author,"
                " nb.title AS new_blueprint_title, r.reason AS report_reason,"
                " r.detail AS report_detail, r.reporter_id AS reporter_id,"
                " r.reporter_name AS reporter_name"
                " FROM arbitration_cases a LEFT JOIN blueprints b ON b.id=a.blueprint_id"
                " LEFT JOIN blueprints nb ON nb.id=a.new_blueprint_id"
                " LEFT JOIN reports r ON r.id=a.report_id"
                " ORDER BY CASE WHEN a.status='voting' THEN 0 ELSE 1 END,"
                " a.created_at DESC, a.id DESC").fetchall()
            return [self._arb_case_dict(c, r) for r in rows]

    def _finish_arbitration(self, c, d: dict, votes: list[dict]) -> None:
        problem = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) > 0)
        ok = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) < 0)
        result = "void"
        if len(votes) >= self.ARB_MIN_JURORS:
            if problem > ok:
                result = "problem"
            elif ok > problem:
                result = "ok"
        now = _now()
        c.execute("UPDATE arbitration_cases SET status=?, result=?, result_at=?, closed_at=?"
                  " WHERE id=?", ("decided" if result in ("problem", "ok") else "void",
                                  result, now, now, d["id"]))
        c.execute("UPDATE reports SET status=? WHERE id=?",
                  ("resolved" if result == "problem" else
                   "dismissed" if result == "ok" else "arbitration_void", d["report_id"]))

    def settle_due_arbitrations(self) -> int:
        """过 48 小时就公布：满 11 位判官且多数胜出；没满 11 人 / 平票 = 流局。"""
        now = _now()
        changed = 0
        with self.conn() as c:
            rows = c.execute("SELECT * FROM arbitration_cases WHERE status='voting'"
                             " AND deadline_at>0 AND deadline_at<=?", (now,)).fetchall()
            for d in rows:
                votes = [dict(v) for v in c.execute(
                    "SELECT * FROM arbitration_votes WHERE case_id=?", (d["id"],)).fetchall()]
                self._finish_arbitration(c, dict(d), votes)
                changed += 1
        return changed

    def admin_close_arbitration(self, case_id: int) -> dict:
        """管理员立即结案（测试/人工介入用）——按现有票数，哪怕不满 11 人。"""
        self.settle_due_arbitrations()
        with self.conn() as c:
            d = c.execute("SELECT * FROM arbitration_cases WHERE id=?", (case_id,)).fetchone()
            if not d:
                raise StoreError("没有这个裁决。")
            if d["status"] != "voting":
                raise StoreError("这个裁决已经结束了。")
            votes = [dict(v) for v in c.execute(
                "SELECT * FROM arbitration_votes WHERE case_id=?", (case_id,)).fetchall()]
            problem = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) > 0)
            ok = sum(int(v.get("weight") or 1) for v in votes if int(v["vote"]) < 0)
            result = "void"
            if votes and problem > ok:
                result = "problem"
            elif votes and ok > problem:
                result = "ok"
            now = _now()
            c.execute("UPDATE arbitration_cases SET status=?, result=?, result_at=?, closed_at=?"
                      " WHERE id=?", ("decided" if result in ("problem", "ok") else "void",
                                      result, now, now, case_id))
            c.execute("UPDATE reports SET status=? WHERE id=?",
                      ("resolved" if result == "problem" else
                       "dismissed" if result == "ok" else "arbitration_void", d["report_id"]))
        return self.get_arbitration_case(case_id) or {}

    def vote_arbitration(self, case_id: int, user: dict, vote: int, comment: str = "") -> dict:
        if vote not in (1, -1):
            raise StoreError("vote 只能是 1（有问题）或 -1（没问题）。")
        self.settle_due_arbitrations()
        with self.conn() as c:
            case = c.execute("SELECT * FROM arbitration_cases WHERE id=?", (case_id,)).fetchone()
            if not case:
                raise StoreError("没有这个裁决。")
            if case["status"] != "voting":
                raise StoreError("这个裁决已经结束了。")
            rep = c.execute("SELECT reporter_id FROM reports WHERE id=?",
                            (case["report_id"],)).fetchone()
            if user["id"] == case["author_id"] or (rep and user["id"] == rep["reporter_id"]):
                raise StoreError("当事人（作者 / 举报人）不能投票，但可以看。")
            lvl = int(user.get("level") or 5)
            weight = 10 if lvl == 3 else 1
            now = _now()
            c.execute(
                "INSERT INTO arbitration_votes (case_id,user_id,vote,weight,comment,user_name,user_level,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(case_id,user_id) DO UPDATE SET vote=excluded.vote, weight=excluded.weight,"
                " comment=excluded.comment, user_name=excluded.user_name, user_level=excluded.user_level,"
                " updated_at=excluded.updated_at",
                (case_id, user["id"], vote, weight, (comment or "")[:500],
                 user.get("display_name") or user.get("username") or "", lvl, now, now))
        return self.get_arbitration_case(case_id) or {}

    # ------------------------------------------------------------------- usage

    def record_usage(self, user_id: int, blueprint_ids: list[int]) -> int:
        now = _now()
        changed = 0
        with self.conn() as c:
            for bpid in blueprint_ids:
                cur = c.execute(
                    "INSERT INTO usage (user_id, blueprint_id, first_at, last_at)"
                    " VALUES (?,?,?,?) ON CONFLICT(user_id, blueprint_id)"
                    " DO UPDATE SET last_at=excluded.last_at",
                    (user_id, bpid, now, now))
                if cur.rowcount:
                    changed += 1
        return changed

    # ----------------------------------------------------------------- settings

    def list_tag_views(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT id, name, criteria, position, created_by, created_at"
                " FROM tag_views ORDER BY position, id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["criteria"] = json.loads(d.get("criteria") or "{}")
            except Exception:
                d["criteria"] = {}
            out.append(d)
        return out

    def add_tag_view(self, name: str, criteria: dict, created_by: int | None = None,
                     position: int = 0) -> int:
        with self.conn() as c:
            cur = c.execute(
                "INSERT INTO tag_views (name, criteria, position, created_by, created_at)"
                " VALUES (?,?,?,?,?)",
                (name[:30], json.dumps(criteria, ensure_ascii=False), int(position), created_by, _now()))
            return int(cur.lastrowid)

    def update_tag_view(self, view_id: int, *, name: str, criteria: dict,
                        position: int | None = None) -> None:
        with self.conn() as c:
            if position is None:
                c.execute("UPDATE tag_views SET name=?, criteria=? WHERE id=?",
                          (name[:30], json.dumps(criteria, ensure_ascii=False), view_id))
            else:
                c.execute("UPDATE tag_views SET name=?, criteria=?, position=? WHERE id=?",
                          (name[:30], json.dumps(criteria, ensure_ascii=False), int(position), view_id))

    def delete_tag_view(self, view_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM tag_views WHERE id=?", (view_id,))

    def replace_tag_views(self, views: list[dict], created_by: int | None = None) -> None:
        """标签管理：整批替换（没有 id 的新建）。"""
        with self.conn() as c:
            old_ids = {r[0] for r in c.execute("SELECT id FROM tag_views")}
            keep = set()
            for i, v in enumerate(views):
                vid = v.get("id")
                crit = json.dumps(v.get("criteria") or {}, ensure_ascii=False)
                name = str(v.get("name") or "未命名")[:30]
                if vid and int(vid) in old_ids:
                    c.execute("UPDATE tag_views SET name=?, criteria=?, position=? WHERE id=?",
                              (name, crit, i, int(vid)))
                    keep.add(int(vid))
                else:
                    cur = c.execute(
                        "INSERT INTO tag_views (name, criteria, position, created_by, created_at)"
                        " VALUES (?,?,?,?,?)", (name, crit, i, created_by, _now()))
                    keep.add(int(cur.lastrowid))
            for oid in old_ids - keep:
                c.execute("DELETE FROM tag_views WHERE id=?", (oid,))

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self.conn() as c:
            r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO settings (key,value) VALUES (?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def json_setting(self, key: str, default=None):
        raw = self.get_setting(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except Exception:
            return default

    def set_json_setting(self, key: str, value) -> None:
        self.set_setting(key, json.dumps(value, ensure_ascii=False))

    # ------------------------------------------------------------------- audit

    def audit(self, actor_id: int | None, action: str, detail: str = "") -> None:
        with self.conn() as c:
            c.execute("INSERT INTO audit_log (ts, actor_id, action, detail) VALUES (?,?,?,?)",
                      (_now(), actor_id, action, detail))

    # -------------------------------------------------------- v0.6 积分 / 等级 / 会员

    def add_points(self, user_id: int, delta: int, reason: str = "") -> None:
        with self.conn() as c:
            c.execute("UPDATE users SET points=points+? WHERE id=?", (int(delta), user_id))
            c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at) VALUES (?,?,?,?)",
                      (user_id, int(delta), reason, _now()))

    def checkin(self, user_id: int) -> dict:
        from . import economy
        today = time.strftime("%Y-%m-%d")
        with self.conn() as c:
            u = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not u:
                raise StoreError("没有这个用户。")
            if (u["last_checkin_day"] or "") == today:
                raise StoreError("今天已经签过到了，明天再来。")
            gain = economy.CHECKIN_BASE
            c.execute("UPDATE users SET points=points+?, last_checkin_day=? WHERE id=?",
                      (gain, today, user_id))
            c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at) VALUES (?,?,?,?)",
                      (user_id, gain, "每日签到", _now()))
            new_points = c.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()[0]
        return {"gained": gain, "points": int(new_points),
                "sponsor": int(u["sponsor_since"] or 0) > 0}

    def get_wallet(self, user_id: int) -> dict:
        from . import economy
        u = self.get_user(user_id)
        if not u:
            raise StoreError("没有这个用户。")
        return {"points": int(u.get("points") or 0),
                "sponsor_active": int(u.get("sponsor_since") or 0) > 0,
                "sponsor_since": int(u.get("sponsor_since") or 0),
                "author_points": int(u.get("author_points") or 0),
                "author_exp": int(u.get("author_exp") or 0),
                "author_level": economy.author_level(int(u.get("author_exp") or 0)),
                "author_level_name": economy.author_level_name(int(u.get("author_exp") or 0)),
                "max_price": (max(economy.max_price_for(int(u.get("author_exp") or 0)), 100)
                              if int(u.get("level") or 5) <= 2
                              else economy.max_price_for(int(u.get("author_exp") or 0))),
                "checked_in_today": (u.get("last_checkin_day") or "") == time.strftime("%Y-%m-%d")}

    def recompute_author_exp(self, user_id: int | None = None,
                             blueprint_id: int | None = None) -> int:
        """作者经验 = 当前订阅量×15 + 各星级评分加权（5★+60、4★+30、3★+8、2★-20、1★-60）。"""
        from . import economy
        with self.conn() as c:
            if user_id is None and blueprint_id is not None:
                r = c.execute("SELECT author_id FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
                user_id = int(r[0]) if r and r[0] else None
            if not user_id:
                return 0
            subs = c.execute(
                "SELECT COUNT(*) FROM subscriptions s JOIN blueprints b"
                " ON b.id=s.blueprint_id WHERE b.author_id=?", (user_id,)).fetchone()[0]
            stars = {int(r[0]): int(r[1]) for r in c.execute(
                "SELECT r.stars, COUNT(*) FROM ratings r JOIN blueprints b"
                " ON b.id=r.blueprint_id WHERE b.author_id=? GROUP BY r.stars",
                (user_id,)).fetchall()}
            exp = economy.author_experience(int(subs), stars)
            c.execute("UPDATE users SET author_exp=? WHERE id=?", (exp, user_id))
        return exp

    def recompute_all_author_exp(self) -> None:
        with self.conn() as c:
            ids = [int(r[0]) for r in c.execute(
                "SELECT DISTINCT author_id FROM blueprints WHERE author_id IS NOT NULL")]
        for uid in ids:
            self.recompute_author_exp(user_id=uid)

    def ensure_shop_items(self) -> None:
        from .economy import SHOP_ITEMS
        with self.conn() as c:
            for it in SHOP_ITEMS:
                c.execute(
                    "INSERT OR IGNORE INTO shop_items (code, kind, name, price, description, icon)"
                    " VALUES (?,?,?,?,?,?)",
                    (it["code"], it["kind"], it["name"], int(it["price"]),
                     it.get("description") or "", it.get("icon") or ""))

    def list_shop_items(self, user_id: int | None = None) -> list[dict]:
        with self.conn() as c:
            items = [dict(r) for r in c.execute(
                "SELECT * FROM shop_items ORDER BY kind, price, code").fetchall()]
            owned = set()
            if user_id:
                owned = {r[0] for r in c.execute(
                    "SELECT code FROM user_items WHERE user_id=?", (user_id,))}
        for it in items:
            it["owned"] = it["code"] in owned
        return items

    def buy_shop_item(self, user_id: int, code: str) -> dict:
        with self.conn() as c:
            it = c.execute("SELECT * FROM shop_items WHERE code=?", (code,)).fetchone()
            if not it:
                raise StoreError("没有这个商品。")
            if c.execute("SELECT 1 FROM user_items WHERE user_id=? AND code=?",
                         (user_id, code)).fetchone():
                raise StoreError("这个已经买过了。")
            u = c.execute("SELECT points FROM users WHERE id=?", (user_id,)).fetchone()
            if not u:
                raise StoreError("没有这个用户。")
            if int(u["points"]) < int(it["price"]):
                raise StoreError("积分不够。")
            c.execute("UPDATE users SET points=points-? WHERE id=?", (it["price"], user_id))
            c.execute("INSERT INTO user_items (user_id, code, acquired_at) VALUES (?,?,?)",
                      (user_id, code, _now()))
            c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at) VALUES (?,?,?,?)",
                      (user_id, -int(it["price"]), f"买装扮 {it['name']}", _now()))
        return {"code": code, "points": self.get_wallet(user_id)["points"]}

    def equip_item(self, user_id: int, code: str | None = None,
                   kind: str | None = None) -> dict:
        import json as _json
        with self.conn() as c:
            u = c.execute("SELECT equipped FROM users WHERE id=?", (user_id,)).fetchone()
            if not u:
                raise StoreError("没有这个用户。")
            try:
                eq = _json.loads(u["equipped"] or "{}")
            except Exception:
                eq = {}
            if code:
                it = c.execute("SELECT kind FROM shop_items WHERE code=?", (code,)).fetchone()
                if not it:
                    raise StoreError("没有这个商品。")
                if not c.execute("SELECT 1 FROM user_items WHERE user_id=? AND code=?",
                                 (user_id, code)).fetchone():
                    raise StoreError("还没买这个。")
                eq[it["kind"]] = code
            elif kind:
                eq.pop(kind, None)
            c.execute("UPDATE users SET equipped=? WHERE id=?",
                      (_json.dumps(eq, ensure_ascii=False), user_id))
        return eq

    def use_blueprint(self, user_id: int, blueprint_id: int) -> dict:
        """第一次要用这张蓝图：作者/管理员免，其他扣积分（作者也得积分）。"""
        from . import economy
        with self.conn() as c:
            u = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            b = c.execute("SELECT * FROM blueprints WHERE id=?", (blueprint_id,)).fetchone()
            if not u or not b:
                raise StoreError("没找到用户或蓝图。")
            if int(u["level"] or 5) <= 2 or b["author_id"] == user_id or b["uploader_id"] == user_id:
                return {"charged": 0, "reason": "owner_or_admin"}
            if c.execute("SELECT 1 FROM blueprint_purchases WHERE user_id=? AND blueprint_id=?",
                         (user_id, blueprint_id)).fetchone():
                return {"charged": 0, "reason": "already"}
            price = max(0, int(b["price"] if b["price"] is not None else 1))
            if int(u["points"] or 0) < price:
                raise StoreError(f"积分不够：这张要 {price} 积分，你还有 {int(u['points'] or 0)}。"
                                 " 去「我的」签到赚积分。")
            if price:
                c.execute("UPDATE users SET points=points-? WHERE id=?", (price, user_id))
                c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at)"
                          " VALUES (?,?,?,?)", (user_id, -price, f"使用蓝图 #{blueprint_id}", _now()))
                if b["author_id"]:
                    fee = price * economy.PLATFORM_CUT_PERCENT // 100
                    share = price - fee
                    c.execute("UPDATE users SET points=points+?, author_points=author_points+?"
                              " WHERE id=?", (share, share, b["author_id"]))
                    c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at)"
                              " VALUES (?,?,?,?)",
                              (b["author_id"], share, f"蓝图被使用 #{blueprint_id}（扣平台5%）", _now()))
                    if fee:
                        c.execute("INSERT INTO point_logs (user_id, delta, reason, created_at)"
                                  " VALUES (?,?,?,?)",
                                  (0, fee, f"平台抽成5% #{blueprint_id}", _now()))
            c.execute("INSERT OR IGNORE INTO blueprint_purchases"
                      " (user_id, blueprint_id, price, created_at) VALUES (?,?,?,?)",
                      (user_id, blueprint_id, price, _now()))
        return {"charged": price, "reason": "paid", "points": max(0, int(u["points"]) - price)}

    def set_sponsor(self, user_id: int, on: bool) -> dict:
        """管理员手动设/取消「星冕赞助者」荣誉称号（没有会员权益）。"""
        with self.conn() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise StoreError("没有这个用户。")
            if on:
                c.execute("UPDATE users SET sponsor_since=? WHERE id=? AND sponsor_since=0",
                          (_now(), user_id))
            else:
                c.execute("UPDATE users SET sponsor_since=0 WHERE id=?", (user_id,))
        return self.get_user(user_id) or {}

    def list_sponsors(self, q: str = "") -> list[dict]:
        sql = "SELECT * FROM users WHERE sponsor_since>0"
        args: list[Any] = []
        if q:
            like = f"%{q}%"
            sql += " AND (username LIKE ? OR display_name LIKE ?)"
            args += [like, like]
        sql += " ORDER BY sponsor_since ASC, id ASC"
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def get_previews(self, blueprint_ids: list[int]) -> dict[int, str]:
        if not blueprint_ids:
            return {}
        qm = ",".join("?" * len(blueprint_ids))
        with self.conn() as c:
            rows = c.execute(
                f"SELECT blueprint_id, data FROM blueprint_previews WHERE blueprint_id IN ({qm})",
                blueprint_ids).fetchall()
        return {int(r["blueprint_id"]): r["data"] for r in rows}

    def set_preview(self, blueprint_id: int, data: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO blueprint_previews (blueprint_id, data, updated_at)"
                      " VALUES (?,?,?) ON CONFLICT(blueprint_id) DO UPDATE SET"
                      " data=excluded.data, updated_at=excluded.updated_at",
                      (blueprint_id, data, _now()))

    def add_blueprint_version(self, old_id: int, new_id: int, actor_id: int) -> None:
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO blueprint_versions"
                      " (old_blueprint_id, new_blueprint_id, created_by, created_at)"
                      " VALUES (?,?,?,?)", (old_id, new_id, actor_id, _now()))

    def latest_version(self, blueprint_id: int) -> int | None:
        with self.conn() as c:
            r = c.execute("SELECT new_blueprint_id FROM blueprint_versions"
                          " WHERE old_blueprint_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                          (blueprint_id,)).fetchone()
        return int(r[0]) if r else None

    def follow(self, follower_id: int, followed_id: int, on: bool | None = None) -> bool:
        if int(follower_id) == int(followed_id):
            raise StoreError("不能关注自己。")
        with self.conn() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=?", (followed_id,)).fetchone():
                raise StoreError("没有这个用户。")
            cur = c.execute("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?",
                            (follower_id, followed_id)).fetchone()
            if on is None:
                on = not cur
            if on:
                c.execute("INSERT OR IGNORE INTO follows (follower_id, followed_id, created_at)"
                          " VALUES (?,?,?)", (follower_id, followed_id, _now()))
            else:
                c.execute("DELETE FROM follows WHERE follower_id=? AND followed_id=?",
                          (follower_id, followed_id))
        return bool(on)

    def is_following(self, follower_id: int, followed_id: int) -> bool:
        with self.conn() as c:
            return bool(c.execute("SELECT 1 FROM follows WHERE follower_id=? AND followed_id=?",
                                  (follower_id, followed_id)).fetchone())

    def follow_counts(self, user_id: int) -> dict:
        with self.conn() as c:
            return {
                "followers": c.execute("SELECT COUNT(*) FROM follows WHERE followed_id=?",
                                       (user_id,)).fetchone()[0],
                "following": c.execute("SELECT COUNT(*) FROM follows WHERE follower_id=?",
                                       (user_id,)).fetchone()[0],
            }

    def list_following(self, user_id: int) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT u.* FROM follows f JOIN users u ON u.id=f.followed_id"
                " WHERE f.follower_id=? ORDER BY f.created_at DESC, u.id",
                (user_id,)).fetchall()]

    def list_followers(self, user_id: int) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT u.* FROM follows f JOIN users u ON u.id=f.follower_id"
                " WHERE f.followed_id=? ORDER BY f.created_at DESC, u.id",
                (user_id,)).fetchall()]

    def profile_stats(self, user_id: int) -> dict:
        with self.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM blueprints WHERE author_id=? AND status='published'",
                          (user_id,)).fetchone()[0]
            uses = c.execute(
                "SELECT COUNT(*) FROM usage u JOIN blueprints b ON b.id=u.blueprint_id"
                " WHERE b.author_id=?", (user_id,)).fetchone()[0]
            r = c.execute(
                "SELECT AVG(x.stars), COUNT(*) FROM ratings x JOIN blueprints b ON b.id=x.blueprint_id"
                " WHERE b.author_id=?", (user_id,)).fetchone()
            bp_titles = c.execute(
                "SELECT title FROM blueprints WHERE author_id=? AND status='published'"
                " ORDER BY created_at DESC LIMIT 6", (user_id,)).fetchall()
        return {"blueprints": int(n), "uses": int(uses),
                "avg_rating": round(float(r[0]), 2) if r[0] is not None else None,
                "rating_count": int(r[1] or 0), "titles": [x[0] for x in bp_titles]}
