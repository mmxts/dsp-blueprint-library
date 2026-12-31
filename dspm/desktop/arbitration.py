"""裁决庭单案视图。投票理由随个人选票更新，讨论按发言单独记录。"""

from __future__ import annotations

import secrets

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QInputDialog, QLayout, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QSizePolicy, QVBoxLayout, QWidget,
)

from .. import permissions
from .api import ApiError
from .discussion import DiscussionAvatars, set_block
from .widgets import ElidedLabel, button, fmt_time, hline, lbl, link_button, literal_text, login_label


def _card():
    card = QFrame()
    card.setProperty("card", True)
    body = QVBoxLayout(card)
    body.setContentsMargins(16, 12, 16, 12)
    body.setSpacing(8)
    return card, body


def _text(value):
    # 纯文本显示举报、申诉和讨论。长串蓝图码不能把对侧陈述挤出窗口。
    label = lbl(value, wrap=True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Ignored)
    label.setSizePolicy(policy)
    return label


def _entry_time(item):
    return item.get("updated_at") or item.get("created_at") or 0


class CasePanel(QWidget):
    def __init__(self, window, case, draft, download, changed):
        super().__init__()
        self.w = window
        self.case = case
        self.draft = draft
        self.changed = changed
        self.uid = (window.user or {}).get("id")
        self.member = permissions.level_of(window.user) != 6
        self.voting = case.get("status") == "voting"
        self.votes = case.get("votes") or []
        self.path = f"/api/arbitration/{case['id']}"
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 8, 8)
        column.setSpacing(10)
        column.setSizeConstraint(QLayout.SetMinimumSize)
        column.addWidget(self._summary(download))

        sides = QHBoxLayout()
        sides.setSpacing(10)
        reason = case.get("report_reason") or ""
        detail = case.get("report_detail") or ""
        statement = "\n".join(part for part in (reason, detail) if part) or case.get("description")
        sides.addWidget(self._statement("举报内容", case.get("reporter_name"), statement), 1)
        sides.addWidget(self._statement("作者申诉", case.get("blueprint_author"), case.get("appeal_text")), 1)
        column.addLayout(sides)
        if self.voting:
            column.addWidget(self._ballot())
        column.addWidget(self._discussion())
        if self.voting and permissions.is_admin(window.user):
            column.addWidget(button("管理员：立即按现有票数结案", "ghost", self._settle), 0, Qt.AlignRight)
        column.addStretch(1)

    def _summary(self, download):
        case = self.case
        card, body = _card()
        head = QHBoxLayout()
        name = ElidedLabel(case.get("blueprint_title") or case.get("title") or "未命名蓝图")
        name.setProperty("role", "h2")
        head.addWidget(name, 1)
        result = case.get("result")
        status = "评审中" if self.voting else {
            "problem": "举报成立", "ok": "举报不成立", "void": "流局",
        }.get(result, "已结案")
        tag = lbl(status, "stat")
        tag.setStyleSheet("color:#ffb6a4;" if result == "problem" else "color:#89ead6;")
        head.addWidget(tag)
        body.addLayout(head)
        count = case.get("juror_count", len(self.votes))
        problem, ok = case.get("problem_weight", 0), case.get("ok_weight", 0)
        stats = QHBoxLayout()
        stats.addWidget(lbl(f"参评 {count} 人", "h3"))
        if self.voting:
            bar = QProgressBar()
            bar.setRange(0, 11)
            bar.setValue(min(count, 11))
            bar.setTextVisible(False)
            bar.setStyleSheet("QProgressBar { min-height: 8px; max-height: 8px; border-radius: 4px; }"
                              "QProgressBar::chunk { border-radius: 4px; background: #63caba; }")
            bar.setMaximumWidth(140)
            bar.setAccessibleName("参评人数进度")
            stats.addWidget(bar, 1)
            stats.addWidget(lbl(f"还需 {11 - count} 人" if count < 11 else "已满 11 人", "muted"))
        stats.addStretch(1)
        stats.addWidget(lbl(f"加权票数    成立 {problem}    ·    不成立 {ok}", "h3"))
        body.addLayout(stats)
        if self.voting:
            timing = f"截止 {fmt_time(case.get('deadline_at'))}    ·    满 11 人后按加权票数结算，新版仅供对照"
        else:
            closed = case.get("closed_at") or case.get("result_at")
            early = closed and case.get("deadline_at") and closed < case["deadline_at"]
            timing = ("管理员提前结案" if early else "已结案") + "  " + fmt_time(closed)
            if result == "void":
                minimum = 1 if early else 11
                if count < minimum:
                    timing += "    ·    参评人数不足"
                elif problem == ok:
                    timing += "    ·    加权票数相同"
        body.addWidget(lbl(timing, "muted", wrap=True))

        links = QHBoxLayout()
        for key, title, save in (("blueprint_id", "查看被举报的蓝图", "下载被举报版本…"),
                                 ("new_blueprint_id", "查看作者的新版本", "下载新版本…")):
            bid = case.get(key)
            if not bid:
                continue
            links.addWidget(link_button(title, lambda i=int(bid): self.w.open_detail(i)))
            if self.member:
                links.addWidget(button(save, "ghost", lambda i=int(bid): download(i)))
            links.addSpacing(12)
        links.addStretch(1)
        body.addLayout(links)
        return card

    @staticmethod
    def _statement(title, person, text):
        card, body = _card()
        head = QHBoxLayout()
        head.addWidget(lbl(title, "h3"))
        name = ElidedLabel(person or "—")
        name.setProperty("role", "muted")
        head.addWidget(name, 1)
        body.addLayout(head)
        body.addWidget(_text(text or "未填写说明"))
        body.addStretch(1)
        return card

    def _ballot(self):
        card, body = _card()
        if not self.member:
            body.addWidget(lbl("游客可查阅案件。使用非游客账号登录后可参与评审和讨论。", "muted", wrap=True))
            if not self.w.user:
                body.addWidget(button(login_label(self.w), "ghost", self.w.open_login), 0, Qt.AlignLeft)
            return card
        if self.uid in (self.case.get("author_id"), self.case.get("reporter_id")):
            body.addWidget(lbl("你是本案当事人，可以在下方补充说明，不能投票。", "muted"))
            return card
        mine = next((v for v in self.votes if v.get("user_id") == self.uid), {})
        self.vote_revision = mine.get("revision") if mine else 0
        note = "每人一票，截止前可以改票。"
        if mine:
            note = "你已投「" + ("举报成立" if mine["vote"] > 0 else "举报不成立") + "」，截止前可以改票。"
        if permissions.level_of(self.w.user) == 3:
            note += "  你的票权重为 10。"
        body.addWidget(lbl(note, "muted", wrap=True))
        row = QHBoxLayout()
        self.reason = QLineEdit(self.draft.get("reason", mine.get("comment") or ""))
        self.reason.setAccessibleName("投票理由")
        self.reason.setPlaceholderText("投票理由（选填，公开显示，最多 500 字）")
        self.reason.textChanged.connect(lambda text: self.draft.update(reason=text))
        row.addWidget(self.reason, 1)
        row.addWidget(button("举报成立", "ghost", lambda: self._vote(1)))
        row.addWidget(button("举报不成立", "ghost", lambda: self._vote(-1)))
        body.addLayout(row)
        return card

    def _vote(self, vote):
        reason = self.reason.text().strip()
        if len(reason) > 500:
            QMessageBox.warning(self, "投票理由过长", "请将投票理由缩短至 500 字以内。")
            return
        payload = {"vote": vote, "comment": reason, "expected_user_id": self.uid}
        if self.vote_revision is not None:
            payload["expected_revision"] = self.vote_revision
        try:
            result = self.w.api.post(self.path + "/vote", payload)
            case = result.get("case") if isinstance(result, dict) else None
            if not isinstance(case, dict) or case.get("id") != self.case["id"]:
                raise ApiError("未能确认投票结果，请刷新后查看。")
        except ApiError as exc:
            self._failed("投票失败", exc)
            return
        self.draft.pop("reason", None)
        self.w.statusBar().showMessage("投票已记录", 3000)
        self.changed()

    def _settle(self):
        ok = QMessageBox.question(
            self, "提前结案", "按现有票数结案，不再等待 11 人。结案后不能继续投票或讨论。确认结案？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        try:
            self.w.api.post(f"/api/admin/arbitration/{self.case['id']}/settle", {})
        except ApiError as exc:
            self._failed("无法结案", exc)
            return
        self.changed(settled=True)

    def _failed(self, title, error, *, check_settlement=True):
        QMessageBox.warning(self, title, literal_text(error.message))
        if error.status == 409:
            self.changed()
        elif check_settlement and error.status in (400, 403, 404):
            self.changed(settled=True)

    def _discussion(self):
        card, body = _card()
        self.avatars = DiscussionAvatars(self, self.w.api)
        self.loaded_ids = set()
        self.pages = 0
        comments = QWidget()
        reasons = QWidget()
        self.messages = QVBoxLayout(comments)
        self.messages.setContentsMargins(0, 0, 0, 0)
        self.messages.setSpacing(8)
        notes = QVBoxLayout(reasons)
        notes.setContentsMargins(0, 0, 0, 0)
        notes.setSpacing(8)
        public_votes = [v for v in self.votes if (v.get("comment") or "").strip()]
        tabs = QHBoxLayout()
        tabs.addWidget(lbl("讨论区", "h2"))
        tabs.addSpacing(8)
        group = QButtonGroup(card)
        for idx, title in enumerate(("案件讨论", "投票理由")):
            tab = button(title)
            tab.setProperty("filter", True)
            tab.setCheckable(True)
            group.addButton(tab, idx)
            tabs.addWidget(tab)
        tabs.addStretch(1)
        total = lbl(f"{self.case.get('comment_count', 0)} 条讨论   ·   {len(public_votes)} 条投票理由", "muted")
        tabs.addWidget(total)
        body.addLayout(tabs)
        body.addWidget(comments)
        body.addWidget(reasons)

        def select(index):
            self.draft["tab"] = index
            comments.setVisible(index == 0)
            reasons.setVisible(index == 1)

        group.idClicked.connect(select)
        index = self.draft.get("tab", 0)
        group.button(index).setChecked(True)
        select(index)

        if self.voting and self.member:
            row = QHBoxLayout()
            self.text = QPlainTextEdit()
            self.text.setFixedHeight(64)
            self.text.setAccessibleName("案件讨论")
            self.text.setPlaceholderText("分享复测结果或提出疑问。请文明交流，讨论不计票。")
            self.text.setPlainText(self.draft.get("text", ""))
            self.text.textChanged.connect(self._draft_changed)
            row.addWidget(self.text, 1)
            send = QVBoxLayout()
            self.length = lbl(f"{len(self.text.toPlainText())} / 500", "muted")
            send.addWidget(self.length, 0, Qt.AlignCenter)
            send.addWidget(button("发表讨论", "primary", self._send))
            row.addLayout(send)
            self.messages.addLayout(row)
        elif not self.voting:
            self.messages.addWidget(lbl("本案已结束，讨论仅供查阅。", "muted"))
        self.items = QVBoxLayout()
        self.messages.addLayout(self.items)
        self.more = link_button("加载更早的讨论", self._load_comments)
        self.messages.addWidget(self.more, 0, Qt.AlignLeft)
        self.before = None
        # 从发言者主页返回时重新查询，避免复用已删除或已屏蔽的内容。
        restore = min(self.draft.pop("comment_pages", 1), 3)
        if self.case.get("comment_count"):
            for _ in range(restore):
                if not self._load_comments():
                    break
        else:
            self.more.hide()
            self.items.addWidget(lbl("暂无讨论。", "muted"))
        if not public_votes:
            notes.addWidget(lbl("还没有人填写公开投票理由。", "muted"))
        for vote in sorted(public_votes, key=_entry_time, reverse=True):
            self._entry(notes, vote, voting_reason=True)
        self.avatars.fetch()
        return card

    def _entry(self, layout, item, voting_reason=False):
        user_id = item.get("user_id")
        kind = "vote" if voting_reason else "comment"
        target = user_id if voting_reason else item.get("id")
        key = f"{kind}_{target}"
        name = item.get("user_name") or "未命名用户"
        mine = bool(self.uid and self.uid == user_id)
        text = item["comment" if voting_reason else "text"]

        def profile():
            self.draft["comment_pages"] = max(1, self.pages)
            self.w.open_profile(user_id)

        layout.addWidget(hline())
        article = QHBoxLayout()
        article.setSpacing(12)
        avatar = button("", "ghost", profile)
        avatar.setObjectName("discussionAvatar_" + key)
        avatar.setAccessibleName(f"查看{name}的主页")
        avatar.setEnabled(bool(user_id))
        avatar.setFixedSize(46, 46)
        avatar.setIconSize(QSize(40, 40))
        avatar.setStyleSheet("QPushButton { border-radius: 23px; padding: 2px; }")
        self.avatars.attach(avatar, user_id if item.get("revision") else None)
        article.addWidget(avatar, 0, Qt.AlignTop)
        content = QVBoxLayout()
        content.setSpacing(5)
        line = QHBoxLayout()
        author = link_button("", profile)
        author.setObjectName("discussionAuthor_" + key)
        author.setEnabled(bool(user_id))
        author.setStyleSheet("QPushButton {font-weight: 600; font-size: 14px;}")
        author.setText(author.fontMetrics().elidedText(name, Qt.ElideRight, 140).replace("&", "&&"))
        author.setToolTip(literal_text(name))
        line.addWidget(author)
        if mine:
            line.addWidget(lbl("我", "ok"))
        if item.get("sponsor_active"):
            badge = lbl("✦ 星冕赞助者", "small")
            badge.setStyleSheet("color:#f4dfa5;")
            line.addWidget(badge)
        level = self.w.level_name_of({"level": item.get("user_level")})
        line.addWidget(lbl(level, "muted"))
        if voting_reason:
            stance = "举报成立" if item["vote"] > 0 else "举报不成立"
            line.addWidget(lbl(f"{stance}  ·  权重 {item.get('weight', 1)}", "stat"))
        elif item.get("user_id") == self.case.get("reporter_id"):
            line.addWidget(lbl("举报人", "stat"))
        elif item.get("user_id") == self.case.get("author_id"):
            line.addWidget(lbl("作者", "stat"))
        line.addStretch(1)
        line.addWidget(lbl(fmt_time(_entry_time(item)), "muted"))
        content.addLayout(line)
        content.addWidget(_text(text))
        actions = QHBoxLayout()
        actions.setSpacing(16)

        def action(label, command, callback):
            control = link_button(label, callback)
            control.setObjectName(f"discussion{command}_{key}")
            control.setAccessibleName(f"{label} · {name}")
            actions.addWidget(control)

        if self.member and user_id and target and item.get("revision"):
            payload = {"kind": kind, "target_id": target, "revision": item["revision"],
                       "expected_user_id": self.uid}
            if mine:
                action("删除理由" if voting_reason else "删除讨论", "Delete", lambda: self._delete(payload))
            else:
                action("举报", "Report", lambda: self._report(payload))
                action("加入黑名单", "Block", lambda: self._block(user_id))
            actions.addStretch(1)
            content.addLayout(actions)
        article.addLayout(content, 1)
        layout.addLayout(article)

    def _delete(self, payload):
        vote = payload["kind"] == "vote"
        prompt = ("删除公开投票理由？投票立场和权重将保留。" if vote else "删除这条讨论？删除后无法恢复。")
        if QMessageBox.question(self, "确认删除", prompt, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            result = self.w.api.post(self.path + "/delete", payload)
            if not isinstance(result, dict) or result.get("deleted") is not True:
                raise ApiError("未能确认删除结果，请刷新后重试。")
        except ApiError as exc:
            self._failed("删除失败", exc, check_settlement=False)
            return
        if vote:
            self.draft.pop("reason", None)
        self.w.statusBar().showMessage("投票理由已删除，选票已保留" if vote else "讨论已删除", 3000)
        self.changed()

    def _report(self, payload):
        reason, ok = QInputDialog.getMultiLineText(self, "举报发言", "请说明违规原因（1～500 字，仅供管理审核）")
        if not ok:
            return
        reason = reason.strip()
        if not 1 <= len(reason) <= 500:
            QMessageBox.warning(self, "未举报", "举报原因请填写 1～500 字。")
            return
        try:
            result = self.w.api.post(self.path + "/report", dict(payload, reason=reason))
            if not isinstance(result, dict) or type(result.get("created")) is not bool:
                raise ApiError("未能确认举报结果，请稍后重试。")
        except ApiError as exc:
            self._failed("举报失败", exc, check_settlement=False)
            return
        self.w.statusBar().showMessage("举报已提交" if result["created"] else "已收到过这条举报", 3000)

    def _block(self, user_id):
        if QMessageBox.question(self, "加入黑名单", "隐藏此人在所有案件中的讨论和投票理由？"
                                "不会改变票数，可在「我的黑名单」中恢复。", QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            set_block(self.w.api, self.uid, user_id, True)
        except ApiError as exc:
            self._failed("加入黑名单失败", exc, check_settlement=False)
            return
        self.w.statusBar().showMessage("已加入黑名单", 3000)
        self.changed()

    def _load_comments(self):
        suffix = f"?before={self.before}" if self.before else ""
        try:
            page = self.w.api.get(self.path + "/comments" + suffix)
        except ApiError as exc:
            self.more.setText("讨论暂时无法读取，点击重试")
            self.more.setToolTip(literal_text(exc.message))
            return False
        for item in page["items"]:
            cid = item.get("id")
            if cid:
                if cid in self.loaded_ids:
                    continue
                self.loaded_ids.add(cid)
            self._entry(self.items, item)
        self.pages += 1
        self.avatars.fetch()
        cursor = page.get("next_before")
        self.before = cursor if type(cursor) is int and 0 < cursor < (self.before or 2**63) else None
        self.more.setText("加载更早的讨论")
        self.more.setToolTip("")
        self.more.setVisible(bool(self.before))
        return bool(self.before)

    def _draft_changed(self):
        self.draft["text"] = self.text.toPlainText()
        self.length.setText(f"{len(self.draft['text'])} / 500")
        self.draft.pop("request_id", None)

    def _send(self):
        text = self.text.toPlainText().strip()
        if not 1 <= len(text) <= 500:
            QMessageBox.warning(self, "未发表", "讨论内容请填写 1～500 字。")
            return
        # 服务端已收到但客户端未拿到响应时，原文重试仍使用同一个标识。
        request_id = self.draft.setdefault("request_id", secrets.token_hex(16))
        try:
            result = self.w.api.post(self.path + "/comments", {
                "text": text, "request_id": request_id, "expected_user_id": self.uid})
            if not isinstance(result, dict) or type(result.get("created")) is not bool:
                raise ApiError("未能确认发表结果，请稍后重试。")
        except ApiError as exc:
            self._failed("发表失败", exc)
            return
        self.draft.pop("text", None)
        self.draft.pop("request_id", None)
        self.w.statusBar().showMessage("讨论已发表" if result["created"] else "已收到过这条讨论", 3000)
        self.changed()
