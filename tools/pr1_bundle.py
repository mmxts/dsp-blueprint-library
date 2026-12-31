"""为 #31 固定生成和核对 PR #1 的 Python 服务包。只操作本地 Git 对象，不部署。"""

from __future__ import annotations

import argparse
import hashlib
import io
from pathlib import Path
import re
import subprocess
import zipfile


REVISION = "01366ca2c1c9c58dbbe929cb6566e29f263022e5"
ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str, data=None) -> bytes:
    try:
        return subprocess.run(
            ["git", "--no-replace-objects", *args], input=data, stdout=subprocess.PIPE,
            cwd=ROOT, check=True, timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("请确认 Git 可用且检出包含 PR #1 的完整提交历史。") from exc


def sources() -> dict[str, bytes]:
    """从固定提交读取原始 blob，避免混入当前分支、本地换行转换或未跟踪文件。"""
    tree = _git("ls-tree", "-r", "-z", REVISION, "--", "dspm", "dspbp")
    blobs = {}
    for entry in tree.split(b"\0"):
        if not entry.endswith(b".py"):
            continue
        header, name = entry.split(b"\t", 1)
        mode, kind, oid = header.split()
        if (mode not in (b"100644", b"100755") or kind != b"blob"
                or not re.fullmatch(rb"(dspm|dspbp)(/[A-Za-z0-9_]+)+\.py", name)):
            raise ValueError("固定提交含有意外条目。")
        blobs[name.decode("ascii")] = oid
    if len(blobs) != 57 or "dspm/cli.py" not in blobs or "dspm/server.py" not in blobs:
        raise ValueError("PR #1 服务源码清单不完整。")
    raw = io.BytesIO(_git("cat-file", "--batch", data=b"".join(oid + b"\n" for oid in blobs.values())))
    files = {}
    for name, expected in blobs.items():
        oid, kind, size = raw.readline().split()
        content = raw.read(int(size))
        if oid != expected or kind != b"blob" or len(content) != int(size) or raw.read(1) != b"\n":
            raise ValueError("固定提交文件读取失败。")
        files[name] = content
    return files


def _bundle(files: dict[str, bytes]) -> bytes:
    # 固定时间、平台、顺序和存储方式。允许在另一台电脑用 Git 逐字节核对完整包。
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED) as package:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            package.writestr(info, content)
    return out.getvalue()


def build(path: Path) -> str:
    payload = _bundle(sources())
    with path.open("xb") as out:
        out.write(payload)
    return hashlib.sha256(payload).hexdigest()


def extract(path: Path, dest: Path) -> str:
    files = sources()
    payload = _bundle(files)
    with path.open("rb") as incoming:
        if incoming.read(len(payload) + 1) != payload:
            raise ValueError("服务包与指定提交不一致，请重新生成，不要继续部署。")
    # 只写入可信清单，不解析外来 ZIP 中的路径。失败时保留未完成目录供核查。
    dest.mkdir(mode=0o700)
    for name, data in files.items():
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(data)
    return hashlib.sha256(payload).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("build").add_argument("archive", type=Path)
    unpack = commands.add_parser("extract")
    unpack.add_argument("archive", type=Path)
    unpack.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        digest = (build(args.archive) if args.action == "build"
                  else extract(args.archive, args.destination))
    except (OSError, ValueError) as exc:
        parser.error(f"服务包操作失败。请使用全新目标，勿启用未完成的目录。{exc}")
    print(f"PR #1 {REVISION}\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
