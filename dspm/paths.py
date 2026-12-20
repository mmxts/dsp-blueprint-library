"""游戏目录、Configs\\path.txt 与生效蓝图目录的查找。

游戏的数据根目录默认在 ``文档\\Dyson Sphere Program``；如果
``<游戏目录>\\Configs\\path.txt`` 里写了别的目录（比如 ``H:\\DSP BP``），
游戏会把整个数据根目录换成 ``<那个目录>\\Dyson Sphere Program``。
蓝图就在数据根目录下面的 ``Blueprint`` 里。

所以这个模块只认识 path.txt 和默认文档目录，不写死任何人的盘符。
"""

from __future__ import annotations

import json
import os
import re
import sys
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path


GAME_DIR_NAME = "Dyson Sphere Program"
GAME_EXE = "DSPGAME.exe"
STEAM_APPID = "1366540"


# --------------------------------------------------------------------------- #
# 文档目录（Windows 可能被 OneDrive 重定向，先从系统接口拿）
# --------------------------------------------------------------------------- #

def _windows_documents_dir() -> Path | None:
    """问 Windows 的“文档”到底在哪。拿不到返回 None。"""
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_id = GUID(
            0xF1B32785, 0x6FBA, 0x4FCF,
            (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91),
        )
        out = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(out))
        if hr == 0 and out.value:
            value = Path(out.value)
            try:
                ctypes.windll.ole32.CoTaskMemFree(out)
            except Exception:
                pass
            return value
    except Exception:
        pass

    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "Personal")
            return Path(os.path.expandvars(str(value)))
    except Exception:
        pass
    return None


def documents_dir() -> Path:
    """当前用户的“文档”目录。"""
    if sys.platform == "win32":
        found = _windows_documents_dir()
        if found is not None:
            return found
    return Path.home() / "Documents"


# --------------------------------------------------------------------------- #
# path.txt
# --------------------------------------------------------------------------- #

