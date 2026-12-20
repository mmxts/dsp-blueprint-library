"""订阅 → 本机蓝图文件夹的同步。

规矩：
  - 工厂 → ``<Blueprint>\\订阅\\``；戴森球 → ``<DysonBluePrint>\\订阅\\``；
    机甲 → ``<Customize>\\Mecha\\``（文件名带 [订阅] 前缀）；
  - 文件名 ``作者 - 名称 [指纹前8位]`` + 各自扩展名；
  - 先写临时文件再 os.replace，不会留下半截文件；
  - 取消订阅会自动删掉本机对应的已同步文件（2026-12-19 改，慢哥定的）；
  - 同步成功（新装或已存在）就给 usage 记一笔；一人一图只算一次。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from . import paths
from .config import load_local_config
from .kinds import KIND_EXT

SYNC_DIR_NAME = "订阅"
STATE_FILE = "sync_state.json"
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def safe_file_name(name: str, max_len: int = 90) -> str:
    s = _BAD_CHARS.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    if not s:
        s = "未命名蓝图"
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s


def sync_filename(bp: dict) -> str:
    author = safe_file_name(bp.get("author_name") or "佚名", 30)
    title = safe_file_name(bp.get("title") or "未命名蓝图", 60)
    fp = (bp.get("fingerprint") or "")[:8].upper()
    kind = bp.get("kind") or "factory"
    ext = KIND_EXT.get(kind, ".txt")
    name = safe_file_name(f"{author} - {title} [{fp}]", 110) + ext
    if kind == "mecha":
        name = "[订阅] " + name
    return name


def target_path(bp: dict, blueprint_dir: str | os.PathLike) -> Path:
    """算这张图该落到本机哪里。

    工厂 → Blueprint\\订阅；戴森球 → DysonBluePrint\\订阅（辅助 MOD 会扫子目录，
    原版就复制蓝图码）；机甲 → Customize\\Mecha（原版就直接读这个目录）。
    """
    root = Path(blueprint_dir)
    kind = bp.get("kind") or "factory"
    if kind == "mecha":
        return root.parent / "Customize" / "Mecha" / sync_filename(bp)
    if kind == "dyson_sphere":
        return root.parent / "DysonBluePrint" / SYNC_DIR_NAME / sync_filename(bp)
    return root / SYNC_DIR_NAME / sync_filename(bp)

def _state_path(data_dir: Path) -> Path:
    return data_dir / STATE_FILE


def _load_states(data_dir: Path) -> dict:
    try:
        data = json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
        return data.get("states", {}) if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_states(data_dir: Path, states: dict) -> None:
    p = _state_path(data_dir)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"states": states}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _key(blueprint_dir: Path | str, user_id: int | None = None) -> str:
    """一个蓝图目录 + 一个用户一份状态。同机多账号别互相冲掉。"""
    k = str(blueprint_dir).lower()
    if user_id is not None:
        k += f"::u{user_id}"
    return k


def get_locations(data_dir: str | os.PathLike) -> dict:
    """当前本机设置下的游戏目录 + 生效蓝图目录。"""
    d = Path(data_dir)
    cfg = load_local_config(d)
    game = cfg.get("game_dir") or ""
    if game:
        found = Path(game)
    else:
        found = paths.find_game_dir()
    manual = cfg.get("manual_blueprint_dir") or None
    loc = paths.resolve_blueprint_dir(
        found if found else None, manual_blueprint_dir=manual)
    out = loc.to_dict()
    out["game_detected"] = str(found) if found else ""
    out["manual_blueprint_dir"] = manual or ""
    out["configured_game_dir"] = game
    return out


def sync_subscriptions(
    store,
    user_id: int,
    *,
    data_dir: str | os.PathLike,
    blueprint_dir: str | os.PathLike | None = None,
) -> dict:
    """把一个用户的订阅同步进本机蓝图目录。返回一份报告。"""
    d = Path(data_dir)
    uploads = d / "uploads"
    if blueprint_dir is None:
        loc = get_locations(d)
        blueprint_dir = loc["blueprint_dir"]
    bpdir = Path(blueprint_dir)
    subs = store.list_subscribed(user_id)

    states = _load_states(d)
    key = _key(bpdir, user_id)
    old_state = states.get(key) or {"items": {}}
    old_items: dict = old_state.get("items") or {}
    new_items: dict = {}
    report = {
        "blueprint_dir": str(bpdir),
        "total": len(subs),
        "installed": [],
        "unchanged": 0,
        "missing_source": [],
        "errors": [],
        "removed": [],
        "usage_recorded": 0,
        "at": int(time.time()),
    }
    subscribed_ids: list[int] = []

    if subs:
        bpdir.mkdir(parents=True, exist_ok=True)
        subdir = bpdir / SYNC_DIR_NAME
        subdir.mkdir(parents=True, exist_ok=True)

    for bp in subs:
        bpid = int(bp["id"])
        fp = bp.get("fingerprint") or ""
        kind = bp.get("kind") or "factory"
        src = uploads / (fp + KIND_EXT.get(kind, ".txt"))
        if not src.is_file():
            report["missing_source"].append({"id": bpid, "title": bp.get("title", "")})
            continue
        old = old_items.get(str(bpid)) or {}
        target = None
        if old.get("fingerprint") == fp:
            if old.get("target"):
                target = Path(old["target"])
            elif old.get("filename"):  # 旧版状态：相对 Blueprint 的路径
                target = bpdir / old["filename"]
        if target is None:
            target = target_path(bp, bpdir)
        try:
            src_bytes = src.read_bytes()
            same = target.is_file() and target.read_bytes() == src_bytes
            if same:
                report["unchanged"] += 1
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name(target.name + ".tmp")
                tmp.write_bytes(src_bytes)
                os.replace(tmp, target)
                report["installed"].append({"id": bpid, "title": bp.get("title", ""),
                                            "path": str(target)})
            new_items[str(bpid)] = {
                "target": str(target),
                "fingerprint": fp,
                "title": bp.get("title", ""),
                "kind": kind,
                "synced_at": int(time.time()),
            }
            subscribed_ids.append(bpid)
        except OSError as exc:
            report["errors"].append({"id": bpid, "error": str(exc)})

    # 取消订阅的：把上次同步到本机的文件删掉（只删 sync_state 里记着的、自己写的那一份）
    for bid_str, old in old_items.items():
        if bid_str in new_items:
            continue
        target = old.get("target")
        if not target:
            continue
        p = Path(target)
        try:
            if not p.is_file():
                continue
            # 拦一下：只删我们自己的“订阅”目录 / [订阅] 前缀文件
            ok = (p.name.startswith("[订阅] ") if old.get("kind") == "mecha"
                  else p.parent.name == SYNC_DIR_NAME)
            if not ok:
                continue
            p.unlink()
            report["removed"].append({"id": bid_str, "title": old.get("title", ""),
                                      "path": str(p)})
        except OSError as exc:
            report["errors"].append({"id": bid_str, "error": f"删除本地文件失败：{exc}"})

    if blueprint_dir is not None:
        states[key] = {"user_id": user_id, "items": new_items, "updated_at": int(time.time())}
        try:
            _save_states(d, states)
        except OSError as exc:
            report["errors"].append({"id": 0, "error": f"状态文件写不了：{exc}"})
    if subscribed_ids:
        report["usage_recorded"] = store.record_usage(user_id, subscribed_ids)
    return report


def sync_status(data_dir: str | os.PathLike, user_id: int | None = None) -> dict:
    """读 state：上次同步了什么、什么时候。"""
    d = Path(data_dir)
    states = _load_states(d)
    loc = get_locations(d)
    if user_id is None:
        return {"location": loc, "last_sync_at": None, "items": []}
    key = _key(Path(loc["blueprint_dir"]), user_id)
    st = states.get(key) or {}
    return {
        "location": loc,
        "last_sync_at": st.get("updated_at"),
        "items": list((st.get("items") or {}).values()),
    }
