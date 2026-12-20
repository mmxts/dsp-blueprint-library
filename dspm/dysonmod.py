"""戴森球一键应用：BepInEx 插件安装 + 请求/状态文件（跟 mod/DSPMDysonApply 配套）。

协议文件不放游戏数据目录了（那边可能写不进去，2026-12-18 实测 H:\\DSP BP 下报 Permission denied）：
  程序数据目录\\dyson_apply\\           例如 …\\dist\\DSP蓝图库\\data\\dyson_apply\\
      request.json                      app 写：{code, ts, name}
      status.json                       插件写：{ts, state, message, time}
  HKCU\\Software\\DSPM\\DysonApplyDir     app 写这个路径 → 插件每次去读（找不到就退回
                                          %LOCALAPPDATA%\\DSPM\\dyson-apply）
state: waiting / ok / error。ts 由 app 生成，用来对上是哪一次请求。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

PLUGIN_DIR_NAME = "DSPMDysonApply"
PLUGIN_DLL_NAME = "DSPMDysonApply.dll"
REQUEST_NAME = "request.json"
STATUS_NAME = "status.json"

_apply_dir: Path | None = None


def _resource_dll() -> Path | None:
    """插件 DLL 的来处：打包后 / 源码运行都能找到。"""
    cands: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "dspm" / "mod" / PLUGIN_DLL_NAME)
    here = Path(__file__).resolve().parent
    cands.append(here / "mod" / PLUGIN_DLL_NAME)
    cands.append(here.parent / "mod" / PLUGIN_DIR_NAME / PLUGIN_DLL_NAME)
    for c in cands:
        if c.is_file():
            return c
    return None


def plugin_file(game_dir: str | os.PathLike) -> Path:
    return Path(game_dir) / "BepInEx" / "plugins" / PLUGIN_DIR_NAME / PLUGIN_DLL_NAME


def _r2modman_plugin_dirs() -> list[Path]:
    """r2modman 的每个 profile 各有一套 BepInEx/plugins（游戏现在就是用这个起的）。"""
    appdata = os.environ.get("APPDATA") or ""
    if not appdata:
        return []
    out: list[Path] = []
    try:
        roots = [p for p in Path(appdata).iterdir()
                 if p.is_dir() and "r2modman" in p.name.lower()]
    except OSError:
        return []
    for root in roots:
        try:
            games = [p for p in root.iterdir() if p.is_dir() and "yson" in p.name]
        except OSError:
            continue
        for game in games:
            try:
                profiles = list((game / "profiles").iterdir())
            except OSError:
                continue
            for prof in profiles:
                d = prof / "BepInEx" / "plugins"
                if d.is_dir():
                    out.append(d)
    return out


def plugin_files(game_dir: str | os.PathLike | None) -> list[Path]:
    """所有可能被游戏加载的位置：游戏目录自己的 BepInEx + r2modman 各 profile。"""
    files: list[Path] = []
    if game_dir:
        files.append(plugin_file(game_dir))
    for plugins_dir in _r2modman_plugin_dirs():
        files.append(plugins_dir / PLUGIN_DIR_NAME / PLUGIN_DLL_NAME)
    # 去重、保序
    seen: set[str] = set()
    uniq: list[Path] = []
    for f in files:
        k = str(f).lower()
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


def is_plugin_installed(game_dir: str | os.PathLike | None) -> bool:
    if not game_dir:
        return False
    try:
        return any(f.is_file() for f in plugin_files(game_dir))
    except OSError:
        return False


def install_plugin(game_dir: str | os.PathLike) -> list[Path]:
    """把 DSPMDysonApply.dll 装进游戏目录的 BepInEx + r2modman 各 profile 的插件目录。"""
    src = _resource_dll()
    if src is None:
        raise FileNotFoundError("安装包里找不到 DSPMDysonApply.dll")
    data = src.read_bytes()
    targets: list[Path] = []
    for f in plugin_files(game_dir):
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, f)
        targets.append(f)
    return targets


# ------------------------------------------------------------------ 协议文件


def _default_apply_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "DSPM" / "dyson-apply"


def set_apply_dir(path: str | os.PathLike | None) -> None:
    """测试 / 自定义用；None 恢复默认。"""
    global _apply_dir
    _apply_dir = Path(path) if path else None


def apply_dir() -> Path:
    return _apply_dir or _default_apply_dir()


def init_protocol_dir(data_dir: str | os.PathLike) -> Path:
    """程序启动时调一次：把协议目录设到数据目录下，并通过注册表告诉游戏插件。"""
    d = Path(data_dir) / "dyson_apply"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    set_apply_dir(d)
    try:
        import winreg
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\DSPM")
        winreg.SetValueEx(k, "DysonApplyDir", 0, winreg.REG_SZ, str(d))
        winreg.CloseKey(k)
    except Exception:
        pass
    return d


def request_path() -> Path:
    return apply_dir() / REQUEST_NAME


def status_path() -> Path:
    return apply_dir() / STATUS_NAME


def write_apply_request(code: str, name: str = "") -> str:
    """把一条“请把这个蓝图应用到当前戴森球”的请求交给插件。返回本次 ts。"""
    d = apply_dir()
    d.mkdir(parents=True, exist_ok=True)
    ts = str(time.time_ns())
    p = d / REQUEST_NAME
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"code": code, "ts": ts, "name": name}, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, p)
    return ts


def read_apply_status() -> dict | None:
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except Exception:
        return None
