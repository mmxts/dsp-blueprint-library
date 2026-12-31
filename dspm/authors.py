"""从蓝图说明文字里找署名（作者 / 修改 / 整理…）。

戴森球蓝图老版本的 BLUEPRINT 头部没有作者字段（0.10 以前的头部 11/12 段，没有姓名），
署名基本都在 long_desc 里，所以只能从描述文字里挖：

    作者：黑雾饲养员 修改：TTenYX
    作者：bWFuanVzYWth、重装小兔 修改：TTenYX
    作者b站id：晨隐_
    作者重装小兔
    By 欧皇血统皮皮御

只做“有痕迹就认”：认不出来的默认叫「公用」，不瞎猜。
"""

from __future__ import annotations

import re
import time
from collections import Counter

PUBLIC_AUTHOR = "佚名"

# 这些词一出现，说明“作者：”后面跟的是一句话而不是人名
_BAD_WORDS = ("版权", "请", "同时", "可按需", "请勿", "建议", "需要", "注意", "禁止",
              "未知", "找不到", "不详", "佚名", "忘了", "本人", "作者", "改良者")
_LABEL_RE = re.compile(
    r"\s*(?:修改整理|整理修改|修改者|修改内容|修改|整理者|整理|调整|改良者|改良|"
    r"说明|布局|参考|视频|联系|版权|需求|生产|注意|建议|备注|来源|搬运|"
    r"更新版本|版本|b站视频|bilibili|BV[0-9A-Za-z]+)\s*[:：]")
_AUTHOR_RE = re.compile(
    r"(?:原作者|作者|author)\s*(?:b\s*站|B站|bilibili|qq|QQ)?\s*(?:id)?\s*[:：]?\s*([^\n\r]+)",
    re.IGNORECASE)
_ROLE_RE = re.compile(
    r"(?:修改整理|整理修改|修改者|修改|整理者|整理|调整|改良者|改良|搬运|优化|重置)\s*[:：]\s*([^\n\r]+)")
_SPLIT_RE = re.compile(r"[、,，;；/|+＆&]|\s{2,}")


def _clean_token(tok: str) -> str | None:
    tok = (tok or "").strip().strip(" 　.。;；:：,，、")
    if not tok:
        return None
    # 去掉括号里的补充说明（b站、贴吧均同名…）
    tok = re.split(r"[（(]", tok, 1)[0].strip()
    tok = re.sub(r"^(?:b站|B站|bilibili|bili)\s*(?:id)?\s*[:：]?\s*", "", tok, flags=re.I)
    tok = re.sub(r"^(?:qq|QQ)\s*[:：]?\s*", "QQ", tok)
    tok = re.sub(r"^(?:b站|B站)\s*", "", tok)
    if not tok:
        return None
    if any(w in tok for w in _BAD_WORDS):
        return None
    if re.fullmatch(r"QQ?\d{5,12}.*", tok):
        m = re.search(r"\d{5,12}", tok)
        return "QQ" + m.group(0) if m else None
    if re.fullmatch(r"\d{5,12}", tok):
        return "QQ" + tok
    if len(tok) > 24:
        return None
    if re.search(r"[，。！？!?；;]", tok):
        return None
    return tok.strip() or None


def _tokens_from_tail(tail: str) -> list[str]:
    cut = _LABEL_RE.split(tail)[0]
    cut = re.sub(r"[（(][^）)]*[）)]", "", cut)  # 整段括号说明先拿掉，免得把“贴吧”等当人名
    out = []
    for part in _SPLIT_RE.split(cut):
        part = re.split(r"[（(]", part, 1)[0]  # 没闭合的括号也截掉
        name = _clean_token(part)
        if name:
            out.append(name)
    return out


def extract_author_names(description: str) -> list[str]:
    """只认“作者/原作者/author”标出来的名字（可以多个）。"""
    text = description or ""
    out: list[str] = []
    for m in _AUTHOR_RE.finditer(text):
        out.extend(_tokens_from_tail(m.group(1)))
    # “原作者未知，改良者‘环保邪教’” 这种写法：改良的人也算署名
    for m in re.finditer(r"改良者\s*[:：]?\s*[“\"'‘]?([^”\"'’\s，,。]{1,16})", text):
        name = _clean_token(m.group(1))
        if name:
            out.append(name)
    return list(dict.fromkeys(out))


