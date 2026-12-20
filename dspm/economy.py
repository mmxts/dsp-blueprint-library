"""积分 / 签到 / 作者十级 / 赞助者 / 商城 的规则和常量（2026-12-20 v0.12）。"""

from __future__ import annotations

import json
import time

AUTHOR_LEVEL_THRESHOLDS = [0, 60, 200, 500, 1000, 2000, 4000, 7000, 12000, 20000]
AUTHOR_LEVEL_PRICE_CAPS = [1, 2, 3, 5, 8, 12, 20, 32, 50, 100]
AUTHOR_LEVEL_NAMES = ["初入星海", "蓝图学徒", "产线技师", "星际工程师", "戴森球建筑师",
                      "星海名家", "星系匠人", "银河导师", "宇宙名匠", "星海传说"]

CHECKIN_BASE = 10
PLATFORM_CUT_PERCENT = 5

# 作者经验只和“订阅量 + 评价”有关：
#   订阅 1 个 15 分；5 星 60 分、4 星 30 分、3 星 8 分、2 星 -20 分、1 星 -60 分
# 按 TTenYX 在这批合集里出现的 356 张署名量估算：哪怕每张只有 1 个订阅 + 1 个 5 星，
# 356*(15+60)=26700 > Lv.10 门槛 20000，所以 TT 这个量级能到顶；
# 普通作者几张图的好评只到 3~5 级，想上 10 级得靠长年积累。
RATING_EXP = {5: 60, 4: 30, 3: 8, 2: -20, 1: -60, 0: -60}
SUB_EXP = 15

# 积分商城：先用文字/emoji 图标；以后换真图
SHOP_ITEMS = [
    {"code": "title_tyson", "kind": "title", "name": "戴森球大亨", "price": 200,
     "description": "个人主页/评论里的金色头衔", "icon": "🏆"},
    {"code": "title_traveler", "kind": "title", "name": "光年旅人", "price": 100,
     "description": "到处跑的星际旅人头衔", "icon": "🌌"},
    {"code": "title_fisher", "kind": "title", "name": "摸鱼达人", "price": 30,
     "description": "摸鱼也要有头衔", "icon": "🐟"},
    {"code": "frame_orbit", "kind": "avatar_frame", "name": "星环头像框", "price": 60,
     "description": "头像旁边一圈行星环", "icon": "🪐"},
    {"code": "frame_bolt", "kind": "avatar_frame", "name": "电光头像框", "price": 80,
     "description": "蓝色闪电边边", "icon": "⚡"},
    {"code": "effect_aurora", "kind": "name_effect", "name": "极光名字特效", "price": 120,
     "description": "名字带青紫渐变", "icon": "✨"},
    {"code": "border_aurora", "kind": "blueprint_border", "name": "极光蓝图框", "price": 80,
     "description": "蓝图卡片用青色边框", "icon": "🟩"},
    {"code": "border_gold", "kind": "blueprint_border", "name": "熔金蓝图框", "price": 120,
     "description": "蓝图卡片用金色边框", "icon": "🟨"},
]


def author_experience(subs: int, star_counts: dict[int, int] | None = None) -> int:
    """订阅量 + 各星级评分数 → 作者经验（0 星按差评算）。"""
    total = int(subs or 0) * SUB_EXP
    for star, n in (star_counts or {}).items():
        try:
            total += int(RATING_EXP.get(int(star), 0)) * int(n or 0)
        except (TypeError, ValueError):
            continue
    return max(0, total)


def author_level(author_exp: int) -> int:
    """0 → Lv.1, 20000+ → Lv.10."""
    p = max(0, int(author_exp or 0))
    lvl = 1
    for i, th in enumerate(AUTHOR_LEVEL_THRESHOLDS):
        if p >= th:
            lvl = i + 1
    return lvl


def author_level_name(author_exp: int) -> str:
    lvl = author_level(author_exp)
    return f"Lv.{lvl} {AUTHOR_LEVEL_NAMES[lvl - 1]}"


def max_price_for(author_exp: int) -> int:
    return AUTHOR_LEVEL_PRICE_CAPS[author_level(author_exp) - 1]


def equipped_of(user: dict | None) -> dict:
    try:
        d = json.loads((user or {}).get("equipped") or "{}")
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}

