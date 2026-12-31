"""本机投稿草稿。不保存文件路径或登录信息，恢复时不访问用户原文件。"""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

from PySide6.QtCore import QTimer

from ..bpcheck import MAX_TEXT_BYTES
from ..kinds import KINDS
from ..paths import replace_file
from .widgets import lbl


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_file(path, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def retry_pending(pending: dict[Path, dict], current: Path | None) -> bool:
    """关窗或退出账号时，按各自原路径重试已离开的表单。"""
    for path in list(pending):
        if path == current:  # 当前表单刚由 flush_draft 尝试过。
            continue
        try:
            _write(path, pending[path])
        except (OSError, ValueError):
            continue
        del pending[path]
    return not pending


def version_receipt(bp: dict, user_id: int, target: str, kind: str) -> dict:
    """记录成功上传的版本。重试时用服务端最新详情重新构造并核对。"""
    if (not user_id or bp.get("uploader_id") != user_id or bp.get("kind") != kind
            or not bp.get("fingerprint") or not bp.get("id") or bp.get("status") == "hidden"):
        raise ValueError("无法核实新版的上传账号、类型或文件指纹，请检查该蓝图。")
    return {"id": bp["id"], "uploader_id": user_id, "target": target,
            "kind": kind, "fingerprint": bp["fingerprint"]}


def _read(path: Path, expected_kind: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        raise ValueError("草稿格式错误")
    if expected_kind and data["kind"] != expected_kind:
        raise ValueError("原蓝图类型已变更")
    link = data.get("pending_link")
    if link is not None and (not expected_kind or not isinstance(link, dict)
                             or type(link.get("id")) is not int or link["id"] <= 0):
        raise ValueError("待关联的新版本记录错误")
    prior = data.get("expected_new_blueprint_id")
    if prior is not None and (type(prior) is not int or prior <= 0):
        raise ValueError("反馈原有的版本记录错误")
    if not all(isinstance(data.get(k), str) for k in
               ("title", "description", "text", "file_name", "content_base64")):
        raise ValueError("草稿缺少文本字段")
    if not isinstance(data.get("dyson_equivalent_input", ""), str):
        raise ValueError("草稿当量输入格式错误")
    if not isinstance(data.get("category_path", ""), str):
        raise ValueError("草稿分类格式错误")
    if not isinstance(data.get("price"), int) or not 0 <= data["price"] <= 2**31 - 1:
        raise ValueError("积分格式错误")
    if data.get("draft_unit") not in ("min", "sec"):
        raise ValueError("生产单位错误")
    tags = data.get("tags_list")
    if not isinstance(tags, list) or not all(isinstance(name, str) for name in tags):
        raise ValueError("标签格式错误")
    for key in ("inputs", "outputs"):
        items = data.get(key)
        # 旧图可能超过发布上限。允许完整恢复，交给配方编辑器在提交时校验。
        if not isinstance(items, list):
            raise ValueError("配方格式错误")
        for item in items:
            if (not isinstance(item, dict) or not isinstance(item.get("product"), str)
                    or not math.isfinite(float(item["per_minute"]))):
                raise ValueError("配方格式错误")
    if not isinstance(data.get("file_size"), int) or not 0 <= data["file_size"] <= MAX_TEXT_BYTES:
        raise ValueError("文件大小错误")
    if data["content_base64"]:
        raw = base64.b64decode(data["content_base64"], validate=True)
        if data["kind"] != "mecha" or len(raw) != data["file_size"]:
            raise ValueError("机甲文件格式错误")
    return data


class SubmissionDraft:
    """用进入表单时的账号和来源确定文件，避免登出或切换账号后写错草稿。"""

    def __init__(self, window, source, report, pending):
        directory = getattr(window, "data_dir", None)
        uid = window.user.get("id")
        name = "new"
        if report:
            name = f"report-{int(report['id'])}"
        elif source:
            name = f"blueprint-{int(source['id'])}"
        self.path = Path(directory) / "drafts" / str(int(uid)) / f"{name}.json" if directory and uid else None
        self.pending = pending
        self.read_error = ""
        self.status = lbl("草稿自动保存在本机", "muted")
        if not self.path:
            self.status.hide()
        self.timer = QTimer(self.status)
        self.timer.setSingleShot(True)
        self.timer.setInterval(800)
        self.timer.timeout.connect(self.flush)
        self.capture = None

    def load(self, expected_kind: str = "") -> dict:
        if not self.path:
            return {}
        if self.path in self.pending:
            self.status.setText("草稿暂存于内存，尚未写入本机")
            return self.pending[self.path]
        try:
            data = _read(self.path, expected_kind)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
            self.read_error = str(exc) or "无法读取文件"
            self.status.setText("草稿读取失败")
            self.status.setToolTip(self.read_error)
            return {}
        self.status.setText("已恢复本机草稿")
        return data

    def watch(self, capture) -> None:
        self.capture = capture
        self.saved = capture()
        self.saved_status = self.status.text()

    def changed(self) -> None:
        if self.path and self.capture:
            self.status.setText("有未保存的更改")
            self.timer.start()

    def flush(self) -> bool:
        self.timer.stop()
        if not self.path or not self.capture:
            return True
        data = self.capture()
        if data == self.saved and self.path not in self.pending:
            self.status.setText(self.saved_status)
            return True
        try:
            _write(self.path, data)
        except (OSError, ValueError) as exc:
            self.pending[self.path] = data
            self.status.setText("保存失败，草稿仅在本次运行有效")
            self.status.setToolTip(str(exc))
            return False
        self.saved = data
        self.pending.pop(self.path, None)
        self.saved_status = "草稿已保存"
        self.status.setText(self.saved_status)
        self.status.setToolTip("")
        return True

    def discard(self) -> None:
        self.timer.stop()
        if self.path:
            self.path.unlink(missing_ok=True)
            self.pending.pop(self.path, None)
        self.capture = None
