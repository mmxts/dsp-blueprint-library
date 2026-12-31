"""发行版控制入口显示。管理权限始终由服务端根据登录会话判定。"""

import sys


def edition() -> str:
    return getattr(sys, "_dspm_edition", "standard")


def label() -> str:
    return {"user": "Beta 用户端", "admin": "Beta 管理员端"}.get(edition(), "")


def admin_enabled() -> bool:
    return edition() in ("admin", "standard")
