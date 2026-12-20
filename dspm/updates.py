"""版本公告 / 更新检查（桌面端用）。

更新源是一个普通 JSON 地址（可放在以后的公网服务端 /update.json）：
  {"version": "0.9.1", "download_url": "https://...", "notes": ["...", "..."]}
URL 存在 settings 的 update_feed_url，或用环境变量 DSPM_UPDATE_URL。
没配置 URL 时不会偷偷联网。
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from . import __version__

CHANGELOG: dict[str, list[str]] = {
    "0.15.0-beta.1": [
        "投稿表单加输入 / 产出行后不再挤扁，窗口放不下时会滚动。",
        "工厂蓝图可以填多个产出物品，每个都有自己的产出速度；保存、编辑、详情、筛选都支持多产物。",
        "非制造型蓝图取消勾选会自动去掉标签；点标签也会联动这个勾选项。",
        "工厂蓝图默认示意图换成新的星环图。",
    ],
}


def notes_for(version: str) -> list[str]:
    return CHANGELOG.get(version, [])


def _vt(v: str) -> tuple:
    """粗糙的版本排序：0.9.0-beta.1 < 0.9.0 < 0.9.1。"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:-([A-Za-z]+)\.?(\d+)?)?", str(v or ""))
    if not m:
        return (0, 0, 0, 0, 0)
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4) or ""
    return (major, minor, patch, 1 if not pre else 0, int(m.group(5) or 0))


def check_for_update(store) -> dict:
    url = (store.get_setting("update_feed_url")
           or os.environ.get("DSPM_UPDATE_URL") or "").strip()
    if not url:
        return {"configured": False, "current": __version__,
                "update_available": False}
    req = urllib.request.Request(url, headers={"User-Agent": "DSPMDesktop/" + __version__})
    with urllib.request.urlopen(req, timeout=4) as r:
        data = json.loads(r.read().decode("utf-8-sig"))
    latest = str(data.get("version") or "")
    avail = bool(latest) and _vt(latest) > _vt(__version__)
    return {"configured": True, "current": __version__, "latest": latest,
            "update_available": avail,
            "download_url": str(data.get("download_url") or data.get("url") or ""),
            "notes": data.get("notes") or []}
