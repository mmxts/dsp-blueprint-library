"""把戴森球计划的数据目录（含 Blueprint）搬到新位置，并改 path.txt。

为什么是整套目录：游戏的 Configs\\path.txt 换的是“文档根”，游戏会去
``<path.txt 的值>\\Dyson Sphere Program`` 下面找 Blueprint、Save、Customize
等所有数据。只搬 Blueprint 会让游戏以为存档没了。所以这里整套搬。

安全规则：
  1. 游戏开着就不动；
  2. 目标目录不能已有 ``Dyson Sphere Program``（避免覆盖）；
  3. 先复制，校验文件数和总字节；
  4. 备份 path.txt 再改，改完回读校验；
  5. 任何一步失败：把 path.txt 还原成原样，删掉这次自己复制的目标目录；
  6. 旧目录永远留着不删，让用户进游戏确认后再自己清理。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .paths import (
    GAME_DIR_NAME,
    BlueprintLocation,
    backup_and_write_path_txt,
    is_game_running,
    path_txt_path,
    read_path_txt,
    resolve_blueprint_dir,
)


class MigrationError(Exception):
    """迁移没做（或做失败）。消息是给用户看的大白话。"""


@dataclass
class MigrationReport:
    old_docs_root: str
    old_blueprint_dir: str
    new_docs_root: str
    new_blueprint_dir: str
    data_root_name: str
    files: int
    bytes: int
    path_file: str
    path_backup: str = ""
    old_kept: bool = True
    manual_blueprint_dir: str = ""


def _looks_empty(path: Path) -> bool:
    try:
        return next(path.iterdir(), None) is None
    except OSError:
        return False


def _stats(root: Path) -> tuple[int, int]:
    files = 0
    total = 0
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            try:
                total += os.path.getsize(os.path.join(dirpath, n))
                files += 1
            except OSError:
                pass
    return files, total


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def migrate_blueprint_dir(
    game_dir: str | os.PathLike,
    new_docs_root: str | os.PathLike,
    *,
    documents_root: str | os.PathLike | None = None,
    manual_blueprint_dir: str | os.PathLike | None = None,
    ignore_running_game: bool = False,
) -> MigrationReport:
    """把当前生效的数据目录复制到 new_docs_root 下并切换 path.txt。

    new_docs_root 就是以后写进 path.txt 的那个目录；真正的数据目录是
    ``<new_docs_root>\\Dyson Sphere Program``。
    """
    game = Path(game_dir)
    new_docs = Path(new_docs_root).expanduser().absolute()
    if not game.is_dir():
        raise MigrationError(f"游戏目录不存在：{game}")

    if not ignore_running_game and is_game_running():
        raise MigrationError("游戏正在运行，先把游戏关了再迁移（不然游戏可能把文件写回去）。")

    loc: BlueprintLocation = resolve_blueprint_dir(
        game, documents_root=documents_root, manual_blueprint_dir=manual_blueprint_dir)
    old_data = Path(loc.data_root)
    old_docs = Path(loc.docs_root)
    if not old_data.is_dir():
        raise MigrationError(f"当前的数据目录不存在：{old_data}")

    new_data = new_docs / GAME_DIR_NAME
    if new_data.exists():
        try:
            same = new_data.resolve() == old_data.resolve()
        except OSError:
            same = False
        if same:
            raise MigrationError("新位置和现在的位置一样，不用搬。")
        if not _looks_empty(new_data):
            raise MigrationError(f"目标目录里已经有内容了：{new_data}\n换个空目录，或者先把旧的清掉。")

    try:
        same2 = new_data.resolve() == old_data.resolve()
    except OSError:
        same2 = False
    if same2:
        raise MigrationError("新位置和现在的位置一样，不用搬。")
    if _is_within(new_data, old_data) or _is_within(old_data, new_data):
        raise MigrationError("目标目录和当前数据目录互相套着，会搬出套娃。换一个不嵌套的位置。")

    # 盘存得下吗（留一点余量）
    files, total = _stats(old_data)
    try:
        new_docs.mkdir(parents=True, exist_ok=True)
        probe = new_docs / f".dspm-write-test-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        free = shutil.disk_usage(new_docs).free
        needed = total + 16 * 1024 * 1024
        if free < needed:
            raise MigrationError(
                f"目标盘空间不够：要 {total / 1024 ** 3:.2f} GB，还剩 {free / 1024 ** 3:.2f} GB。")
    except OSError as exc:
        raise MigrationError(f"目标目录写不了：{new_docs}（{exc}）") from exc

    old_path_text = read_path_txt(game) or ""
    backup = ""
    copied = False
    old_path_file_bytes: bytes | None = None
    pf = path_txt_path(game)
    if pf.exists():
        old_path_file_bytes = pf.read_bytes()

    try:
        shutil.copytree(old_data, new_data, symlinks=False, copy_function=shutil.copy2,
                        dirs_exist_ok=True)
        copied = True
        new_files, new_total = _stats(new_data)
        if (new_files, new_total) != (files, total):
            raise MigrationError(
                f"复制后对不上：原本 {files} 个文件 {total} 字节，复制后 {new_files} 个文件 {new_total} 字节。")

        backup = backup_and_write_path_txt(game, str(new_docs)) or ""
        loc2 = resolve_blueprint_dir(game, documents_root=documents_root)
        if Path(loc2.blueprint_dir).resolve() != (new_data / "Blueprint").resolve():
            raise MigrationError("path.txt 写完以后回读，生效目录不是新位置。")
    except Exception as exc:
        # 回滚 path.txt
        try:
            if old_path_file_bytes is None:
                if pf.exists():
                    pf.unlink()
            else:
                pf.write_bytes(old_path_file_bytes)
        except OSError:
            pass
        if copied:
            try:
                shutil.rmtree(new_data)
            except OSError:
                pass
        if isinstance(exc, MigrationError):
            raise
        raise MigrationError(f"迁移失败：{exc}") from exc

    return MigrationReport(
        old_docs_root=str(old_docs),
        old_blueprint_dir=loc.blueprint_dir,
        new_docs_root=str(new_docs),
        new_blueprint_dir=str(new_data / "Blueprint"),
        data_root_name=GAME_DIR_NAME,
        files=files,
        bytes=total,
        path_file=str(pf),
        path_backup=backup,
        old_kept=True,
        manual_blueprint_dir=str(manual_blueprint_dir or ""),
    )


def report_to_dict(report: MigrationReport) -> dict:
    return asdict(report)


UNDO_FILENAME = "last_migration_undo.json"


def load_undo_record(data_dir) -> dict | None:
    p = Path(data_dir) / UNDO_FILENAME
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    return rec if isinstance(rec, dict) else None


def save_undo_record(data_dir, report: MigrationReport, *,
                     old_path_text: str | None = None,
                     old_manual_blueprint_dir: str = "") -> None:
    """迁移成功后留一条“怎么撤回”的记录。只保留最近一次。"""
    data = asdict(report)
    data.update({
        "old_path_text": old_path_text,
        "old_manual_blueprint_dir": old_manual_blueprint_dir or "",
        "recorded_at": int(time.time()),
    })
    p = Path(data_dir) / UNDO_FILENAME
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def undo_last_migration(game_dir, data_dir, *, ignore_running_game: bool = False) -> dict:
    """把 path.txt 改回上一次迁移之前的位置。

    不搬文件、不删新位置的数据：新位置留在那儿，只是游戏不再用它。
    """
    rec = load_undo_record(data_dir)
    if not rec:
        raise MigrationError("没有可以撤销的迁移记录。")
    if not ignore_running_game and is_game_running():
        raise MigrationError("游戏正在运行，先把游戏关了再撤销（不然游戏可能又把 path.txt 写回去）。")
    cur_raw = read_path_txt(game_dir) or ""
    try:
        cur = Path(cur_raw.strip())
        new_root = Path(rec.get("new_docs_root") or "")
        same = cur.resolve() == new_root.resolve()
    except OSError:
        same = False
    if not same:
        raise MigrationError("path.txt 现在指的不是上次迁移的新位置，没法自动撤销。")
    old_root = Path(rec.get("old_docs_root") or "")
    if not old_root.is_dir():
        raise MigrationError(f"上次迁移前的数据目录不在了：{old_root}\n不能把 path.txt 指回去。")
    try:
        backup = backup_and_write_path_txt(game_dir, str(old_root)) or ""
        back = (read_path_txt(game_dir) or "").strip()
        if Path(back).resolve() != old_root.resolve():
            raise MigrationError("path.txt 改回去以后回读不对，撤销失败了。")
    except OSError as exc:
        raise MigrationError(f"撤销时写 path.txt 失败：{exc}") from exc
    try:
        (Path(data_dir) / UNDO_FILENAME).unlink()
    except OSError:
        pass
    return {
        "from_docs_root": str(new_root),
        "restored_docs_root": str(old_root),
        "restored_blueprint_dir": rec.get("old_blueprint_dir") or "",
        "path_backup": backup,
        "record": rec,
    }


def reset_to_default_directory(
    game_dir: str | os.PathLike,
    *,
    documents_root: str | os.PathLike | None = None,
) -> dict:
    """把 path.txt 清空，回到默认的“文档”目录（不搬任何文件）。

    默认目录里如果没有 Save/Blueprint，游戏会当作全新环境，别乱用。
    返回清空前 path.txt 的旧内容。
    """
    old = read_path_txt(game_dir) or ""
    backup = backup_and_write_path_txt(game_dir, None)
    return {"old": old, "backup": backup or ""}
