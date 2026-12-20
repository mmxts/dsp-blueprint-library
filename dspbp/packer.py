"""把一批蓝图打包成可分发的蓝图库。

产物结构（发布用）：
    manifest.json
    blueprints/<指纹>.txt

manifest 里记录每张图的指纹、名称、作者、分类线索、大小，客户端据此索引。
蓝图正文按指纹命名，避免同名覆盖，也方便客户端按指纹去重和校验。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dspbp.scanner import scan  # noqa: E402

SCHEMA = 1


def build_manifest(entries, library_version: int, author_map: dict[str, str] | None = None) -> dict:
    author_map = author_map or {}
    items = []
    for e in entries:
        if not e.fingerprint:
            continue
        items.append({
            "id": e.fingerprint,
            "name": e.name or os.path.splitext(e.file_name)[0],
            "file_name": e.file_name,
            "author": e.author or author_map.get(e.fingerprint, "佚名"),
            "folder": e.folder,
            "game_version": e.game_version,
            "header_version": e.header_version,
            "size": e.size,
            "path": f"blueprints/{e.fingerprint}.txt",
            "source_path": e.path,
        })
    return {
        "schema": SCHEMA,
        "library_version": library_version,
        "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(items),
        "items": items,
    }


def pack(root: str, out_dir: str, library_version: int, author_map: dict[str, str] | None = None) -> dict:
    entries = [e for e in scan(root, need_hash=False) if e.fingerprint]
    manifest = build_manifest(entries, library_version, author_map)
    bp_dir = os.path.join(out_dir, "blueprints")
    os.makedirs(bp_dir, exist_ok=True)
    copied = 0
    for item in manifest["items"]:
        src = item["source_path"]
        dst = os.path.join(bp_dir, f"{item['id']}.txt")
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
            copied += 1
        item.pop("source_path", None)
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print(f"打包 {manifest['count']} 张，新拷贝 {copied} 个 -> {out_dir}")
    return manifest


def main(argv: list[str]) -> int:
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = argv[1] if len(argv) > 1 else r"H:\DSP BP\Dyson Sphere Program\Blueprint"
    out = argv[2] if len(argv) > 2 else os.path.join(base, "out", "library")
    ver = int(argv[3]) if len(argv) > 3 else 1
    pack(src, out, ver)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
