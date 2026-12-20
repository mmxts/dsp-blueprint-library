"""按标题/说明自动打标签（参考 dysonsphereblueprints 的标签过滤 + 原文件夹分类）。

给 2333 张导入蓝图“粗分”一批跨目录标签：有/无增产剂、有密铺、黑盒、超市、品种等。
以后发布者上传时自己勾（SubmitPage 的常用标签）。
"""

from __future__ import annotations

import re

from .product_data import (
    GROUP_ORDER,
    PRODUCT_GROUPS,
    PRODUCT_TO_GROUP,
    RECIPE_IO,
)

# 只要出现这些词就加标签（后面还加了例外判断）
KEYWORDS = {
    "新手": ["新手"],
    "黑盒": ["黑盒"],
    "超市": ["超市"],
    "白糖": ["白糖", "宇宙矩阵"],
    "蓝糖": ["蓝糖", "电磁矩阵"],
    "红糖": ["红糖", "能量矩阵"],
    "黄糖": ["黄糖", "结构矩阵"],
    "紫糖": ["紫糖", "信息矩阵"],
    "绿糖": ["绿糖", "引力矩阵"],
    "太阳帆": ["太阳帆"],
    "火箭": ["火箭"],
    "光子": ["光子"],
    "研究": ["研究"],
    "战斗": ["战斗", "黑雾", "导弹", "舰队"],
    "物流": ["物流"],
    "采矿": ["采矿"],
    "电力": ["电力", "发电"],
    "蓝图组件": ["蓝图制作常用组件", "组件", "模板"],
    "沙盒": ["沙盒"],
    "仙术": ["仙术"],
    "翘曲器": ["翘曲器"],
    "燃料棒": ["燃料棒"],
    "重氢": ["重氢"],
    "石墨烯": ["石墨烯"],
    "戴森球": ["戴森球", "戴森壳"],
    "冶炼": ["冶炼", "熔炉"],
    "化工": ["化工", "化工厂", "精炼厂", "原油精炼"],
    "制造": ["制造台", "制造"],
    "发电": ["发电", "太阳能", "风力", "火力发电"],
    "核能": ["核能", "核电站", "聚变"],
    "储存": ["储物仓", "仓储", "储液罐"],
    "黑雾": ["黑雾"],
    "引力透镜": ["引力透镜"],
    "粒子容器": ["粒子容器"],
    "粒子宽带": ["粒子宽带"],
    "量子芯片": ["量子芯片"],
    "处理器": ["处理器"],
    "电动机": ["电动机"],
    "电磁线圈": ["电磁线圈"],
    "电路板": ["电路板"],
    "微晶元件": ["微晶元件"],
    "推进器": ["推进器"],
    "钛合金": ["钛合金"],
    "碳纳米管": ["碳纳米管"],
    "硫酸": ["硫酸"],
    "塑料": ["塑料"],
    "有机晶体": ["有机晶体"],
    "金刚石": ["金刚石"],
    "晶格硅": ["晶格硅"],
    "反物质": ["反物质"],
    "湮灭约束球": ["湮灭约束球"],
    "奇异物质": ["奇异物质"],
    "全珍奇": ["全珍奇", "全奇珍"],
    "原矿输入": ["原矿输入", "原矿直供", "原矿输入"],
}

# 给发布者勾选用的常用标签（词表）
TAG_VOCABULARY = [
    "有增产剂", "无增产剂", "有密铺", "无密铺", "黑盒", "超市", "新手",
    "白糖", "蓝糖", "红糖", "黄糖", "紫糖", "绿糖",
    "太阳帆", "火箭", "光子", "研究", "战斗", "物流", "采矿", "电力",
    "蓝图组件", "沙盒", "仙术", "翘曲器", "燃料棒", "重氢", "石墨烯", "戴森球",
    "冶炼", "化工", "制造", "发电", "核能", "储存", "黑雾", "引力透镜", "粒子容器",
    "粒子宽带", "量子芯片", "处理器", "电动机", "电磁线圈", "电路板", "微晶元件",
    "推进器", "钛合金", "碳纳米管", "硫酸", "塑料", "有机晶体", "金刚石", "晶格硅",
    "反物质", "湮灭约束球", "奇异物质", "全珍奇", "原矿输入", "非制造型蓝图",
]


def derive_tags(title: str = "", description: str = "", category: str = "",
                kind: str = "", category_path: str = "") -> list[str]:
    text = f"{title or ''} {description or ''} {category or ''} {category_path or ''}"
    low = text.lower()
    tags: list[str] = []

    # 增产剂：先看否定，再看好
    if any(w in text for w in ("无增产", "不增产", "无需增产", "不需要增产", "非增产", "不喷涂")):
        tags.append("无增产剂")
    elif "增产" in text or "喷涂" in text:
        tags.append("有增产剂")
    # 密铺
    if any(w in text for w in ("无密铺", "不密铺", "无需密铺")):
        tags.append("无密铺")
    elif "密铺" in text:
        tags.append("有密铺")

    for tag, words in KEYWORDS.items():
        if tag == "戴森球" and kind != "dyson_sphere" and "戴森球" not in text:
            continue
        if any(w.lower() in low for w in words):
            tags.append(tag)
    if kind == "mecha":
        tags.append("机甲外观")
    if kind == "dyson_sphere":
        tags.append("戴森球")
    # 去重，最多 12 个
    return list(dict.fromkeys(tags))[:12]


