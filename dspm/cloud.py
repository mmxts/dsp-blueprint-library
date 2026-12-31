"""个人云备份。只在本人名下去重，库内原件始终通过受权限控制的引用读取。"""

from __future__ import annotations

import base64
import re
from contextlib import contextmanager
from time import time

from .bpcheck import MAX_TEXT_BYTES
from .cloud_format import identify
from .kinds import KINDS
from .originals import read_original
from .permissions import is_admin, level_of
from .store import StoreError

MAX_ITEMS = 2000
MAX_BYTES = 256 * 1024 * 1024


@contextmanager
def _account(app, uid, *, write=False):
    # uid 来自当前会话。等到写锁后再核对账号，防止解析文件期间权限已改变。
    if not app.remote or type(uid) is not int or not 0 < uid < 2**63:
        raise StoreError("请先登录远程蓝图库。")
    with app.store.conn() as c:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        user = c.execute("SELECT level FROM users WHERE id=?", (uid,)).fetchone()
        if not user or level_of(dict(user)) == 6:
            raise StoreError("当前账号不可使用云备份。")
        yield c


def _quota(c, uid, *, extra_count=0, extra_bytes=0):
    count, size = c.execute("SELECT count(*),COALESCE(sum(length(data)),0) FROM cloud_items"
                            " WHERE user_id=?", (uid,)).fetchone()
    if count + extra_count > MAX_ITEMS or size + extra_bytes > MAX_BYTES:
        raise StoreError("云备份超过账号容量，请先删除不需要的备份项。")


def entries(app, uid) -> dict:
    with _account(app, uid) as c:
        rows = c.execute("SELECT id,name,kind,fingerprint,blueprint_id IS NOT NULL AS reference"
                         " FROM cloud_items WHERE user_id=? ORDER BY id DESC", (uid,))
        return {"items": [dict(r, reference=bool(r["reference"])) for r in rows]}


def library(app, uid) -> dict:
    """收录本人投稿及订阅。同一条蓝图已有个人备份时保留原件。超过限额整批回滚。"""
    with _account(app, uid, write=True) as c:
        rows = c.execute(
            "SELECT b.id,b.kind,upper(b.fingerprint),substr(b.title,1,100) FROM blueprints b"
            " WHERE b.status='published' AND (b.author_id=? OR b.uploader_id=? OR EXISTS"
            " (SELECT 1 FROM subscriptions s WHERE s.user_id=? AND s.blueprint_id=b.id))"
            " ORDER BY b.id LIMIT ?", (uid, uid, uid, MAX_ITEMS + 1)).fetchall()
        if len(rows) > MAX_ITEMS:
            raise StoreError("投稿和订阅超出云备份项数上限。")
        refs = []
        for bid, kind, fp, title in rows:
            pattern = r"[0-9A-F]{64}" if kind == "mecha" else r"[0-9A-F]{32}"
            if kind not in KINDS or not isinstance(fp, str) or not re.fullmatch(pattern, fp):
                continue
            # 部分旧标题为空或带控制字符，不让单条旧记录阻塞整个清单。
            name = "".join(ch if ch.isprintable() else " " for ch in title).strip() if isinstance(title, str) else ""
            refs.append((uid, kind, fp, name or "未命名蓝图", bid))
        added = c.executemany(
            "INSERT INTO cloud_items(user_id,kind,fingerprint,name,blueprint_id) VALUES(?,?,?,?,?)"
            " ON CONFLICT(user_id,kind,fingerprint) DO NOTHING", refs).rowcount
        _quota(c, uid)
        return {"count": added}


def _decode(encoded, kind, fp):
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_TEXT_BYTES + 2) // 3):
        raise StoreError("备份文件编码或大小无效。")
    try:
        data = base64.b64decode(encoded, validate=True)
        actual = identify(data)
    except ValueError as exc:
        raise StoreError("备份文件校验失败。") from exc
    if actual != (kind, fp):
        raise StoreError("备份文件与声明的类型或指纹不一致。")
    return data