def _read_text(path: Path) -> str | None:
    """先 UTF-8（带 BOM 也行），不行再 GBK。"""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    for encoding in ("utf-8-sig", "utf-16", "gbk"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_path_txt(game_dir: str | os.PathLike) -> str | None:
    """读 Configs\\path.txt 的覆盖目录。没文件或空内容返回 None。"""
    path = Path(game_dir) / "Configs" / "path.txt"
    text = _read_text(path)
    if text is None:
        return None
    text = text.strip().strip("\ufeff").strip()
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        text = text[1:-1].strip()
    return text or None


def path_txt_path(game_dir: str | os.PathLike) -> Path:
    return Path(game_dir) / "Configs" / "path.txt"


# --------------------------------------------------------------------------- #
# 蓝图目录解析
# --------------------------------------------------------------------------- #

@dataclass
class BlueprintLocation:
    """一次解析的结果。所有路径都是绝对路径（尽量）。"""

    game_dir: str
    path_file: str
    docs_root: str          # 装 “Dyson Sphere Program” 的那层：H:\DSP BP
    data_root: str          # …\Dyson Sphere Program
    blueprint_dir: str      # …\Blueprint
    source: str             # path.txt | default | manual
    override_raw: str = ""  # path.txt 里原样写了什么
    exists: bool = False
    data_root_exists: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def resolve_blueprint_dir(
    game_dir: str | os.PathLike | None,
    *,
    documents_root: str | os.PathLike | None = None,
    manual_blueprint_dir: str | os.PathLike | None = None,
) -> BlueprintLocation:
    """按游戏自己的规则算出生效的蓝图目录。

    manual_blueprint_dir 是用户在软件里手动指定的（优先级最高）。
    """
    game = str(Path(game_dir)) if game_dir else ""
    if manual_blueprint_dir:
        bp = Path(manual_blueprint_dir)
        data_root = bp.parent
        docs_root = data_root.parent
        return BlueprintLocation(
            game_dir=game,
            path_file=str(path_txt_path(game)) if game else "",
            docs_root=str(docs_root),
            data_root=str(data_root),
            blueprint_dir=str(bp),
            source="manual",
            exists=bp.is_dir(),
            data_root_exists=data_root.is_dir(),
        )

    override = read_path_txt(game) if game else None
    if override:
        docs_root = Path(override)
        data_root = docs_root / GAME_DIR_NAME
        source = "path.txt"
        # 少数迁移工具会把 path.txt 直接写成数据目录本身（…\Dyson Sphere Program）
        if (not data_root.exists() and docs_root.name.lower() == GAME_DIR_NAME.lower()
                and (docs_root / "Blueprint").exists()):
            data_root = docs_root
            docs_root = data_root.parent
    else:
        docs = Path(documents_root) if documents_root else documents_dir()
        data_root = docs / GAME_DIR_NAME
        docs_root = docs
        source = "default"

    bp = data_root / "Blueprint"
    return BlueprintLocation(
        game_dir=game,
        path_file=str(path_txt_path(game)) if game else "",
        docs_root=str(docs_root),
        data_root=str(data_root),
        blueprint_dir=str(bp),
        source=source,
        override_raw=override or "",
        exists=bp.is_dir(),
        data_root_exists=data_root.is_dir(),
    )


def backup_and_write_path_txt(game_dir: str | os.PathLike, value: str | None) -> str | None:
    """备份旧 path.txt，然后写新值；value=None 表示清空（回到默认路径）。

    返回备份文件路径（没有旧文件时返回 None）。
    """
    p = path_txt_path(game_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    backup: str | None = None
    if p.exists():
        stamp = __import__("time").strftime("%Y%m%d-%H%M%S")
        b = p.with_name(f"{p.name}.bak-{stamp}")
        n = 1
        while b.exists():
            b = p.with_name(f"{p.name}.bak-{stamp}-{n}")
            n += 1
        b.write_bytes(p.read_bytes())
        backup = str(b)
    p.write_text("" if not value else str(value), encoding="utf-8")
    return backup


# --------------------------------------------------------------------------- #
# 找游戏目录（注册表 / 蓝图管理工具的配置 / Steam 库）
# --------------------------------------------------------------------------- #

def _candidate_game_dirs() -> list[Path]:
    out: list[Path] = []

    env_dir = os.environ.get("DSP_GAME_DIR")
    if env_dir:
        out.append(Path(env_dir))

    # 之前用过的蓝图目录管理工具（BluePrintManageConfig.json）记下的 GamePath
    for docs in (documents_dir(),):
        cfg = docs / GAME_DIR_NAME / "BluePrintManageConfig.json"
        try:
            data = json.loads(cfg.read_text(encoding="utf-8-sig"))
            gp = data.get("GamePath")
            if gp:
                out.append(Path(str(gp)))
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winreg

            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(
                        root,
                        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App {STEAM_APPID}",
                    ) as key:
                        loc, _ = winreg.QueryValueEx(key, "InstallLocation")
                        if loc:
                            out.append(Path(loc))
                except OSError:
                    pass

            steam = None
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    steam, _ = winreg.QueryValueEx(key, "SteamPath")
            except OSError:
                pass
            steam_roots = []
            if steam:
                steam_roots.append(Path(steam))
            for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                         os.environ.get("ProgramFiles", r"C:\Program Files")):
                steam_roots.append(Path(base) / "Steam")

            for sr in steam_roots:
                vdf = sr / "steamapps" / "libraryfolders.vdf"
                try:
                    text = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', text):
                        out.append(Path(m.group(1).replace("\\\\", "\\")) / "steamapps" / "common" / GAME_DIR_NAME)
                except OSError:
                    pass
                out.append(sr / "steamapps" / "common" / GAME_DIR_NAME)
        except Exception:
            pass

    # 常见盘符上的 SteamLibrary（只 stat，不递归）
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        out.append(Path(f"{letter}:\\SteamLibrary\\steamapps\\common\\{GAME_DIR_NAME}"))
        out.append(Path(f"{letter}:\\Steam\\steamapps\\common\\{GAME_DIR_NAME}"))

    # 去重、保序
    seen: set[str] = set()
    uniq: list[Path] = []
    for p in out:
        k = str(p).rstrip("\\/").lower()
        if k and k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def find_game_dir() -> Path | None:
    """找到戴森球计划的游戏目录。找不到返回 None。"""
    for p in _candidate_game_dirs():
        try:
            if (p / GAME_EXE).is_file() or (p / "DSPGAME_Data").is_dir():
                return p
        except OSError:
            continue
    return None


def is_game_running() -> bool:
    """游戏进程在不在。只在任务管理器里看进程名，不动游戏。"""
    if sys.platform != "win32":
        return False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH"],
            capture_output=True, text=True, errors="ignore", timeout=10,
            creationflags=flags,
        )
        return GAME_EXE.lower() in (out.stdout or "").lower()
    except Exception:
        # 查不了就别瞎拦；让调用方自己决定
        return False
