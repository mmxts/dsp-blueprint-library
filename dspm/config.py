"""运行时目录与本地设置（data_dir/local.json）。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_PORT = 8765


def _default_data_dir() -> Path:
    """源码运行：项目下 data；打包成 exe：exe 旁边的 data（绿色便携）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "data"
    return DEFAULT_DATA_DIR


def get_data_dir(explicit: str | os.PathLike | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("DSPM_DATA")
    if env:
        return Path(env).expanduser().resolve()
    return _default_data_dir()


def load_local_config(data_dir: str | os.PathLike) -> dict:
    p = Path(data_dir) / "local.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_local_config(data_dir: str | os.PathLike, cfg: dict) -> None:
    p = Path(data_dir) / "local.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
