"""从真实蓝图代码生成俯视结构图（v0.10 试做）。

用法：python tools/structure_map_demo.py [--ids 135,629,1637,1369,478]
输出：docs/structure-map-samples/<id>-<title>.png
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dspbp  # noqa: E402
from dspm.kinds import upload_path  # noqa: E402
from dspm.store import Store  # noqa: E402
from dspm.structure_map import render_structure_map  # noqa: E402

DEFAULT_IDS = [135, 629, 1637, 1369, 478]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default=",".join(map(str, DEFAULT_IDS)))
    ap.add_argument("--data", default=str(ROOT / "dist" / "DSP蓝图库" / "data"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "structure-map-samples"))
    args = ap.parse_args()
    data = Path(args.data)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    st = Store(str(data / "dspm.db"))
    for raw in args.ids.split(","):
        bid = int(raw.strip())
        with st.conn() as c:
            row = dict(c.execute("SELECT * FROM blueprints WHERE id=?", (bid,)).fetchone())
        p = upload_path(data / "uploads", row["fingerprint"], row["kind"])
        bp = dspbp.Blueprint.parse(p.read_text(encoding="utf-8"), verify=False)
        safe = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in row["title"])[:40]
        dest = out / f"{bid}-{safe}.png"
        img = render_structure_map(bp, f"《{row['title']}》 · 俯视结构图")
        img.save(dest)
        print(f"{bid} {row['title']} -> {dest.name} ({img.width}x{img.height}, {len(bp.buildings)} buildings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
