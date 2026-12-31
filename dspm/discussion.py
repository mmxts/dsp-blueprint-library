"""裁决庭的发言管理。讨论用发言编号定位，投票理由用案号、投票人和版本定位。"""

from __future__ import annotations

from contextlib import contextmanager
from time import time

from .permissions import is_admin, level_of
from .store import StoreError, VersionConflict


@contextmanager
def _session(store, uid, *, write=False, admin=False):
    # 角色可能已在登录后变化，和实际操作共用同一事务。
    with store.conn() as c:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        row = c.execute("SELECT level FROM users WHERE id=?", (uid,)).fetchone()
        if not row or level_of(dict(row)) == 6 or (admin and not is_admin(dict(row))):
            raise StoreError("当前账号无权执行该操作。")
        yield c


def avatars(store, user_ids: list[int]) -> dict[str, str]:
    """名单按页去重后请求。只读公开头像，不在每案、每条发言中重复载入图片。"""
    if not user_ids:
        return {}
    if len(user_ids) > 20:
        raise StoreError("一次最多读取 20 个头像。")
    marks = ",".join("?" for _ in user_ids)
    with store.conn() as c:
        rows = c.execute("SELECT id,CASE WHEN typeof(avatar)='text' AND length(CAST(avatar AS BLOB))<=1048576"
                         f" THEN avatar ELSE '' END FROM users WHERE id IN ({marks})", user_ids)
        return {str(uid): avatar for uid, avatar in rows}


def set_block(store, uid: int, target_id: int, blocked: bool) -> dict:
    if uid == target_id or type(blocked) is not bool:
        raise StoreError("黑名单操作无效。")
    with _session(store, uid, write=True) as c:
        if blocked:
            if not c.execute("SELECT 1 FROM users WHERE id=?", (target_id,)).fetchone():
                raise StoreError("用户不存在。")
            c.execute("INSERT OR IGNORE INTO discussion_blocks(owner_id,target_id,created_at) VALUES(?,?,?)",
                      (uid, target_id, int(time())))
        else:
            c.execute("DELETE FROM discussion_blocks WHERE owner_id=? AND target_id=?", (uid, target_id))
    return {"blocked": blocked}


def blocks(store, uid: int) -> dict:
    with _session(store, uid) as c:
        rows = c.execute(
            "SELECT b.target_id AS user_id, COALESCE(NULLIF(u.display_name,''),u.username,'已注销') AS user_name"
            " FROM discussion_blocks b LEFT JOIN users u ON u.id=b.target_id WHERE b.owner_id=?"
            " ORDER BY b.created_at DESC,b.target_id DESC", (uid,))
        return {"items": [dict(row) for row in rows]}


def _target(c, case_id, kind, target_id, revision):
    if any(type(i) is not int or not 0 < i < 2**63 for i in (case_id, target_id, revision)):
        raise StoreError("发言编号或版本无效。")
    if kind == "comment":
        sql = "SELECT user_id,user_name,text,1 AS revision FROM arbitration_comments WHERE case_id=? AND id=?"
    elif kind == "vote":
        sql = ("SELECT user_id,user_name,comment AS text,revision FROM arbitration_votes"
               " WHERE case_id=? AND user_id=?")
    else:
        raise StoreError("发言类型无效。")
    return c.execute(sql, (case_id, target_id)).fetchone()


def _clear(c, case_id, kind, target_id):
    # 持有写锁且刚核对了快照。只清除文字，保留原投票及发言请求编号，避免重试复活。
    if kind == "comment":
        c.execute("UPDATE arbitration_comments SET text='' WHERE case_id=? AND id=?", (case_id, target_id))
    else:
        c.execute("UPDATE arbitration_votes SET comment='',revision=revision+1 WHERE case_id=? AND user_id=?",
                  (case_id, target_id))


def delete(store, uid, case_id, kind, target_id, revision) -> dict:
    with _session(store, uid, write=True) as c:
        row = _target(c, case_id, kind, target_id, revision)
        if not row or row["user_id"] != uid:
            raise StoreError("只能删除自己的发言。")
        if row["revision"] != revision or not row["text"]:
            raise VersionConflict("发言已修改或删除，请刷新后再试。")
        _clear(c, case_id, kind, target_id)
    return {"deleted": True}


def report(store, uid, case_id, kind, target_id, revision, reason) -> dict:
    if (not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500 or "\x00" in reason
            or any("\ud800" <= ch <= "\udfff" for ch in reason)):
        raise StoreError("请填写 1～500 字的举报理由。")
    with _session(store, uid, write=True) as c:
        row = _target(c, case_id, kind, target_id, revision)
        if not row or row["user_id"] == uid:
            raise StoreError("只能举报其他人的发言。")
        key = (case_id, kind, target_id, revision, uid)
        old = c.execute("SELECT id FROM discussion_reports WHERE case_id=? AND kind=? AND target_id=?"
                        " AND revision=? AND reporter_id=?", key).fetchone()
        if old:
            return {"id": old["id"], "created": False}
        if row["revision"] != revision or not row["text"]:
            raise VersionConflict("发言已修改或删除，请刷新后再试。")
        result = c.execute("INSERT INTO discussion_reports(case_id,kind,target_id,revision,reporter_id,"
                           " user_id,user_name,text,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (*key, row["user_id"], row["user_name"] or "", row["text"], reason.strip(), int(time())))
        return {"id": result.lastrowid, "created": True}


def reports(store, uid, before=None) -> dict:
    with _session(store, uid, admin=True) as c:
        sql = ("SELECT id,case_id,kind,target_id,revision,user_id,user_name,text,reporter_id,reason,created_at,status"
               " FROM discussion_reports WHERE status='open'")
        if before is not None:
            sql += " AND id<?"
        rows = c.execute(sql + " ORDER BY id DESC LIMIT 21", (before,) if before is not None else ()).fetchall()
        return {"items": [dict(r) for r in rows[:20]], "next_before": rows[19]["id"] if len(rows) > 20 else None}


def resolve(store, uid, report_id, status) -> dict:
    if status not in ("resolved", "dismissed"):
        raise StoreError("请选择处理或驳回。")
    with _session(store, uid, write=True, admin=True) as c:
        report = c.execute("SELECT * FROM discussion_reports WHERE id=?", (report_id,)).fetchone()
        if not report:
            raise StoreError("没有这条讨论举报。")
        if report["status"] != "open":
            raise VersionConflict("这条举报已处理，请刷新后再试。")
        removed = False
        if status == "resolved":
            key = (report["case_id"], report["kind"], report["target_id"])
            row = _target(c, *key, report["revision"])
            # 旧版客户端回退后可能更新了文字却没更新版本，因此还要核对内容和作者。
            if row and all(row[field] == report[field] for field in ("revision", "user_id", "text")):
                _clear(c, *key)
                removed = True
        c.execute("UPDATE discussion_reports SET status=?,handled_by=?,handled_at=? WHERE id=?",
                  (status, uid, int(time()), report_id))
    return {"status": status, "removed": removed}
