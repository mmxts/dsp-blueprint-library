"""命令行入口：python -m dspbp.cli <命令> ..."""

from __future__ import annotations

import argparse
import json
import sys

from .codec import Blueprint


def cmd_info(args: argparse.Namespace) -> int:
    bp = Blueprint.read_file(args.path, verify=not args.no_verify)
    info = bp.summary()
    info["校验"] = "通过" if not args.no_verify else "跳过"
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if args.list:
        for b in bp.buildings[: args.list]:
            print(f"  #{b.index:4d} item={b.item_id:5d} model={b.model_index:4d} "
                  f"({b.x:8.3f},{b.y:8.3f},{b.z:7.3f}) yaw={b.yaw:6.2f} "
                  f"out={b.output_object_index} in={b.input_object_index} "
                  f"recipe={b.recipe_id} filter={b.filter_id} params={b.parameters}")
    return 0


def cmd_roundtrip(args: argparse.Namespace) -> int:
    bp = Blueprint.read_file(args.path)
    again = Blueprint.parse(bp.serialize())
    same = again.build_data() == bp.build_data()
    print(f"建筑数 {len(bp.buildings)} | 数据体一致: {same}")
    return 0 if same else 1


def cmd_shift(args: argparse.Namespace) -> int:
    bp = Blueprint.read_file(args.path)
    for b in bp.buildings:
        b.shift(args.dx, args.dy, args.dz)
    out = args.out or args.path.replace(".txt", "_shifted.txt")
    bp.write_file(out)
    print(f"已平移 {len(bp.buildings)} 个建筑 -> {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dspbp", description="戴森球计划蓝图工具")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("info", help="打印蓝图结构摘要")
    a.add_argument("path")
    a.add_argument("--list", type=int, default=0, help="额外列出前 N 个建筑")
    a.add_argument("--no-verify", action="store_true")
    a.set_defaults(func=cmd_info)

    a = sub.add_parser("roundtrip", help="解析再序列化，检查是否逐字节一致")
    a.add_argument("path")
    a.set_defaults(func=cmd_roundtrip)

    a = sub.add_parser("shift", help="整体平移")
    a.add_argument("path")
    a.add_argument("--dx", type=float, default=0.0)
    a.add_argument("--dy", type=float, default=0.0)
    a.add_argument("--dz", type=float, default=0.0)
    a.add_argument("--out")
    a.set_defaults(func=cmd_shift)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
