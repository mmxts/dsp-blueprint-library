"""远程账号的个人云备份。用户指定来源后才读取文件，操作期间锁定账号。"""

from __future__ import annotations

from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLineEdit,
    QMessageBox, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..kinds import kind_label
from ..permissions import level_of
from . import cloud
from .api import ApiError
from .tasks import run_operation
from .widgets import button, lbl, literal_text


class CloudDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.api = window.api
        self.origin = self.api.base
        self.uid = window.user["id"]
        self.account = f"@{window.user.get('username', '')}  ·  #{self.uid}"
        self.items = []
        # 账号切换可能在传输期间关闭此窗口。工作线程只读标记，不接触 Qt 控件。
        closed = self._closed = Event()
        self.finished.connect(lambda _: closed.set())
        self.destroyed.connect(lambda: closed.set())
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("个人云备份")
        self.resize(780, 630)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(9)
        heading = QHBoxLayout()
        heading.addWidget(lbl("个人云备份", "h2"))
        heading.addStretch()
        heading.addWidget(lbl(self.account, "stat"))
        layout.addLayout(heading)
        address = QLineEdit(self.origin)
        address.setAccessibleName("云备份服务器")
        address.setReadOnly(True)
        address.setCursorPosition(0)
        layout.addWidget(address)
        layout.addWidget(lbl("请确认你信任此服务器，运营者可以访问备份。每个账号最多 2,000 项，"
                             "私有原件合计 256 MiB。服务器上已有的蓝图只存引用。", "muted", wrap=True))

        def action(row, key, title, fn, style="ghost"):
            control = button(title, style, fn)
            control.setObjectName("cloud" + key)
            row.addWidget(control)
            return control

        sources = QHBoxLayout()
        sources.addWidget(lbl("添加备份", "h3"))
        sources.addStretch()
        action(sources, "Library", "我的投稿和订阅", self._library)
        action(sources, "Files", "选择蓝图文件…", self._files)
        action(sources, "Local", "从本机库备份…", self._local)
        layout.addLayout(sources)

        toolbar = QHBoxLayout()
        self.count = lbl("点击刷新以读取云端清单", "muted")
        toolbar.addWidget(self.count)
        toolbar.addStretch()
        action(toolbar, "Refresh", "刷新清单", self._refresh)
        self.table = QTableWidget(0, 4)
        self.table.setObjectName("cloudEntries")
        self.table.setAccessibleName("云端备份清单，可按住 Ctrl 或 Shift 多选")
        self.table.setHorizontalHeaderLabels(["蓝图名称", "类型", "备份方式", "内容指纹"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(3, 132)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        self.select_all = action(toolbar, "SelectAll", "全选", self.table.selectAll)
        self.delete = action(toolbar, "Delete", "删除所选…", self._delete, "danger")
        self.restore = action(toolbar, "Restore", "恢复所选…", self._restore, "primary")
        self.select_all.setEnabled(False)
        self.delete.setEnabled(False)
        self.restore.setEnabled(False)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        layout.addLayout(toolbar)
        layout.addWidget(self.table, 1)
        layout.addWidget(lbl("按住 Ctrl 或 Shift 多选。仅在所选目录内合并，相同内容跳过，同名不同内容另存。"
                             "他人作品会重新核对订阅资格，需付费或不可用的项目跳过，不扣积分。", "muted", wrap=True))
        self.result = QPlainTextEdit()
        self.result.setObjectName("cloudResult")
        self.result.setAccessibleName("云备份操作结果")
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("这里会列出完成、跳过和失败的项目。中断后可以重新选择同一来源重试。")
        self.result.setFixedHeight(94)
        layout.addWidget(self.result)
        layout.addWidget(button("关闭", "ghost", self.reject), 0, Qt.AlignRight)

    def _current(self):
        if self._closed.is_set():
            return False
        if (self.w.api is self.api and self.api.remote is True and self.api.base == self.origin
                and (self.w.user or {}).get("id") == self.uid and level_of(self.w.user) != 6):
            return True
        self.reject()
        return False

    def _confirm(self, title, description):
        if not self._current():
            return False
        message = f"{self.origin}\n{self.account}\n\n{description}"
        return QMessageBox.question(self, title, literal_text(message),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _selection_changed(self):
        selected = self.table.selectionModel().selectedRows()
        self.count.setText(f"共 {len(self.items)} 项   ·   已选 {len(selected)} 项")
        self.delete.setEnabled(bool(selected))
        self.restore.setEnabled(bool(selected))

    def _selected(self):
        return [self.items[i.row()] for i in self.table.selectionModel().selectedRows()]

    def _show_entries(self, items):
        self.table.clearSelection()
        self.items = items
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            values = (item["name"], kind_label(item["kind"]),
                      "库内引用" if item["reference"] else "私有原件", item["fingerprint"])
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(literal_text(value))
                self.table.setItem(row, column, cell)
        self.select_all.setEnabled(bool(items))
        self._selection_changed()

    def _run(self, title, operation=None, *, refresh=True):
        if not self._current():
            return
        api, uid, closed = self.api, self.uid, self._closed

        def work(_):
            lines = []
            if closed.is_set():
                return lines, None
            if operation:
                try:
                    lines = operation(api, uid)
                except (OSError, ValueError, ApiError):
                    lines = ["失败 · 操作中断，请核对来源、登录状态和服务器连接。已完成的项目可以保留。"]
            if not refresh or closed.is_set():
                return lines, None
            try:
                return lines, cloud.entries(api, uid)
            except (OSError, ValueError, ApiError):
                return lines + ["失败 · 无法读取云端清单，请检查服务器版本或重新登录后刷新。"], None

        def finished(response):
            if closed.is_set() or not self._current():
                return
            report, entries = response
            if operation:
                self.result.setPlainText("\n".join(report) or "没有可处理的蓝图。")
            elif report:
                self.result.appendPlainText("\n".join(report))
            if refresh:
                self._show_entries(entries or [])
                if entries is None:
                    self.count.setText("清单读取失败")

        run_operation(self, title, "正在按当前账号逐项核对，请稍候。", work, finished)

    def _refresh(self):
        self._run("刷新云端清单")

    def _library(self):
        if self._confirm("备份投稿和订阅", "将当前服务器上本账号的投稿和订阅加入备份？只保存引用。"):
            self._run("备份投稿和订阅", lambda api, uid: cloud.backup(api, uid, library=True))

    def _files(self):
        chosen, _ = QFileDialog.getOpenFileNames(self, "选择本人蓝图", "", "蓝图文件 (*.txt *.mecha)",
                                                 options=QFileDialog.DontResolveSymlinks)
        if not chosen:
            return
        files = [Path(name) for name in chosen]
        sample = "、".join(p.name for p in files[:3]) + ("…" if len(files) > 3 else "")
        if self._confirm("备份所选文件", f"确认备份这 {len(files)} 个文件？\n{sample}\n\n"
                         "将发送蓝图名称和内容指纹，未匹配的文件会上传原件。请仅选择有权备份的文件。"):
            self._run("备份所选文件", lambda api, uid: cloud.backup(api, uid, files=files))

    def _local(self):
        directory = QFileDialog.getExistingDirectory(self, "选择包含 dspm.db 和 uploads 的本机库",
                                                     options=QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if not directory:
            return
        username, ok = QInputDialog.getText(self, "验证本机库", "本机库用户名")
        if not ok or not username.strip():
            return
        password, ok = QInputDialog.getText(self, "验证本机库", "本机库密码（仅在本机验证）", QLineEdit.Password)
        if not ok or not password:
            return
        if self._confirm("从本机库备份", f"从 {directory}\n备份本机账号 @{username.strip()} 的投稿和订阅？\n\n"
                         "本人原件按需上传，他人订阅只保存引用。本机库只读，不上传密码、目录或数据库。"):
            local = (Path(directory), username.strip(), password)
            self._run("备份本机库", lambda api, uid: cloud.backup(api, uid, local=local))

    def _restore(self):
        items = self._selected()
        if not items:
            return
        chosen = QFileDialog.getExistingDirectory(self, "选择本机恢复目录",
                                                  options=QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks)
        if chosen and self._confirm("恢复所选蓝图", f"恢复 {len(items)} 项到以下目录？\n{chosen}\n\n"
                                    "已有文件不会被覆盖。将重新订阅可用的他人作品，需付费的项目会跳过。"):
            self._run("恢复所选蓝图", lambda api, uid: cloud.restore(api, uid, items, Path(chosen)), refresh=False)

    def _delete(self):
        items = self._selected()
        if items and self._confirm("删除云端备份", f"永久删除选中的 {len(items)} 项云端备份？"
                                   "删除后无法从此处恢复，不影响本机文件、原投稿或订阅。"):
            self._run("删除云端备份", lambda api, uid: cloud.delete(api, uid, items))
