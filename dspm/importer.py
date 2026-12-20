"""把本地蓝图文件夹批量导入平台（给 8.0（天）合集用）。

规则：
  * .txt 以 BLUEPRINT: 开头 → 工厂；以 DYBP: 开头 → 戴森球
  * .mecha 看文件头 → 机甲
  * 其余（说明、图片、工具箱、其它格式）不管
  * 和上传一样校验 + 指纹去重；已经有了的跳过
  * category = 所在的一级子文件夹名（比如 A-新手村 / 单层）；tags 带上级/次级目录
  * 作者/上传者记到指定的账号上（默认第一个管理员）
"""

from __future__ import annotations

from pathlib import Path

from .bpcheck import (
    BlueprintTextError,
    inspect_blueprint_text,
    inspect_dyson_text,
    inspect_mecha_bytes,
)
from .kinds import upload_path

TEXT_PREFIX_FACTORY = "BLUEPRINT:"
TEXT_PREFIX_DYSON = "DYBP:"


def detect_kind(path: Path) -> str | None:
    """看扩展名 + 文件头猜类型；不是蓝图返回 None。"""
    suffix = path.suffix.lower()
    if suffix == ".mecha":
        return "mecha"
    if suffix != ".txt":
        return None
    try:
        with path.open("rb") as f:
            head = f.read(16)
    except OSError:
        return None
    if head.startswith(TEXT_PREFIX_FACTORY.encode()):
        return "factory"
    if head.startswith(TEXT_PREFIX_DYSON.encode()):
        return "dyson_sphere"
    return None


def _folder_bits(kind: str, path: Path, root: Path) -> list[str]:
    """category / tags 用的子目录名（不含最上面那层 Blueprint / Dyson... / Customize）。"""
    try:
        rel = path.relative_to(root).parts
    except ValueError:
        return []
    dirs = list(rel[:-1])
    if not dirs:
        return []
    # rel[0] 是 Blueprint / Customize / Dyson Sphere Blueprint…，去掉它
    dirs = dirs[1:]
    if kind == "mecha" and dirs and dirs[0].lower() == "mecha":
        dirs = dirs[1:]
    return [d for d in dirs if d]


def import_directory(
    store,
    upload_dir: str | Path,
    root: str | Path,
    *,
    author_id: int | None = None,
    author_name: str | None = None,
    progress=None,
) -> dict:
    """扫描 root 下所有蓝图并入库。返回统计。

    store: dspm.store.Store；upload_dir: data/uploads。
    """
    root = Path(root)
    upload_dir = Path(upload_dir)
    if not root.is_dir():
        raise FileNotFoundError(str(root))

    with store.conn() as c:
        existing = {row["fingerprint"] for row in c.execute("SELECT fingerprint FROM blueprints")}

    report = {
        "root": str(root),
        "scanned": 0,
        "candidates": 0,
        "imported": 0,
        "skipped_existing": 0,
        "invalid": 0,
        "ignored": 0,
        "by_kind": {"factory": 0, "dyson_sphere": 0, "mecha": 0},
        "errors": [],
    }
    all_files = sorted(p for p in root.rglob("*") if p.is_file())
    for idx, p in enumerate(all_files, 1):
        report["scanned"] = idx
        if progress and (idx % 300 == 0):
            progress(idx, len(all_files), report["imported"])
        kind = detect_kind(p)
        if kind is None:
            report["ignored"] += 1
            continue
        report["candidates"] += 1

        try:
            if kind == "mecha":
                payload = p.read_bytes()
                meta = inspect_mecha_bytes(payload, p.name)
                default_title = p.stem
            else:
                text = p.read_text(encoding="utf-8-sig")
                if kind == "dyson_sphere":
                    meta = inspect_dyson_text(text)
                else:
                    meta = inspect_blueprint_text(text)
                payload = meta["text"].encode("utf-8")
                default_title = meta["short_desc"] or p.stem
        except (BlueprintTextError, UnicodeDecodeError, OSError) as exc:
            report["invalid"] += 1
            if len(report["errors"]) < 40:
                report["errors"].append({"file": str(p.relative_to(root)),
                                         "error": str(exc)[:200]})
            continue

        fp = meta["fingerprint"]
        if fp in existing:
            report["skipped_existing"] += 1
            continue

        dirs = _folder_bits(kind, p, root)
        category = dirs[0] if dirs else ("机甲" if kind == "mecha" else "未分类")
        category_path = "/".join(dirs) if dirs else category
        tags = ",".join(dict.fromkeys(dirs[:3]))[:200]

        title = str(default_title or "未命名蓝图").strip()[:100] or "未命名蓝图"
        data = {
            "fingerprint": fp,
            "title": title,
            "author_name": author_name or "佚名",
            "author_id": author_id,
            "uploader_id": author_id,
            "description": (meta.get("long_desc") or "").strip()[:4000],
            "category": category[:20] or "未分类",
            "category_path": category_path[:200],
            "tags": tags,
            "file_name": p.name[:200],
            "game_version": meta.get("game_version") or "",
            "data_version": int(meta.get("data_version") or 0),
            "header_version": meta.get("header_version") or "",
            "buildings": int(meta.get("buildings") or 0),
            "bounds": meta.get("bounds") or "",
            "size_bytes": len(payload),
            "original_author": meta.get("declared_author") or "",
            "kind": kind,
            "status": "published",
        }
        target = upload_path(upload_dir, fp, kind)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(payload)
        tmp.replace(target)
        try:
            store.insert_blueprint(data)
        except Exception as exc:  # noqa: BLE001 —— 并发撞车等
            if store.find_by_fingerprint(fp):
                report["skipped_existing"] += 1
                continue
            report["invalid"] += 1
            if len(report["errors"]) < 40:
                report["errors"].append({"file": str(p.relative_to(root)), "error": str(exc)[:200]})
            continue
        existing.add(fp)
        report["imported"] += 1
        report["by_kind"][kind] = report["by_kind"].get(kind, 0) + 1

    return report


def backfill_category_paths(store, root: str | Path) -> dict:
    """按源目录的完整相对路径，回填老导入记录的 category_path（不新建蓝图）。

    同一个指纹出现在多个目录时，跟导入时一样以排序后的第一个为准（seen 去重）。
    指纹直接取文本尾巴 / 文件 sha，不用解析整张蓝图，快很多。
    """
    root = Path(root)
    updated = 0
    seen: set[str] = set()
    missing = 0
    with store.conn() as c:
        known = {r["fingerprint"] for r in c.execute("SELECT fingerprint FROM blueprints")}
        for i, p in enumerate(sorted(x for x in root.rglob("*") if x.is_file()), 1):
            kind = detect_kind(p)
            if kind is None:
                continue
            try:
                if kind == "mecha":
                    import hashlib
                    fp = hashlib.sha256(p.read_bytes()).hexdigest().upper()
                else:
                    fp = p.read_text(encoding="utf-8-sig").strip()[-32:].upper()
            except OSError:
                continue
            if fp not in known or fp in seen:
                continue
            seen.add(fp)
            dirs = _folder_bits(kind, p, root)
            category = dirs[0] if dirs else ("机甲" if kind == "mecha" else "未分类")
            cp = "/".join(dirs) if dirs else category
            c.execute("UPDATE blueprints SET category=?, category_path=?, tags=? WHERE fingerprint=?",
                      (category[:20], cp[:200], ",".join(dict.fromkeys(dirs[:3]))[:200], fp))
            updated += 1
        missing = c.execute(
            "SELECT COUNT(*) n FROM blueprints WHERE category_path=''").fetchone()["n"]
    return {"updated": updated, "still_empty": missing}
