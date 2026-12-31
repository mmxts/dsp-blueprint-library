"""讨论区共用的头像加载与个人黑名单。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from .api import ApiError
from .tasks import LatestRequest
from .widgets import ElidedLabel, button, lbl, literal_text, make_avatar_pixmap


class DiscussionAvatars(QObject):
    """每个案件面板独立加载，多个发言共用同一头像。失败时保留默认头像。"""

    def __init__(self, parent, api):
        super().__init__(parent)
        self.api = api
        self.default = QIcon(make_avatar_pixmap(None, 40))
        self.icons = {}
        self.pending = {}
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._loaded)
        self.request.failed.connect(self._failed)

    def attach(self, avatar, uid):
        avatar.setIcon(self.icons.get(uid, self.default))
        if uid and uid not in self.icons:
            self.pending.setdefault(uid, []).append(avatar)

    def fetch(self):
        if self.request.loading or not self.pending:
            return
        self.batch = list(self.pending)[:20]
        path = "/api/arbitration/avatars?users=" + ",".join(map(str, self.batch))
        api = self.api
        self.request.start(lambda: api.get(path).get("avatars", {}))

    def _failed(self, _message):
        self.pending.clear()

    def _loaded(self, avatars):
        if not isinstance(avatars, dict):
            self.pending.clear()
            return
        for uid in self.batch:
            value = avatars.get(str(uid))
            icon = QIcon(make_avatar_pixmap({"avatar": value}, 40)) if isinstance(value, str) else self.default
            self.icons[uid] = icon
            for avatar in self.pending.pop(uid):
                avatar.setIcon(icon)
        self.fetch()


BLOCKS = "/api/arbitration/blocks"


def set_block(api, uid, target_id, blocked):
    result = api.post(BLOCKS, {"expected_user_id": uid, "target_id": target_id, "blocked": blocked})
    if not isinstance(result, dict) or result.get("blocked") is not blocked:
        raise ApiError("未能确认黑名单状态，请刷新后再试。")


def manage_blocklist(window, changed):
    uid = (window.user or {}).get("id")
    if not uid:
        return
    try:
        result = window.api.get(BLOCKS)
        items = result.get("items") if isinstance(result, dict) else None
        if not isinstance(items, list) or any(not isinstance(item, dict) or not item.get("user_id")
                                             for item in items):
            raise ApiError("当前服务未返回有效的黑名单，请检查版本。")
    except ApiError as exc:
        QMessageBox.warning(window, "无法读取黑名单", literal_text(exc.message))
        return

    dialog = QDialog(window)
    dialog.setWindowTitle("我的黑名单")
    dialog.resize(460, 370)
    body = QVBoxLayout(dialog)
    body.setContentsMargins(20, 18, 20, 18)
    body.addWidget(lbl("裁决庭黑名单", "h2"))
    body.addWidget(lbl("只对你隐藏这些人的讨论和投票理由。移出后可重新查看，票数始终保留。", "muted", wrap=True))
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    host = QWidget()
    rows = QVBoxLayout(host)
    rows.setContentsMargins(0, 8, 8, 8)
    empty = lbl("黑名单为空。", "muted")
    empty.setAlignment(Qt.AlignCenter)
    empty.setVisible(not items)
    rows.addWidget(empty)
    remaining = len(items)

    def unblock(user_id, row):
        nonlocal remaining
        try:
            set_block(window.api, uid, user_id, False)
        except ApiError as exc:
            QMessageBox.warning(dialog, "未能移出黑名单", literal_text(exc.message))
            return
        row.hide()
        remaining -= 1
        empty.setVisible(remaining == 0)

    for item in items:
        target = item["user_id"]
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(ElidedLabel(f"{item.get('user_name') or '未命名用户'}  ·  #{target}"), 1)
        action = button("移出黑名单", "ghost", lambda t=target, r=row: unblock(t, r))
        action.setObjectName(f"discussionUnblock_{target}")
        line.addWidget(action)
        rows.addWidget(row)
    rows.addStretch()
    scroll.setWidget(host)
    body.addWidget(scroll, 1)
    body.addWidget(button("完成", "primary", dialog.accept), 0, Qt.AlignRight)
    dialog.exec()
    dialog.deleteLater()
    if remaining != len(items):
        changed()
