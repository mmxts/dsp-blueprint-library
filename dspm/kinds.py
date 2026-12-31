"""蓝图三大类型。参 dysonsphereblueprints.com 的分法：工厂 / 戴森球 / 机甲。"""

from __future__ import annotations

from pathlib import Path

KINDS = ("factory", "dyson_sphere", "mecha")
KIND_LABELS = {"factory": "工厂", "dyson_sphere": "戴森球", "mecha": "机甲"}
KIND_EXT = {"factory": ".txt", "dyson_sphere": ".txt", "mecha": ".mecha"}
RETIRED_CATEGORIES = frozenset({"蓝图博物馆", "仙术"})
# 保留旧投稿页的常用分类，空库也能发布第一张蓝图。
DEFAULT_CATEGORIES = ("工厂", "超市", "戴森球", "机甲", "黑盒", "蓝图制作组件", "蓝图测试工具", "其他")


def selectable_category(path: str) -> bool:
    """目录来自已有蓝图，不能把未分类、废弃分类或异常路径带回新稿。"""
    if not isinstance(path, str) or len(path) > 200 or not path.isprintable() or "\\" in path:
        return False
    return all(part and part == part.strip() and part not in (".", "..", "未分类")
               and part not in RETIRED_CATEGORIES for part in path.split("/"))


def kind_label(kind: str | None) -> str:
    return KIND_LABELS.get(kind or "factory", "工厂")


def valid_kind(kind: str | None) -> str:
    k = (kind or "factory").strip().lower()
    return k if k in KINDS else "factory"


def upload_path(upload_dir: str | Path, fingerprint: str, kind: str | None) -> Path:
    """服务器保存上传原件的路径：文本蓝图 .txt，机甲 .mecha。"""
    return Path(upload_dir) / (fingerprint + KIND_EXT.get(kind or "factory", ".txt"))
