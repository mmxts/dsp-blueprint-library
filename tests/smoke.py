"""冒烟测试：解析固定蓝图、校验哈希、往返一致。

用法：python -m tests.smoke
"""

from __future__ import annotations

import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dspbp.codec import Blueprint  # noqa: E402

ROOT = r"H:\DSP BP\Dyson Sphere Program\Blueprint"


def main() -> int:
    files = sorted(glob.glob(os.path.join(ROOT, "**", "*.txt"), recursive=True))
    def is_bp(path: str) -> bool:
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                return f.read(10).startswith("BLUEPRINT:")
        except OSError:
            return False

    files = [f for f in files if is_bp(f)]
    if not files:
        print(f"蓝图目录里没有可解析的蓝图：{ROOT}")
        return 2

    # 挑一个小的和一个大的
    small = min(files, key=os.path.getsize)
    big = max(files, key=os.path.getsize)
    failures = 0
    for path in (small, big):
        name = os.path.basename(path)
        try:
            bp = Blueprint.read_file(path)
            again = Blueprint.parse(bp.serialize())
            ok = again.build_data() == bp.build_data()
            print(f"[{'OK ' if ok else 'BAD'}] {name}  建筑 {len(bp.buildings)}  "
                  f"版本 {bp.game_version}  往返{'一致' if ok else '不一致'}")
            failures += 0 if ok else 1
        except Exception as exc:  # noqa: BLE001
            print(f"[ERR] {name}: {exc}")
            failures += 1
    print("通过" if failures == 0 else f"失败 {failures} 项")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
