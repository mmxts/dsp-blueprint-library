"""只记录当前钻取路径；侧栏切换或退出账号时清空。"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QScrollArea, QTabWidget


def restore_after_layout(page, point, content):
    """Qt 6.5 尚不支持 singleShot 的上下文回调重载。控件销毁时一起取消。"""
    timer = QTimer(content)
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: point.restore(page))
    timer.timeout.connect(timer.deleteLater)
    timer.start(0)


def _inner_scroll(tabs):
    page = tabs.currentWidget()
    return page if isinstance(page, QScrollArea) else page.findChild(QScrollArea)


@dataclass
class ReturnPoint:
    key: str
    label: str
    identity: int | None = None
    offset: int = 0
    tab: int = 0
    inner_offset: int = 0
    connection_kind: str = ""

    @classmethod
    def capture(cls, window):
        key = window.current_key
        names = {"personal": "收藏与历史", "catalog": "蓝图广场", "detail": "蓝图详情",
                 "profile": "个人主页", "connections": "关注与粉丝",
                 "arbitration": "裁决庭", "wallet": "积分商城", "settings": "设置"}
        if key not in names:
            return None
        point = cls(key, names[key])
        page = window.stack.currentWidget()
        if key == "personal":
            point.label = "浏览历史" if page.history else "我的收藏"
        elif key == "detail":
            point.identity = page.bp_id
        elif key == "profile":
            point.identity = page.uid
        elif key == "arbitration":
            point.identity = page.case_id
            point.tab = page.filter.currentIndex()
        elif key == "connections":
            point.connection_kind = page.kind
            point.label = page.title.text()
        # 设置和商城没有 scroll 属性，page.scroll 取到的是 QWidget.scroll 方法。
        scroll = page.findChild(QScrollArea)
        if scroll is not None:
            point.offset = scroll.verticalScrollBar().value()
            tabs = scroll.widget()
            if isinstance(tabs, QTabWidget):
                point.tab = tabs.currentIndex()
                point.label = tabs.tabText(point.tab)
                inner = _inner_scroll(tabs)
                if inner is not None:
                    point.inner_offset = inner.verticalScrollBar().value()
        return point

    def restore(self, page):
        scroll = page.findChild(QScrollArea)
        if scroll is None:
            return
        scroll.verticalScrollBar().setValue(self.offset)
        tabs = scroll.widget()
        if isinstance(tabs, QTabWidget):
            inner = _inner_scroll(tabs)
            if inner is not None:
                inner.verticalScrollBar().setValue(self.inner_offset)
