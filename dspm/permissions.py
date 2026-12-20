"""权限等级。

1 = 天尊（最高，创始人）     2 = 管理员（能进管理端）
3 = 风纪委员（举报排最前）   4 = 认证成员（无会员/付费含义）
5 = 普通用户                 6 = 游客（没登录，只读）

等级名字可以改，存在 settings 的 level_names 里。
"""

from __future__ import annotations

DEFAULT_LEVEL_NAMES = {
    1: "天尊",
    2: "管理员",
    3: "风纪委员",
    4: "认证成员",
    5: "普通用户",
    6: "游客",
}
LEVELS = tuple(DEFAULT_LEVEL_NAMES)


def level_of(user: dict | None) -> int:
    if not user:
        return 6
    try:
        n = int(user.get("level") or 5)
    except (TypeError, ValueError):
        n = 5
    return n if n in DEFAULT_LEVEL_NAMES else 5


def is_admin(user: dict | None) -> bool:
    """1(天尊) / 2(管理员) 才能进管理端。"""
    return bool(user) and level_of(user) <= 2


def is_top(user: dict | None) -> bool:
    return bool(user) and level_of(user) == 1


def get_level_names(store) -> dict[int, str]:
    out = dict(DEFAULT_LEVEL_NAMES)
    try:
        raw = store.json_setting("level_names", None)
    except Exception:
        raw = None
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                kk = int(k)
            except (TypeError, ValueError):
                continue
            if kk in out and isinstance(v, str) and v.strip():
                out[kk] = v.strip()[:16]
    return out


def set_level_names(store, names: dict) -> dict[int, str]:
    cur = get_level_names(store)
    for k, v in (names or {}).items():
        try:
            kk = int(k)
        except (TypeError, ValueError):
            continue
        if kk in cur and isinstance(v, str) and v.strip():
            cur[kk] = v.strip()[:16]
    store.set_json_setting("level_names", {str(k): v for k, v in cur.items()})
    return cur


def level_name(store, level: int) -> str:
    return get_level_names(store).get(level, str(level))