def put(app, uid, body) -> dict:
    kind, fp = body["kind"], body["fingerprint"]
    reference_only = body["reference_only"]
    if reference_only and "data" in body:
        raise StoreError("订阅蓝图只允许备份引用。")
    # 先在事务外解析文件。即使探测时未匹配，写入时也要再查一次公共库。
    data = _decode(body["data"], kind, fp) if "data" in body else None
    with _account(app, uid, write=True) as c:
        existing = c.execute("SELECT id,blueprint_id FROM cloud_items WHERE user_id=? AND kind=? AND fingerprint=?",
                             (uid, kind, fp)).fetchone()
        if existing and existing["blueprint_id"] is None:
            return {"status": "exists"}
        matches = c.execute("SELECT id,kind,status,author_id,uploader_id FROM blueprints"
                            " WHERE fingerprint=? COLLATE NOCASE LIMIT 2",
                            (fp,)).fetchall()
        if len(matches) > 1:
            return {"status": "unavailable"}
        bp = matches[0] if matches else None
        if bp and bp["kind"] != kind:
            return {"status": "unavailable"}
        if existing and (not bp or existing["blueprint_id"] != bp["id"]):
            return {"status": "unavailable"}
        if bp and bp["status"] != "published":
            # 本人持有本地原件时，可将已失效的投稿引用改存私有副本。绝不读取下架原件。
            if reference_only or uid not in (bp["author_id"], bp["uploader_id"]):
                return {"status": "unavailable"}
            bp = None
        if bp:
            if existing:
                return {"status": "exists"}
            data = None
        elif reference_only:
            return {"status": "unavailable"}
        _quota(c, uid, extra_count=0 if existing else 1, extra_bytes=len(data) if data else 0)
        if not bp and data is None:
            return {"status": "need_data"}
        if existing:
            # 改存私有副本时分配新编号，防止另一台设备拿旧引用清单误删新原件。
            c.execute("DELETE FROM cloud_items WHERE id=? AND user_id=?", (existing["id"], uid))
        c.execute("INSERT INTO cloud_items(user_id,kind,fingerprint,name,blueprint_id,data)"
                  " VALUES(?,?,?,?,?,?)", (uid, kind, fp, body["name"], bp["id"] if bp else None, data))
        return {"status": "saved"}


def _reference(c, uid, item):
    bp = c.execute("SELECT b.id,b.kind,b.fingerprint,b.size_bytes,b.status,b.author_id,b.uploader_id,b.price,u.level"
                   " FROM blueprints b JOIN users u ON u.id=? WHERE b.id=?", (uid, item["blueprint_id"])).fetchone()
    if not bp or bp["status"] != "published":
        return "unavailable", None
    if (bp["kind"] != item["kind"] or not isinstance(bp["fingerprint"], str)
            or bp["fingerprint"].upper() != item["fingerprint"]):
        return "denied", None
    if uid in (bp["author_id"], bp["uploader_id"]):
        return "owner", dict(bp)
    # 订阅本身不代表已购，旧数据可能只有订阅记录。禁止自动付费。
    if is_admin({"level": bp["level"]}) or bp["price"] == 0 or c.execute(
            "SELECT 1 FROM blueprint_purchases WHERE user_id=? AND blueprint_id=?", (uid, bp["id"])).fetchone():
        return "subscribe", dict(bp)
    return "payment", None


def restore(app, uid, item_id) -> dict:
    with _account(app, uid) as c:
        item = c.execute("SELECT kind,fingerprint,blueprint_id,data FROM cloud_items"
                         " WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not item:
            raise StoreError("找不到此备份项。")
        if item["blueprint_id"] is not None:
            status, bp = _reference(c, uid, item)
            if not bp:
                return {"status": status}
    try:
        if item["blueprint_id"] is None:
            data = item["data"]
            if identify(data) != (item["kind"], item["fingerprint"]):
                return {"status": "unavailable"}
        else:
            data = read_original(app.upload_dir, bp)
    except (OSError, ValueError):
        return {"status": "unavailable"}

    # 读盘和校验可能耗时，结束后在同一事务内确认仍有权读取并恢复订阅。
    with _account(app, uid, write=True) as c:
        if not c.execute("SELECT 1 FROM cloud_items WHERE id=? AND user_id=?", (item_id, uid)).fetchone():
            return {"status": "unavailable"}
        if item["blueprint_id"] is not None:
            status, bp = _reference(c, uid, item)
            if not bp:
                return {"status": status}
            if status == "subscribe":
                added = c.execute("INSERT OR IGNORE INTO subscriptions(user_id,blueprint_id,created_at)"
                                  " VALUES(?,?,?)", (uid, bp["id"], int(time())))
                if added.rowcount:
                    app.store._update_author_exp(c, blueprint_id=bp["id"])
    return {"status": "ok", "data": base64.b64encode(data).decode("ascii")}


def delete(app, uid, item_id) -> dict:
    with _account(app, uid, write=True) as c:
        result = c.execute("DELETE FROM cloud_items WHERE id=? AND user_id=?", (item_id, uid))
        if not result.rowcount:
            raise StoreError("找不到此备份项。")
    return {"deleted": True}
