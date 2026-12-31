"""管理端按举报当时的内容审核讨论发言。"""

from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QMessageBox,
    QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .tasks import LatestRequest, run_operation
from .widgets import button, fmt_time, lbl


class DiscussionReports(QDialog):
    def __init__(self, api, uid: int, parent=None):
        super().__init__(parent)
        self.api = api
        self.uid = uid
        self.changed = False
        self.pages = [None]
        self.before = None
        self.items = []
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._failed)
        self.finished.connect(self.request.invalidate)

        self.setWindowTitle("裁决庭 · 讨论举报")
        self.resize(850, 620)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(lbl("待处理的讨论举报", "h2"))
        heading.addStretch()
        self.refresh = button("刷新", "ghost", self._load)
        self.prev = button("上一页", "ghost", self._prev)
        self.next = button("下一页", "ghost", self._next)
        for control in (self.refresh, self.prev, self.next):
            heading.addWidget(control)
        column.addLayout(heading)
        self.notice = lbl("", "muted", wrap=True)
        column.addWidget(self.notice)
        self.table = QTableWidget(0, 6)
        self.table.setObjectName("discussionReportList")
        self.table.setHorizontalHeaderLabels(["举报", "案件", "类型", "被举报人", "举报人", "举报时间"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._select)
        column.addWidget(self.table, 2)
        column.addWidget(lbl("举报理由", "h3"))
        self.reason = QPlainTextEdit()
        self.reason.setAccessibleName("举报理由")
        self.reason.setReadOnly(True)
        column.addWidget(self.reason, 1)
        self.title = lbl("", "h3")
        column.addWidget(self.title)
        self.snapshot = QPlainTextEdit()
        self.snapshot.setAccessibleName("举报时的发言")
        self.snapshot.setReadOnly(True)
        column.addWidget(self.snapshot, 2)
        column.addWidget(lbl("只处理举报时的版本。发言已删除或更新时保留现状，投票和裁决结果不变。",
                             "muted", wrap=True))
        actions = QHBoxLayout()
        self.remove = button("移除违规内容", "danger", lambda: self._resolve("resolved"))
        self.dismiss = button("驳回举报", "ghost", lambda: self._resolve("dismissed"))
        actions.addWidget(self.remove)
        actions.addWidget(self.dismiss)
        actions.addStretch()
        close = button("关闭", "ghost", self.reject)
        close.setDefault(True)
        actions.addWidget(close)
        column.addLayout(actions)
        self._load()

    def _prev(self):
        self.pages.pop()
        self._load()

    def _next(self):
        self.pages.append(self.before)
        self._load()

    def _load(self):
        self.items = []
        self.table.setRowCount(0)
        self._select()
        self.refresh.setEnabled(False)
        self.prev.setEnabled(False)
        self.next.setEnabled(False)
        self.notice.setText("正在读取举报…")
        before = self.pages[-1]
        url = "/api/admin/discussion-reports" + (f"?before={before}" if before else "")
        api = self.api
        self.request.start(lambda: api.get(url))

    def _failed(self, message):
        self.notice.setText("暂时无法加载，请刷新重试。" + message)
        self.refresh.setEnabled(True)
        self.prev.setEnabled(len(self.pages) > 1)

    def _render(self, result):
        self.items = result["items"]
        self.before = result.get("next_before")
        self.refresh.setEnabled(True)
        self.prev.setEnabled(len(self.pages) > 1)
        self.next.setEnabled(bool(self.before))
        self.notice.setText(f"第 {len(self.pages)} 页 · 本页 {len(self.items)} 条" if self.items else
                            ("本页已处理完，请返回上一页。" if len(self.pages) > 1 else "没有待处理的讨论举报。"))
        self.table.setRowCount(len(self.items))
        for row, item in enumerate(self.items):
            values = (f"#{item['id']}", f"#{item['case_id']}",
                      "投票理由" if item["kind"] == "vote" else "评论",
                      f"{item['user_name']} · #{item['user_id']}", f"#{item['reporter_id']}",
                      fmt_time(item["created_at"]))
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
        if self.items:
            self.table.selectRow(0)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.items[rows[0].row()] if rows and self.items else None

    def _select(self):
        item = self._selected()
        self.remove.setEnabled(bool(item))
        self.dismiss.setEnabled(bool(item))
        self.reason.setPlainText(item["reason"] if item else "")
        self.title.setText(f"举报时的发言 · 版本 {item['revision']}" if item else "举报时的发言")
        self.snapshot.setPlainText(item["text"] if item else "")

    def _resolve(self, status):
        item = self._selected()
        if not item:
            return
        rid = item["id"]
        prompt = ("移除举报时的内容？已更新的发言、投票和裁决结果均不受影响。"
                  if status == "resolved" else "驳回这条举报？原发言不做更改。")
        if QMessageBox.question(self, f"处理举报 #{rid}", prompt,
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        api = self.api
        body = {"status": status, "expected_user_id": self.uid}
        run_operation(self, "处理讨论举报", "正在核对被举报的版本…",
                      lambda _: api.post(f"/api/admin/discussion-reports/{rid}/resolve", body), self._done)

    def _done(self, result):
        self.changed = True
        self._load()
        if result["status"] == "dismissed":
            message = "已驳回举报。"
        elif result.get("removed"):
            message = "已移除违规内容。"
        else:
            message = "发言已删除或更新，仅将举报标为已处理。"
        QMessageBox.information(self, "举报处理完成", message)
