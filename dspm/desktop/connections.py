"""从我的主页直接打开关注或粉丝名单。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..permissions import level_of
from .navigation import restore_after_layout
from .tasks import LatestRequest
from .widgets import (ElidedLabel, button, lbl, link_button, make_avatar_pixmap, set_scroll_content,
                      sponsor_name_html)


class ConnectionsPage(QWidget):
    TITLES = {"following": "我的关注", "followers": "我的粉丝"}

    def __init__(self, window):
        super().__init__()
        self.w = window
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._failed)
        self.kind = ""
        self._origin = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 16, 28, 16)
        layout.setSpacing(12)
        self.back_button = link_button("← 返回我的主页", window.go_back)
        self.back_button.setToolTip("返回上一个页面（Alt+←）")
        layout.addWidget(self.back_button, 0, Qt.AlignLeft)
        heading = QHBoxLayout()
        self.title = lbl("", "h1")
        self.count = lbl("", "stat")
        heading.addWidget(self.title)
        heading.addWidget(self.count)
        heading.addStretch()
        self.visibility = button("", "ghost", self._toggle_visibility)
        self._hidden = False
        self.visibility.setObjectName("followingVisibility")
        self.visibility.hide()
        heading.addWidget(self.visibility)
        layout.addLayout(heading)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll, 1)

    def reset_account(self):
        self.request.invalidate()
        self.kind = ""
        self._origin = None
        self.back_button.setText("← 返回我的主页")
        self.title.clear()
        self.count.clear()
        self.visibility.hide()
        self._hidden = False
        set_scroll_content(self.scroll, QWidget())

    def load(self, kind: str, origin=None):
        self.kind = kind
        self._origin = origin
        self.refresh()

    def refresh(self):
        if not self.w.user or self.kind not in self.TITLES:
            self.reset_account()
            return
        self.title.setText(self.TITLES[self.kind])
        self.count.hide()
        self.visibility.hide()
        self._message("正在加载…")
        api = self.w.api
        path = f"/api/users/{self.w.user['id']}/{self.kind}"
        self.request.start(lambda: api.get(path))

    def _toggle_visibility(self):
        from .tasks import run_operation

        if self.kind != "following" or level_of(self.w.user) == 6 or not self.visibility.isVisible():
            return
        api = self.w.api
        uid = self.w.user["id"]
        body = {"expected_user_id": uid, "hidden": not self._hidden}
        self.visibility.hide()
        self.count.hide()
        # 写入可能已经成功但响应丢失。重新查询前不保留旧名单。
        self._message("请重新加载以确认关注列表的显示状态。", retry=True)
        run_operation(self.w, "关注列表", "正在保存显示设置…",
                      lambda _: api.post("/api/me/following-visibility", body),
                      lambda _: self.refresh())

    def _message(self, text, retry=False):
        host = QWidget()
        col = QVBoxLayout(host)
        col.addStretch()
        message = lbl(text, "muted", wrap=True)
        message.setAlignment(Qt.AlignCenter)
        col.addWidget(message)
        if retry:
            col.addWidget(button("重新加载", "ghost", self.refresh), 0, Qt.AlignCenter)
        col.addStretch()
        set_scroll_content(self.scroll, host)

    def _failed(self, message):
        self._message(message, retry=True)

    def _render(self, result):
        if self.kind == "following" and type(result.get("hidden")) is bool:
            self._hidden = result["hidden"]
            self.visibility.setText("显示关注列表" if self._hidden else "隐藏关注列表")
            self.visibility.setToolTip("显示后，关注列表和对应的粉丝记录将恢复公开。"
                                       if self._hidden else "同时隐藏你在对方粉丝列表中的记录，不会取消关注。")
            self.visibility.setVisible(level_of(self.w.user) != 6)
            if self._hidden:
                self._origin = None
                self._message("关注列表已隐藏，关注关系仍保留。显示后，关注列表和对应的粉丝记录将恢复公开。")
                return
        users = result.get("users") or []
        self.count.setText(f"{len(users)} 人")
        self.count.show()
        origin, self._origin = self._origin, None
        if not users:
            self._message("还没有关注任何人。去作者主页点「关注」，就能在这里看到对方。"
                          if self.kind == "following" else "还没有人关注你。")
            return
        host = QWidget()
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 0, 8, 8)
        col.setSpacing(8)
        for user in users:
            col.addWidget(self._card(user))
        col.addStretch()
        set_scroll_content(self.scroll, host)
        if origin:
            restore_after_layout(self, origin, host)

    def _card(self, user):
        card = QFrame()
        card.setProperty("card", True)
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(14)
        avatar = QLabel()
        avatar.setPixmap(make_avatar_pixmap(user, 52))
        avatar.setFixedSize(52, 52)
        row.addWidget(avatar)
        info = QVBoxLayout()
        info.setSpacing(4)
        name = user.get("display_name") or user.get("username") or ""
        info.addWidget(lbl(sponsor_name_html(name, user.get("sponsor_active")), "h3", rich=True))
        details = (f"@{user.get('username', '')}", self.w.level_name_of(user), user.get("author_level_name"))
        meta = ElidedLabel(" · ".join(part for part in details if part))
        meta.setProperty("role", "muted")
        info.addWidget(meta)
        if user.get("bio"):
            info.addWidget(ElidedLabel(user["bio"]))
        row.addLayout(info, 1)
        go = button("去主页 →", "ghost", lambda: self.w.open_profile(user["id"]))
        go.setAccessibleName(f"查看{name}的主页")
        row.addWidget(go)
        return card