def extract_modifier_names(description: str) -> list[str]:
    text = description or ""
    out: list[str] = []
    for m in _ROLE_RE.finditer(text):
        out.extend(_tokens_from_tail(m.group(1)))
    return list(dict.fromkeys(out))


def normalize_names(names, *, known: set[str] | None = None) -> list[str]:
    """合并明显同一人的写法：'慢慢下天山 可按需…' → '慢慢下天山'、'作者 b站…' 已在上一步洗。"""
    known = known or set()
    out: list[str] = []
    for n in names:
        n = (n or "").strip()
        if not n:
            continue
        # 有空格且开头是已知名字（例：“慢慢下天山 可按需扩大产线规模”）
        hit = None
        for k in known:
            if len(k) >= 2 and n.startswith(k) and len(n) > len(k):
                hit = k
                break
        if hit:
            n = hit
        if n not in out:
            out.append(n)
    return out


def canonicalize_all(descriptions: list[str]) -> tuple[list[list[str]], list[str]]:
    """两遍：先数名字，再合并带注释尾巴的写法。返回（每条的作者，全部名字）。"""
    first: list[list[str]] = [extract_author_names(d) for d in descriptions]
    counts = Counter(n for names in first for n in names)
    known = {n for n, c in counts.items() if c >= 2}
    result: list[list[str]] = []
    all_names: list[str] = []
    for names in first:
        got = normalize_names(names, known=known)
        result.append(got)
        for n in got:
            if n not in all_names:
                all_names.append(n)
    return result, all_names


CLAIM_PERIOD_SECONDS = 365 * 24 * 3600


def claim_cutoff(store) -> int | None:
    """正式版发布 + 1 年。没设 formal_release_at 就是 None。"""
    try:
        raw = store.get_setting("formal_release_at")
        released = int(raw or 0)
        return released + CLAIM_PERIOD_SECONDS if released > 0 else None
    except (TypeError, ValueError):
        return None


def expire_unclaimed_authors(store, now: int | None = None) -> dict:
    """作者账号一年没登录过 → 注销；他名下蓝图的作者改回「佚名」。

    认领 = 作者账号第一次登录。已登录过（claimed_at）的不会被清。
    """
    cutoff = claim_cutoff(store)
    now = int(now if now is not None else time.time())
    if cutoff is None or now < cutoff:
        return {"expired": 0, "cutoff": cutoff, "ids": []}
    with store.conn() as c:
        # 与首次登录互斥。部分旧库已有认领列却未回填，登录时间本身也能证明认领。
        c.execute("BEGIN IMMEDIATE")
        rows = c.execute(
            "SELECT id FROM users WHERE is_author=1 AND role<>'admin' AND level>2"
            " AND claimed_at IS NULL AND COALESCE(first_login_at,0)=0"
            " AND COALESCE(last_login_at,0)=0"
            # 有实际操作的旧账号也不能当作未认领的预置账号，避免误删其收藏、购买或订阅。
            " AND NOT EXISTS (SELECT 1 FROM sessions WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM user_favorites WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM blueprint_history WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM subscriptions WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM usage WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM ratings WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM blueprint_purchases WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM user_items WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM follows WHERE follower_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM reports WHERE reporter_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM arbitration_votes WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM arbitration_comments WHERE user_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM discussion_blocks WHERE owner_id=users.id)"
            " AND NOT EXISTS (SELECT 1 FROM discussion_reports WHERE reporter_id=users.id)"
            " AND COALESCE(points,0)=0 AND COALESCE(author_points,0)=0"
            " AND COALESCE(last_checkin_day,'')=''").fetchall()
        ids = [int(r["id"]) for r in rows]
        for uid in ids:
            c.execute("UPDATE blueprints SET author_name='佚名', author_id=NULL"
                      " WHERE author_id=?", (uid,))
            c.execute("UPDATE blueprints SET uploader_id=NULL WHERE uploader_id=?", (uid,))
            c.execute("DELETE FROM follows WHERE followed_id=?", (uid,))
            c.execute("DELETE FROM user_favorite_pauses WHERE user_id=?", (uid,))
            c.execute("DELETE FROM settings WHERE key=? OR (key='active_user_id' AND value=?)",
                      (f"record_history:{uid}", str(uid)))
            c.execute("DELETE FROM users WHERE id=?", (uid,))
    return {"expired": len(ids), "cutoff": cutoff, "ids": ids}