# ------------------------------------------------------------- 最终产物 / 产量
# 产物清单/分组/配方数据来自 DSQ（github.com/122474363/DSQ，GPL-3.0）的 data.js，
# 见 dspm/product_data.py。官方 152 个可生产产物，分：产品 / 消耗品 / 组件 / 建筑。
# 旧的口语名映射到 DSQ 官方名（白糖 -> 宇宙矩阵 ...）
_ALIAS_PAIRS = {
    "白糖": "宇宙矩阵", "蓝糖": "蓝矩阵", "红糖": "红矩阵", "黄糖": "黄矩阵",
    "紫糖": "紫矩阵", "绿糖": "绿矩阵", "黑棒": "氘核燃料棒", "氢燃料棒": "液氢燃料棒",
    "光子": "临界光子", "卡西米尔晶体": "卡西米尔晶片", "粒子宽带": "粒子带宽",
    "电磁线圈": "磁线圈", "反物质燃料棒": "反物质燃烧棒", "增产剂": "增产剂Mk.Ⅲ",
    "戴森球壳": "戴森球组件", "粒子容器": "粒子容器", "量子芯片": "量子芯片",
}
PRODUCT_ALIASES = {n: [n] for n in PRODUCT_TO_GROUP}
for _a, _c in _ALIAS_PAIRS.items():
    if _c in PRODUCT_ALIASES and _a not in PRODUCT_ALIASES[_c]:
        PRODUCT_ALIASES[_c].append(_a)
PRODUCTS = ([n for g in GROUP_ORDER for n in PRODUCT_GROUPS.get(g, [])]
            + ["机甲外观", "未分类"])
# 长的别名先匹配，避免 "反物质燃料棒" 被 "反物质" 抢走
_PRODUCT_LOOKUPS = sorted(
    [(alias, canon) for canon, aliases in PRODUCT_ALIASES.items() for alias in aliases],
    key=lambda x: -len(x[0]))


def infer_final_product(title: str = "", description: str = "",
                        category_path: str = "", kind: str = "") -> str:
    """文字层（标题/简介/原目录）猜产物；只有命中 DSQ 官方名或别名才认。"""
    text = f"{title or ''} {description or ''} {category_path or ''}"
    for alias, canon in _PRODUCT_LOOKUPS:
        if alias in text:
            return canon
    if kind == "mecha":
        return "机甲外观"
    if kind == "dyson_sphere":
        return "戴森球组件"
    return "未分类"


def final_product_from_recipes(recipe_ids, text: str = "") -> str:
    """用蓝图里建筑的 recipe_id + DSQ 配方图判断“终端产物”（只出不进的那个）。"""
    outs: set[str] = set()
    ins: set[str] = set()
    for rid in {int(x) for x in (recipe_ids or []) if x}:
        io = RECIPE_IO.get(rid)
        if io:
            outs.update(io[0])
            ins.update(io[1])
    finals = outs - ins
    if len(finals) == 1:
        return next(iter(finals))
    if "氢" in finals and len(finals) == 2:
        rest = finals - {"氢"}
        if len(rest) == 1:
            return next(iter(rest))
    if finals:
        low = text or ""
        for alias, canon in _PRODUCT_LOOKUPS:
            if canon in finals and alias in low:
                return canon
    return ""


def parse_per_minute(text: str = "", product: str = "") -> float:
    """从简介/标题里猜每分钟产量；作者上传的以自己填写为准。"""
    t = text or ""
    pats = [
        r"每分钟\s*(?:产量)?\s*[：:为=]?\s*(\d+(?:\.\d+)?)",
        r"(\d+(?:\.\d+)?)\s*(?:个)?\s*/\s*(?:min|分钟|分)",
        r"(\d+(?:\.\d+)?)\s*(?:个)?\s*每\s*分钟",
        r"(\d+(?:\.\d+)?)\s*(?:个)?\s*/\s*s\b",
        r"(\d+(?:\.\d+)?)\s*(?:个)?\s*每\s*秒",
    ]
    for i, pat in enumerate(pats):
        m = re.search(pat, t, re.IGNORECASE)
        if m:
            try:
                val = float(m.group(1))
                if i == 3 or i == 4:
                    val *= 60
                return round(val, 4) if val > 0 else 0
            except ValueError:
                pass
    # 标题里的 "120白糖" / "白糖600" 这种
    if product and product in PRODUCT_ALIASES:
        for alias in PRODUCT_ALIASES[product]:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:个)?\s*" + re.escape(alias), t)
            if not m:
                m = re.search(re.escape(alias) + r"\s*[：:×xX*\-]?\s*(\d+(?:\.\d+)?)", t)
            if m:
                try:
                    return float(m.group(1))
                except ValueError:
                    pass
    return 0.0


# 默认的标签页（像蛋神助手的“满声大婉/双满大婉”那种自定义筛选页）
DEFAULT_TAG_VIEWS = [
    {"name": "有增产剂", "criteria": {"tag": "有增产剂"}},
    {"name": "无增产剂", "criteria": {"without_tag": "有增产剂"}},
    {"name": "有密铺", "criteria": {"tag": "有密铺"}},
    {"name": "无密铺", "criteria": {"without_tag": "有密铺"}},
    {"name": "黑盒", "criteria": {"tag": "黑盒"}},
{"name": "超市", "criteria": {"tag": "超市"}},
{"name": "新手", "criteria": {"tag": "新手"}},
{"name": "非制造型蓝图", "criteria": {"tag": "非制造型蓝图"}},
]

VIEW_KEYS = ("kind", "category_top", "version_family", "tag", "without_tag", "q")


def normalize_criteria(raw: dict | None) -> dict:
    out = {}
    if not isinstance(raw, dict):
        return out
    for k in VIEW_KEYS:
        v = raw.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:80]
    return out
