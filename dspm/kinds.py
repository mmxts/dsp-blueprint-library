"""蓝图三大类型。参 dysonsphereblueprints.com 的分法：工厂 / 戴森球 / 机甲。"""

from __future__ import annotations

from pathlib import Path

KINDS = ("factory", "dyson_sphere", "mecha")
KIND_LABELS = {"factory": "工厂", "dyson_sphere": "戴森球", "mecha": "机甲"}
KIND_EXT = {"factory": ".txt", "dyson_sphere": ".txt", "mecha": ".mecha"}


def kind_label(kind: str | None) -> str:
    return KIND_LABELS.get(kind or "factory", "工厂")


def valid_kind(kind: str | None) -> str:
    k = (kind or "factory").strip().lower()
    return k if k in KINDS else "factory"


def upload_path(upload_dir: str | Path, fingerprint: str, kind: str | None) -> Path:
    """服务器保存上传原件的路径：文本蓝图 .txt，机甲 .mecha。"""
    return Path(upload_dir) / (fingerprint + KIND_EXT.get(kind or "factory", ".txt"))
