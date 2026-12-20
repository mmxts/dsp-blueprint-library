"""戴森球计划蓝图管理平台 · 桌面程序主窗口。

窗口里内置本地 HTTP 服务（同进程线程），界面用 Qt 原生的，不走浏览器。
"""

from __future__ import annotations

import base64
import os
import sqlite3
import sys
import time
import urllib.parse
import webbrowser
from html import escape as _html_escape
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEasingCurve,
    QEvent,
    QIODevice,
    QPropertyAnimation,
    QSize,
    Signal,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLayout,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, dysonmod, economy, permissions
from ..config import load_local_config, save_local_config
from ..kinds import KIND_LABELS, kind_label
from ..input_items import INPUT_EXTRA_ICONS, INPUT_GROUP_ORDER, INPUT_GROUPS
from ..product_data import GROUP_ORDER, PRODUCT_GROUPS
from ..product_icons import PRODUCT_ICON_FILES
from .api import ApiError
from .theme import asset_path, make_icon
from .widgets import (
    BlueprintCard,
    button,
    chip,
    fmt_bytes,
    fmt_date,
    fmt_time,
    hline,
    lbl,
    link_button,
    make_alien_pixmap,
    make_avatar_pixmap,
    make_emoji_pixmap,
    make_gear_pixmap,
    make_sweat_bean_pixmap,
    make_white_icon,
    sponsor_name_html,
)

KIND_OPTIONS = [("工厂蓝图", "factory"), ("戴森球蓝图", "dyson_sphere"), ("机甲蓝图", "mecha")]


def rate_text(per_minute, pref: str = "min") -> str:
    """把库里的“每分钟产量”按当前偏好显示。"""
    v = float(per_minute or 0)
    return f"{v / 60:g} /秒" if pref == "sec" else f"{v:g} /分"


def rate_display_value(per_minute, pref: str) -> float:
    v = float(per_minute or 0)
    return v / 60 if pref == "sec" else v


def rate_to_min(value, pref: str) -> float:
    v = float(value or 0)
    return v * 60 if pref == "sec" else v
KIND_HELP = {
    "factory": "点订阅后，文件会自动放进 Blueprint\\订阅\\。进游戏的蓝图界面，找到「订阅」文件夹就能用。",
    "dyson_sphere": "原版游戏：点「复制蓝图码」，进戴森球面板粘贴。\n更快：点「在游戏里应用」——装了 DSPM 一键应用插件（第一次点按钮会帮你装，装完重启游戏）后，程序把码发给游戏。戴森球面板（Y）开着，就用面板里选中的那颗球；没开面板，就用当前星系的球。单层壳要先在戴森球面板点选目标层级。",
    "mecha": "订阅后 .mecha 会放进 Customize\\Mecha\\（文件名带 [订阅] 前缀）。\n游戏里按 C → 装甲自定义 → 左侧选择 → 加载。",
}


def open_external_url(url: str) -> bool:
    """Windows 上先用 ShellExecute (os.startfile)，再走 Qt / webbrowser。
    Qt 的 openUrl 有时返回 True 但系统没真打开；不能信它的返回值就停。"""
    if os.name == "nt":
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        except OSError:
            pass
    try:
        if QDesktopServices.openUrl(QUrl(url)):
            return True
    except Exception:
        pass
    try:
        os.startfile(url)  # type: ignore[attr-defined]
        return True
    except Exception:
        pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #

class MainWindow(QMainWindow):
    def __init__(self, api, backend, data_dir):
        super().__init__()
        self.api = api
        self.backend = backend
        self.data_dir = Path(data_dir)
        self.user = None
        self.needs_setup = False
        self.current_key = "catalog"
        self._admin_window = None
        self.level_names = dict(permissions.DEFAULT_LEVEL_NAMES)
        cfg = load_local_config(self.data_dir)
        self.unit_pref = cfg.get("unit_pref") if cfg.get("unit_pref") in ("min", "sec") else "min"

        self.setWindowTitle("DSP 蓝图库 · 戴森球计划蓝图管理平台 · 测试版")
        self.resize(1400, 900)
        self.setMinimumSize(1120, 720)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = Sidebar(self)
        outer.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        self.catalog_page = CatalogPage(self)
        self.detail_page = DetailPage(self)
        self.submit_page = SubmitPage(self)
        self.me_page = MePage(self)
        self.arbitration_page = ArbitrationPage(self)
        self.wallet_page = WalletPage(self)
        self.profile_page = ProfilePage(self)
        self.settings_page = SettingsPage(self)
        for page in (self.catalog_page, self.detail_page, self.submit_page,
                     self.me_page, self.arbitration_page, self.wallet_page, self.profile_page,
                     self.settings_page):
            self.stack.addWidget(page)

        self.statusBar().showMessage("就绪")
        self._boot_user()
        self._load_levels()
        self.sidebar.refresh_user()
        self.show_page("catalog")
        QTimer.singleShot(1400, self._maybe_update_announcement)

    # ----- 账号状态

    def set_unit_pref(self, pref: str) -> None:
        self.unit_pref = "sec" if pref == "sec" else "min"
        cfg = load_local_config(self.data_dir)
        cfg["unit_pref"] = self.unit_pref
        try:
            save_local_config(self.data_dir, cfg)
        except OSError:
            pass

    def _boot_user(self) -> None:
        try:
            me = self.api.me()
            self.user = me.get("user")
            self.needs_setup = bool(me.get("needs_setup"))
        except ApiError as exc:
            self.user = None
            self.statusBar().showMessage(str(exc))

    def _load_levels(self) -> None:
        try:
            r = self.api.get("/api/levels")
            self.level_names = {int(x["level"]): x["name"] for x in r.get("levels", [])}
        except Exception:
            pass

    def _maybe_update_announcement(self) -> None:
        """更新后自动弹更新公告；配置了 update_feed_url 时顺便联网查新版本。"""
        try:
            state = self.api.get("/api/update/state")
        except ApiError:
            return
        if state.get("show_announcement"):
            notes = state.get("notes") or []
            body = "\n".join("· " + str(n) for n in notes[:20]) or "已更新。"
            box = QMessageBox(self)
            box.setWindowTitle("这次更新 · v" + str(state.get("version") or ""))
            box.setText("这次有这些变化：\n\n" + body)
            box.exec()
            try:
                self.api.post("/api/update/announced", {})
            except ApiError:
                pass
        if state.get("feed_configured"):
            try:
                r = self.api.get("/api/update/check")
            except ApiError:
                return
            if r.get("update_available"):
                msg = (f"发现新版本 {r.get('latest')}（当前 {r.get('current')}）。\n\n"
                       + "\n".join("· " + str(n) for n in (r.get("notes") or [])[:10]))
                if r.get("download_url"):
                    msg += "\n\n下载：" + str(r.get("download_url"))
                QMessageBox.information(self, "发现新版本", msg)

    def level_name_of(self, user: dict | None) -> str:
        if not user:
            return "游客"
        try:
            lvl = int(user.get("level") or permissions.level_of(user))
        except (TypeError, ValueError):
            lvl = 5
        return self.level_names.get(lvl, permissions.DEFAULT_LEVEL_NAMES.get(lvl, str(lvl)))

    def set_user(self, user: dict | None) -> None:
        self.user = user
        if user:
            self.needs_setup = False
        self.sidebar.refresh_user()

    def handle_user_button(self) -> None:
        if self.user:
            self.logout()
        else:
            self.open_login()

    def open_login(self) -> bool:
        dlg = LoginDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.user:
            self.set_user(dlg.user)
            self.statusBar().showMessage("已登录：" + (dlg.user.get("display_name") or ""), 4000)
            self.refresh_current()
            return True
        return False

    def ensure_login(self) -> bool:
        if self.user:
            return True
        return self.open_login()

    def logout(self) -> None:
        if self._admin_window is not None:
            try:
                self._admin_window.close()
            except Exception:
                pass
            self._admin_window = None
        self.api.logout()
        self.user = None
        self.sidebar.refresh_user()
        self.statusBar().showMessage("已退出登录", 4000)
        self.show_page("catalog")

    # ----- 路由

    def show_page(self, key: str) -> None:
        if key == "me" and self.user:
            # 点「我的」直接进自己的个人主页（主页里已有投稿/反馈/订阅/本机 tabs）
            self.open_profile(int(self.user["id"]))
            return
        pages = {"catalog": self.catalog_page, "submit": self.submit_page,
                 "me": self.me_page, "arbitration": self.arbitration_page,
                 "wallet": self.wallet_page, "settings": self.settings_page}
        page = pages.get(key)
        if page is None:
            return
        self.current_key = key
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active(key)
        try:
            page.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "出错了", exc.message)

    def open_admin_window(self) -> None:
        """管理端单独开窗口（只有管理员能进）。"""
        if not permissions.is_admin(self.user):
            QMessageBox.information(self, "管理端", "这个账号不是管理员。")
            return
        if self._admin_window is not None and self._admin_window.isVisible():
            self._admin_window.raise_()
            self._admin_window.activateWindow()
            return
        self._admin_window = AdminWindow(self)
        self._admin_window.show()

    def refresh_current(self) -> None:
        if self.current_key == "detail":
            self.detail_page.refresh()
            return
        if self.current_key == "profile":
            self.profile_page.refresh()
            return
        self.show_page(self.current_key)

    def open_detail(self, bp_id: int) -> None:
        self.current_key = "detail"
        self.stack.setCurrentWidget(self.detail_page)
        self.sidebar.set_active("catalog")
        try:
            self.detail_page.load(int(bp_id))
        except ApiError as exc:
            QMessageBox.warning(self, "打不开这张蓝图", exc.message)

    def open_profile(self, user_id: int) -> None:
        self.current_key = "profile"
        self.stack.setCurrentWidget(self.profile_page)
        self.sidebar.set_active("me" if self.user and user_id == self.user.get("id") else "")
        try:
            self.profile_page.load(int(user_id))
        except ApiError as exc:
            QMessageBox.warning(self, "打不开个人主页", exc.message)

    def show_tag(self, tag: str) -> None:
        """详情页点标签 → 回广场把该标签加进叠加筛选。"""
        cp = self.catalog_page
        cp.apply_view(None)
        cp.q = tag
        cp.page = 1
        self.show_page("catalog")

    def closeEvent(self, event):  # noqa: N802
        try:
            self.backend.stop()
        except Exception:
            pass
        super().closeEvent(event)


# --------------------------------------------------------------------------- #
# 侧栏
# --------------------------------------------------------------------------- #

class Sidebar(QFrame):
    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.w = window
        self.setObjectName("sidebar")
        self.setFixedWidth(216)

        v = QVBoxLayout(self)
        v.setContentsMargins(16, 20, 16, 14)
        v.setSpacing(5)

        brand = QHBoxLayout()
        brand.setSpacing(9)
        logo = QLabel()
        _lp = QPixmap(str(asset_path("brand/dsp-logo.png")))
        if _lp.isNull():
            _lp = make_icon(40).pixmap(40, 40)
        logo.setPixmap(_lp.scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        brand.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        t = QLabel("DSP 蓝图库")
        t.setStyleSheet("font-size: 16px; font-weight: 700;")
        s = QLabel("蓝图管理平台")
        s.setStyleSheet("font-size: 10px; color: #6e83a0; letter-spacing: 1px;")
        tv.addWidget(t)
        tv.addWidget(s)
        brand.addLayout(tv)
        brand.addStretch(1)
        v.addLayout(brand)
        v.addSpacing(22)

        self.nav_buttons: dict[str, QPushButton] = {}
        nav_icons = {"catalog": "dsp-icon-40.png", "submit": "factory-40-icon.png",
                     "me": "mech-tech.png", "wallet": "matrix-1.png"}
        for key, text in (("catalog", "蓝图广场"), ("submit", "投稿"), ("me", "我的"),
                          ("arbitration", "裁决庭 · 测试"), ("wallet", "积分商城"), ("settings", "设置")):
            b = QPushButton(text)
            b.setProperty("nav", True)
            b.setProperty("active", False)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, k=key: self.w.show_page(k))
            if key == "settings":
                b.setIcon(QIcon(make_gear_pixmap(20)))
            elif key == "arbitration":
                b.setIcon(QIcon(make_alien_pixmap(20)))
            else:
                b.setIcon(make_white_icon("icons/" + nav_icons.get(key, "dsp-icon-40.png"), 20))
            b.setIconSize(QSize(20, 20))
            self.nav_buttons[key] = b
            v.addWidget(b)

        self.admin_btn = QPushButton("进入管理端 →")
        self.admin_btn.setProperty("filter", True)
        self.admin_btn.setCursor(Qt.PointingHandCursor)
        self.admin_btn.clicked.connect(self.w.open_admin_window)
        self.admin_btn.setVisible(False)
        v.addSpacing(8)
        v.addWidget(self.admin_btn)

        v.addStretch(1)

        self.avatar_lbl = QLabel()
        self.avatar_lbl.setFixedSize(42, 42)
        v.addWidget(self.avatar_lbl)
        self.uname = QLabel("未登录")
        self.uname.setTextFormat(Qt.RichText)
        self.uname.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.urole = QLabel("注册后能订阅、打分")
        self.urole.setStyleSheet("font-size: 11px; color: #8194b3;")
        self.user_btn = QPushButton("登录 / 注册")
        self.user_btn.setProperty("variant", "ghost")
        self.user_btn.setCursor(Qt.PointingHandCursor)
        self.user_btn.clicked.connect(self.w.handle_user_button)
        v.addWidget(self.uname)
        v.addWidget(self.urole)
        v.addSpacing(5)
        v.addWidget(self.user_btn)

        vv = QLabel(f"v{__version__} · 桌面版")
        vv.setStyleSheet("font-size: 10px; color: #3f5270;")
        v.addWidget(vv)

    def set_active(self, key: str) -> None:
        for k, b in self.nav_buttons.items():
            b.setProperty("active", k == key)
            b.style().unpolish(b)
            b.style().polish(b)
        admin = permissions.is_admin(self.w.user)
        self.admin_btn.setVisible(bool(admin))

    def refresh_user(self) -> None:
        u = self.w.user
        if u:
            self.uname.setText(sponsor_name_html(u.get("display_name") or u.get("username") or "",
                                             bool(u.get("sponsor_active"))))
            role = self.w.level_name_of(u)
            self.urole.setText(f"@{u.get('username', '')} · {role}")
            self.user_btn.setText("退出登录")
        else:
            self.uname.setText("未登录")
            self.urole.setText("注册后能订阅、打分")
            self.user_btn.setText("登录 / 注册")
        self.avatar_lbl.setPixmap(make_avatar_pixmap(u or {"display_name": "游"}, 42))
        admin = permissions.is_admin(u)
        self.admin_btn.setVisible(bool(admin))


# --------------------------------------------------------------------------- #
# 蓝图广场
# --------------------------------------------------------------------------- #

_TAG_ICON_FILES = {
    "全部": "dsp-icon-40.png", "有增产剂": "spray-coater.png", "无增产剂": "spray-coater-off.png",
    "有密铺": "matrix.png", "无密铺": "matrix-off.png",
    "黑盒": "factory-40-icon.png", "超市": "transport-icon-40.png", "新手": "mech-tech.png",
    "非制造型蓝图": "dsp-icon-40.png",
    "白糖": "matrix.png", "蓝糖": "matrix-1.png", "红糖": "matrix-2.png",
    "黄糖": "matrix-3.png", "紫糖": "matrix-4.png", "绿糖": "dyson-sphere-component.png",
    "太阳帆": "dyson-sphere-component.png", "火箭": "rocket.png", "光子": "planetary-icon-80.png",
    "研究": "matrix.png", "战斗": "mecha-laser.png", "物流": "transport-icon-40.png",
    "采矿": "ore-icon.png", "电力": "tower-icon-1-80px.png", "蓝图组件": "dyson-sphere-component.png",
    "戴森球": "planetary-icon-80.png", "机甲外观": "mecha-front.png",
    "黑雾": "darkfog-logo-160.png", "仙术": "dsp-icon-40.png", "沙盒": "planetary-icon-80.png",
}


def _tag_view_icon(name: str, criteria: dict | None = None):
    """标签页图标优先用游戏原生素材；TagViewsDialog 里也能手填 emoji。"""
    custom = str((criteria or {}).get("icon") or "").strip()
    if custom:
        p = asset_path("icons/" + custom)
        if p.is_file():
            return QIcon(str(p))
        if custom.startswith("defaults/"):
            p2 = asset_path(custom)
            if p2.is_file():
                return QIcon(str(p2))
        return QIcon(make_emoji_pixmap(custom[:2], 17))
    fn = _TAG_ICON_FILES.get(name)
    if fn:
        p = asset_path("icons/" + fn)
        if p.is_file():
            return QIcon(str(p))
    return QIcon(make_emoji_pixmap("🏷", 17))


class TagPicker(QWidget):
    """投稿/编辑用：只在广场那组图标标签里选，不能手打新标签。"""

    toggled = Signal(str, bool)

    def __init__(self, window, selected=None, parent=None):
        super().__init__(parent)
        self.w = window
        self.buttons: dict[str, QPushButton] = {}
        try:
            views = window.api.get("/api/tag-views").get("views") or []
        except ApiError:
            views = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)
        names = {str(x.get("name") or "").strip() for x in (selected or [])}
        for j, v in enumerate(views):
            name = str(v.get("name") or "").strip()
            if not name or name in self.buttons:
                continue
            b = QPushButton(name)
            b.setProperty("filter", True)
            b.setCheckable(True)
            b.setChecked(name in names)
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(_tag_view_icon(name, v.get("criteria")))
            b.setIconSize(QSize(19, 19))
            b.clicked.connect(lambda checked=False, n=name: self._on_click(n, checked))
            grid.addWidget(b, j // 6, j % 6)
            self.buttons[name] = b
        for c in range(6):
            grid.setColumnStretch(c, 1)

    def _toggle(self, name: str, checked: bool) -> None:
        if not checked:
            return
        opp = ""
        if name.startswith("有"):
            opp = "无" + name[1:]
        elif name.startswith("无"):
            opp = "有" + name[1:]
        if opp in self.buttons:
            self.buttons[opp].setChecked(False)

    def _on_click(self, name: str, checked: bool) -> None:
        self._toggle(name, checked)
        self.toggled.emit(name, checked)

    def set_selected(self, names) -> None:
        chosen = set(str(x) for x in (names or []))
        for n, b in self.buttons.items():
            b.setChecked(n in chosen)

    def set_checked(self, name: str, checked: bool = True) -> None:
        if name in self.buttons:
            self.buttons[name].setChecked(checked)

    def selected_names(self) -> list[str]:
        return [n for n, b in self.buttons.items() if b.isChecked()]


class FileDropLabel(QLabel):
    """拖一个本地文件到这个框里 = 选择这个文件。"""

    fileDropped = Signal(str)

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(58)
        self.setStyleSheet("QLabel{background-color:#0c2630;border:1px dashed #36717a;"
                           "border-radius:10px;color:#8fb6b4;padding:10px;font-size:12px;}")

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    self.fileDropped.emit(url.toLocalFile())
                    break
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class CatalogPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.q = ""
        self.kind = ""
        self.sort = "composite"
        self.page = 1
        self.category_top = ""
        self.category_sub = ""
        self.version_family = ""
        self.tag = ""
        self.without_tag = ""
        self.product = ""
        self.active_view_id: int | None = None
        self.views: list[dict] = []

        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 16)
        v.setSpacing(8)

        top = QHBoxLayout()
        tv = QVBoxLayout()
        tv.setSpacing(2)
        tv.addWidget(lbl("蓝图广场", "h1"))
        tv.addWidget(lbl("订阅喜欢的蓝图，它就会自动出现在你的游戏蓝图文件夹里。", "muted"))
        top.addLayout(tv)
        top.addStretch(1)
        self.stats_lbl = lbl("", "muted")
        self.stats_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(self.stats_lbl)
        v.addLayout(top)
        v.addSpacing(6)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜蓝图、作者、标签…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.returnPressed.connect(self.on_search)
        self.search.textChanged.connect(self._on_search_text)
        tools.addWidget(self.search)
        tools.addWidget(button("搜索", "ghost", self.on_search))
        tools.addWidget(button("全部重置", "ghost", self.reset_filters))
        tools.addSpacing(10)

        self.kind_group = QButtonGroup(self)
        self.kind_group.setExclusive(True)
        self.kind_buttons: dict[str, QPushButton] = {}
        for k, text in (("", "全部"), ("factory", "工厂"), ("dyson_sphere", "戴森球"), ("mecha", "机甲")):
            b = QPushButton(text)
            b.setProperty("filter", True)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(k == self.kind)
            b.setProperty("active", k == self.kind)
            b.clicked.connect(lambda checked=False, kk=k: self.set_kind(kk))
            self.kind_group.addButton(b)
            self.kind_buttons[k] = b
            tools.addWidget(b)
        tools.addStretch(1)

        tools.addWidget(lbl("排序", "muted"))
        self.sort_combo = QComboBox()
        for text, data in (("综合", "composite"), ("评分", "rating"),
                           ("使用数", "uses"), ("最新", "new")):
            self.sort_combo.addItem(text, data)
        self.sort_combo.setToolTip("综合 = 口碑 70% + 使用量 30%（临时权重）；评分用贝叶斯平均，人少往 3 分靠")
        self.sort_combo.currentIndexChanged.connect(self.on_sort)
        tools.addWidget(self.sort_combo)
        v.addLayout(tools)

        # 筛选：大分类（原文件夹一层，按 A→Z）+ 游戏版本
        filters = QHBoxLayout()
        filters.setSpacing(8)
        filters.addWidget(lbl("分类", "muted"))
        self.cat_combo = QComboBox()
        self.cat_combo.setMinimumWidth(190)
        self.cat_combo.setMaximumWidth(300)
        self.cat_combo.currentIndexChanged.connect(self.on_category)
        filters.addWidget(self.cat_combo)
        filters.addWidget(lbl("版本", "muted"))
        self.ver_combo = QComboBox()
        self.ver_combo.setMinimumWidth(110)
        self.ver_combo.currentIndexChanged.connect(self.on_version)
        filters.addWidget(self.ver_combo)
        filters.addWidget(lbl("产物", "muted"))
        self.product_combo = ProductChoiceButton(
            self.w, "", allow_all=True, allow_unknown=True,
            placeholder="全部产物", on_change=self.on_product, parent=self)
        self.product_combo.setMinimumWidth(170)
        self.product_combo.setMaximumWidth(260)
        filters.addWidget(self.product_combo)
        filters.addStretch(1)
        v.addLayout(filters)

        # 标签页（像蛋神助手的自定义筛选页）：有增产剂 / 有密铺…
        views_row = QVBoxLayout()
        views_row.setSpacing(6)
        views_head = QHBoxLayout()
        views_head.addWidget(lbl("标签", "muted"))
        views_head.addStretch(1)
        views_row.addLayout(views_head)
        self.view_host = QWidget()
        self.view_buttons_layout = QGridLayout(self.view_host)
        self.view_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self.view_buttons_layout.setSpacing(5)
        views_row.addWidget(self.view_host)
        v.addLayout(views_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        v.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        self.prev_btn = button("← 上一页", "ghost", self.prev_page)
        self.page_lbl = lbl("", "muted")
        self.next_btn = button("下一页 →", "ghost", self.next_page)
        bottom.addWidget(self.prev_btn)
        bottom.addWidget(self.page_lbl)
        bottom.addWidget(self.next_btn)
        bottom.addStretch(1)
        v.addLayout(bottom)

    # ----- actions

    def on_search(self) -> None:
        self.q = self.search.text().strip()
        self.page = 1
        self.refresh()

    def _on_search_text(self, text: str) -> None:
        # 点小叉或把字删空：立刻回到“搜索框为空”的列表
        if not text.strip() and self.q:
            self.q = ""
            self.page = 1
            self.refresh()

    def reset_filters(self) -> None:
        self.sort = "composite"
        self.sort_combo.blockSignals(True)
        idx = self.sort_combo.findData(self.sort)
        if idx >= 0:
            self.sort_combo.setCurrentIndex(idx)
        self.sort_combo.blockSignals(False)
        self.apply_view(None)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        for kk, b in self.kind_buttons.items():
            b.setProperty("active", kk == kind)
            b.style().unpolish(b)
            b.style().polish(b)
        self.page = 1
        self.refresh()

    def on_sort(self, _index: int) -> None:
        self.sort = self.sort_combo.currentData() or "composite"
        self.page = 1
        self.refresh()

    def on_category(self, _index: int = 0) -> None:
        self.category_top = self.cat_combo.currentData() or ""
        self.page = 1
        self.refresh()

    def on_version(self, _index: int = 0) -> None:
        self.version_family = self.ver_combo.currentData() or ""
        self.page = 1
        self.refresh()

    def on_product(self) -> None:
        self.product = self.product_combo.value or ""
        self.page = 1
        self.refresh()

    def prev_page(self) -> None:
        if self.page > 1:
            self.page -= 1
            self.refresh()

    def next_page(self) -> None:
        if self.page < self.total_pages:
            self.page += 1
            self.refresh()

    # ----- refresh

    def refresh(self) -> None:
        try:
            fq = urllib.parse.urlencode({"kind": self.kind, "q": self.q})
            facets = self.w.api.get("/api/facets?" + fq)
        except ApiError:
            facets = None
        self._fill_facet_combos(facets or {})
        try:
            self.views = self.w.api.get("/api/tag-views")["views"]
        except ApiError:
            self.views = []
        self._fill_view_buttons(self.views)
        self._fill_product_combo((facets or {}).get("products") or [])
        cat_arg = self.category_top
        try:
            data = self.w.api.list_blueprints(
                q=self.q, kind=self.kind, sort=self.sort,
                category_path=cat_arg, version_family=self.version_family,
                tag=self.tag, without_tag=self.without_tag, product=self.product,
                page=self.page, page_size=15)
        except ApiError as exc:
            self.show_message(f"蓝图列表加载失败：{exc.message}")
            return
        self.total_pages = max(1, (data["total"] + data["page_size"] - 1) // data["page_size"])
        if self.page > self.total_pages:
            self.page = self.total_pages
            try:
                data = self.w.api.list_blueprints(
                    q=self.q, kind=self.kind, sort=self.sort,
                    category_path=cat_arg, version_family=self.version_family,
                    tag=self.tag, without_tag=self.without_tag, product=self.product,
                    page=self.page, page_size=15)
            except ApiError:
                pass
        st = data.get("stats") or {}
        self.stats_lbl.setText(
            f"<span style='color:#e6eefb'>{st.get('blueprints', 0)}</span> 张蓝图 · "
            f"<span style='color:#e6eefb'>{st.get('users', 0)}</span> 位成员 · "
            f"<span style='color:#e6eefb'>{st.get('subscriptions', 0)}</span> 份订阅 · "
            f"<span style='color:#e6eefb'>{st.get('uses', 0)}</span> 次使用")
        self.page_lbl.setText(f"第 {self.page} / {self.total_pages} 页 · 共 {data['total']} 张")
        self.prev_btn.setEnabled(self.page > 1)
        self.next_btn.setEnabled(self.page < self.total_pages)
        self.stats_lbl.setTextFormat(Qt.RichText)

        if self.search.text().strip() != self.q:
            self.search.setText(self.q)

        items = data.get("items") or []
        host = QWidget()
        if not items:
            empty = QVBoxLayout(host)
            empty.setContentsMargins(0, 60, 0, 0)
            t = lbl("这里还没有蓝图", "h2")
            t.setAlignment(Qt.AlignCenter)
            empty.addWidget(t)
            sub = lbl("换个关键词或分类看看；有上传资格的话，点左边「投稿」发第一张。", "muted")
            sub.setAlignment(Qt.AlignCenter)
            empty.addWidget(sub)
        else:
            grid = QGridLayout(host)
            grid.setContentsMargins(0, 4, 8, 4)
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(14)
            grid.setAlignment(Qt.AlignTop)
            cols = 3
            for i, bp in enumerate(items):
                c = BlueprintCard(bp)
                c.clicked.connect(self.w.open_detail)
                grid.addWidget(c, i // cols, i % cols)
            for i in range(cols):
                grid.setColumnStretch(i, 1)
        self.scroll.setWidget(host)

    def _fill_facet_combos(self, facets: dict) -> None:
        """把 /api/facets 的结果塞进三个下拉框；选中的值不在了就回「全部」。"""
        cats = facets.get("categories") or []
        names = {c["name"] for c in cats}
        if self.category_top not in names:
            self.category_top = ""
        self.cat_combo.blockSignals(True)
        self.cat_combo.clear()
        self.cat_combo.addItem("全部分类", "")
        for c in cats:
            self.cat_combo.addItem(f"{c['name']}（{c['count']}）", c["name"])
        idx = self.cat_combo.findData(self.category_top)
        self.cat_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.cat_combo.blockSignals(False)

        versions = facets.get("versions") or []
        vnames = {v["name"] for v in versions}
        if self.version_family not in vnames:
            self.version_family = ""
        self.ver_combo.blockSignals(True)
        self.ver_combo.clear()
        self.ver_combo.addItem("全部版本", "")
        for v in versions:
            self.ver_combo.addItem(f"{v['name']}（{v['count']}）", v["name"])
        idx = self.ver_combo.findData(self.version_family)
        self.ver_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.ver_combo.blockSignals(False)

    def _fill_product_combo(self, products: list[dict]) -> None:
        names = {x.get("name") for x in products}
        if self.product not in names:
            self.product = ""
        self.product_combo.set_value(self.product)

    def _fill_view_buttons(self, views: list[dict]) -> None:
        ids = {v.get("id") for v in views}
        if self.active_view_id not in ids:
            self.active_view_id = None
        while self.view_buttons_layout.count():
            it = self.view_buttons_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

        cols = 6
        seq = [("全部", None)] + [(v.get("name") or "未命名", v) for v in views]
        for j, (name, view) in enumerate(seq):
            b = QPushButton(name)
            b.setProperty("filter", True)
            b.setCheckable(True)
            b.setChecked((view is None and self.active_view_id is None)
                         or (view is not None and view.get("id") == self.active_view_id))
            b.setCursor(Qt.PointingHandCursor)
            b.setIcon(_tag_view_icon(name, (view or {}).get("criteria")))
            b.setIconSize(QSize(20, 20))
            b.clicked.connect(lambda checked=False, vv=view: self.apply_view(vv))
            self.view_buttons_layout.addWidget(b, j // cols, j % cols)
        for c in range(cols):
            self.view_buttons_layout.setColumnStretch(c, 1)

    def apply_view(self, view: dict | None) -> None:
        """点标签页：套用预设条件。view=None = 清空所有筛选。"""
        self.product = ""
        if view is None:
            self.q = ""
            self.kind = ""
            self.category_top = ""
            self.version_family = ""
            self.tag = ""
            self.without_tag = ""
            self.active_view_id = None
        else:
            c = view.get("criteria") or {}
            self.q = c.get("q", "") or ""
            self.kind = c.get("kind", "") or ""
            self.category_top = c.get("category_top", "") or ""
            self.version_family = c.get("version_family", "") or ""
            self.tag = c.get("tag", "") or ""
            self.without_tag = c.get("without_tag", "") or ""
            self.active_view_id = view.get("id")
        for kk, b in self.kind_buttons.items():
            b.setChecked(kk == self.kind)
            b.setProperty("active", kk == self.kind)
            b.style().unpolish(b)
            b.style().polish(b)
        self.page = 1
        self.refresh()

    def open_view_manager(self) -> None:
        if not permissions.is_admin(self.w.user):
            QMessageBox.information(self, "标签管理", "标签页（筛选预设）只有管理员能改。")
            return
        dlg = TagViewsDialog(self, self.w, self.views)
        if dlg.exec() == QDialog.Accepted:
            self.active_view_id = None
            self.refresh()

    def show_message(self, text: str) -> None:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 60, 0, 0)
        lab = lbl(text, "muted")
        lab.setAlignment(Qt.AlignCenter)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.scroll.setWidget(host)


class TagViewsDialog(QDialog):
    """标签页管理：像蛋神助手的“标签管理”，自己编辑筛选条件。"""

    HEADERS = ["名称", "图标", "类型", "分类", "版本", "标签", "排除标签", "关键词"]

    def __init__(self, parent, window, views: list[dict]):
        super().__init__(parent)
        self.w = window
        self.setWindowTitle("标签页管理")
        self.resize(1020, 520)
        v = QVBoxLayout(self)
        v.addWidget(lbl("这些就是广场上的标签页（筛选预设）。想加「有增产剂 / 有密铺…」自己编条件；"
                        "图标填一个 emoji（🧪🛒🧱…），不填就自动配。类型留空=全部。"
                        "分类写文件里的一级分类，如 D-糖；版本写 0.10.x。", "muted", wrap=True))
        self.table = QTableWidget(len(views), len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        for c in range(3, len(self.HEADERS)):
            self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.Stretch)
        for i, view in enumerate(views):
            self._set_row(i, view)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(button("加一页", "ghost", self._add_row))
        row.addWidget(button("删选中页", "danger", self._del_row))
        row.addStretch(1)
        row.addWidget(button("取消", "ghost", self.reject))
        row.addWidget(button("保存标签页", "primary", self._save))
        v.addLayout(row)

    def _set_row(self, i: int, view: dict | None) -> None:
        view = view or {}
        c = view.get("criteria") or {}
        self.table.setItem(i, 0, QTableWidgetItem(view.get("name") or "新标签"))
        self.table.setItem(i, 1, QTableWidgetItem(c.get("icon", "")))
        cb = QComboBox()
        for text, data in (("全部", ""), ("工厂", "factory"), ("戴森球", "dyson_sphere"), ("机甲", "mecha")):
            cb.addItem(text, data)
        cb.setCurrentIndex(max(0, cb.findData(c.get("kind", ""))))
        self.table.setCellWidget(i, 2, cb)
        for col, key in ((3, "category_top"), (4, "version_family"), (5, "tag"),
                         (6, "without_tag"), (7, "q")):
            self.table.setItem(i, col, QTableWidgetItem(c.get(key, "")))
        # 记住 id 在 0 列的 UserRole
        self.table.item(i, 0).setData(Qt.UserRole, view.get("id"))

    def _add_row(self) -> None:
        i = self.table.rowCount()
        self.table.insertRow(i)
        self._set_row(i, {"name": "新标签", "criteria": {}})

    def _del_row(self) -> None:
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def _save(self) -> None:
        out = []
        for i in range(self.table.rowCount()):
            name_item = self.table.item(i, 0)
            if name_item is None:
                continue
            crit = {}
            icon = self.table.item(i, 1)
            if icon is not None and icon.text().strip():
                crit["icon"] = icon.text().strip()[:4]
            cb = self.table.cellWidget(i, 2)
            if cb is not None and cb.currentData():
                crit["kind"] = cb.currentData()
            for col, key in ((3, "category_top"), (4, "version_family"), (5, "tag"),
                             (6, "without_tag"), (7, "q")):
                it = self.table.item(i, col)
                if it is not None and it.text().strip():
                    crit[key] = it.text().strip()
            out.append({"id": name_item.data(Qt.UserRole),
                        "name": name_item.text().strip() or "未命名标签",
                        "criteria": crit})
        try:
            self.w.api.post("/api/admin/tag-views", {"views": out})
            self.accept()
        except ApiError as exc:
            QMessageBox.warning(self, "保存失败", exc.message)


def _product_icon(name: str) -> QIcon:
    fn = PRODUCT_ICON_FILES.get(name) or INPUT_EXTRA_ICONS.get(name)
    return QIcon(str(asset_path("product_icons/" + fn))) if fn else QIcon()


class ProductPickerDialog(QDialog):
    """DSQ 那种“打开框选图标”的产物选择器：图标网格 + 分组 + 搜索。"""

    def __init__(self, parent, window, current: str = "", *,
                 allow_all: bool = False, allow_unknown: bool = False,
                 title: str = "选择最终产物", mode: str = "output"):
        super().__init__(parent)
        self.w = window
        self.selected = current or ""
        self.setWindowTitle(title)
        self.resize(910, 720)
        v = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜物料名……" if mode == "input" else "搜产物名……")
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search)
        top.addStretch(1)
        if allow_all:
            top.addWidget(button("全部产物", "ghost", lambda: self._take("")))
        if allow_unknown:
            top.addWidget(button("未分类", "ghost", lambda: self._take("未分类")))
        v.addLayout(top)
        v.addWidget(lbl("点图标就选中。输入物料会比最终产物多出原矿、水、原油等原料。"
                        if mode == "input" else
                        "按 DSQ 官方产物分区：产品 / 消耗品 / 组件 / 建筑。点图标就选中。", "muted"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        host = QWidget()
        body = QVBoxLayout(host)
        body.setContentsMargins(0, 4, 8, 8)
        body.setSpacing(4)
        self.groups = []
        cell_style = ("QToolButton { background:#0b2029; border:1px solid #1c3642;"
                      " border-radius:8px; padding:3px; color:#dcebe7; font-size:11px; }"
                      " QToolButton:hover { border-color:#74d8c7; background:#102c35; }")
        groups = INPUT_GROUPS if mode == "input" else PRODUCT_GROUPS
        for grp in (INPUT_GROUP_ORDER if mode == "input" else GROUP_ORDER):
            names = groups.get(grp, [])
            if not names:
                continue
            head = lbl(f"{grp}（{len(names)}）", "h3")
            body.addWidget(head)
            grid = QGridLayout()
            grid.setSpacing(6)
            btns = []
            for i, name in enumerate(names):
                b = QToolButton()
                b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
                b.setText(name)
                b.setIcon(_product_icon(name))
                b.setIconSize(QSize(42, 42))
                b.setFixedSize(98, 82)
                b.setToolTip(name)
                b.setCursor(Qt.PointingHandCursor)
                b.setStyleSheet(cell_style)
                b.clicked.connect(lambda checked=False, nn=name: self._take(nn))
                grid.addWidget(b, i // 8, i % 8)
                btns.append((name, b))
            body.addLayout(grid)
            self.groups.append((grp, names, head, btns))
        body.addStretch(1)
        self.scroll.setWidget(host)
        v.addWidget(self.scroll, 1)
        self.search.textChanged.connect(self._filter)

    def _filter(self, text: str) -> None:
        q = (text or "").strip().lower()
        for grp, names, head, btns in self.groups:
            any_vis = False
            for name, b in btns:
                vis = (not q) or (q in name.lower()) or (q in grp.lower())
                b.setVisible(vis)
                any_vis = any_vis or vis
            head.setVisible(any_vis)

    def _take(self, name: str) -> None:
        self.selected = name
        self.accept()


class ProductChoiceButton(QPushButton):
    """显示当前产物（带图标）的按钮，点了弹 ProductPickerDialog。"""

    def __init__(self, window, value: str = "", *, allow_all: bool = False,
                 allow_unknown: bool = False, placeholder: str = "选择最终产物…",
                 on_change=None, parent=None, mode: str = "output"):
        super().__init__(parent)
        self.w = window
        self.value = value or ""
        self.allow_all = allow_all
        self.allow_unknown = allow_unknown
        self.placeholder = placeholder
        self.mode = mode
        self.on_change = on_change
        self.clicked.connect(self._pick)
        self._render()

    def set_value(self, value: str) -> None:
        self.value = value or ""
        self._render()

    def _render(self) -> None:
        if self.value:
            self.setIcon(_product_icon(self.value))
            self.setIconSize(QSize(24, 24))
            self.setText(self.value)
        else:
            self.setIcon(QIcon())
            self.setText("全部产物" if self.allow_all else self.placeholder)

    def _pick(self) -> None:
        dlg = ProductPickerDialog(self, self.w, self.value, allow_all=self.allow_all,
                                  allow_unknown=self.allow_unknown,
                                  title="按产物筛选" if self.allow_all else
                                  ("选择输入物料" if self.mode == "input" else "选择最终产物"),
                                  mode=self.mode)
        if dlg.exec() == QDialog.Accepted:
            self.value = dlg.selected
            self._render()
            if self.on_change:
                self.on_change()


# --------------------------------------------------------------------------- #
# 蓝图详情
# --------------------------------------------------------------------------- #

class DetailPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.bp_id: int | None = None
        self._egg_fx = False

        v = QVBoxLayout(self)
        v.setContentsMargins(28, 16, 28, 16)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(link_button("← 返回蓝图广场", lambda: self.w.show_page("catalog")))
        top.addStretch(1)
        v.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        v.addWidget(self.scroll, 1)

    def load(self, bp_id: int) -> None:
        self.bp_id = int(bp_id)
        self.refresh()

    # ----- 小工具

    @staticmethod
    def _meta_box(k: str, v: str) -> QFrame:
        f = QFrame()
        f.setProperty("card", True)
        lay = QVBoxLayout(f)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        a = QLabel(k)
        a.setStyleSheet("font-size: 11px; color: #8194b3;")
        b = QLabel(v)
        b.setStyleSheet("font-size: 13px; font-weight: 600;")
        b.setWordWrap(True)
        lay.addWidget(a)
        lay.addWidget(b)
        return f

    def _rate(self, stars: int) -> None:
        if not self.w.ensure_login():
            return
        try:
            self.w.api.post(f"/api/blueprints/{self.bp_id}/rating", {"stars": stars})
            if stars == 0:
                self._egg_fx = True
                self.w.statusBar().showMessage("给了 0 星——流汗黄豆", 3000)
            else:
                self.w.statusBar().showMessage(f"给了 {stars} 星", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "打不了分", exc.message)

    def _clear_rating(self) -> None:
        try:
            self.w.api.delete(f"/api/blueprints/{self.bp_id}/rating")
            self.w.statusBar().showMessage("已取消评分，回到没打分的状态", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "取消不了", exc.message)

    def _report(self) -> None:
        if not self.w.ensure_login():
            return
        reasons = ["内容有错误 / bug", "分类 / 版本不对", "盗用 / 冒充作者", "违规内容", "其他"]
        title = "举报与反馈"
        if int((self.w.user or {}).get("level") or 5) == 3:
            title = "举报与反馈（风纪委员 · 最高级举报，会排在管理端最上面）"
        reason, ok = QInputDialog.getItem(self, title, "举报理由：", reasons, 0, False)
        if not ok:
            return
        detail, ok = QInputDialog.getText(self, title, "补充说明（可不填）：")
        if not ok:
            return
        try:
            self.w.api.post("/api/reports", {
                "blueprint_id": self.bp_id, "reason": reason, "detail": detail})
            QMessageBox.information(self, "举报提交了",
                                    "管理员会在管理端的「举报」里看到。风纪委员的举报排最前面。")
        except ApiError as exc:
            QMessageBox.warning(self, "举报不了", exc.message)

    def _paint_stars(self, n: int) -> None:
        for i, sb in enumerate(getattr(self, "_star_buttons", []), 1):
            sb.setProperty("on", i <= n)
            sb.style().unpolish(sb)
            sb.style().polish(sb)

    def eventFilter(self, obj, event):  # noqa: N802
        try:
            if obj in getattr(self, "_star_buttons", []):
                if event.type() == QEvent.Enter:
                    self._paint_stars(self._star_buttons.index(obj) + 1)
                elif event.type() == QEvent.Leave:
                    self._paint_stars(int(getattr(self, "_my_rating", 0) or 0))
        except Exception:
            pass
        return super().eventFilter(obj, event)

    def _egg_animation(self) -> None:
        btn = getattr(self, "_egg_btn", None)
        if btn is None:
            return
        try:
            geo = btn.geometry()
            anim = QPropertyAnimation(btn, b"geometry", self)
            anim.setDuration(520)
            anim.setKeyValueAt(0.0, geo)
            anim.setKeyValueAt(0.3, geo.translated(0, -14))
            anim.setKeyValueAt(0.55, geo.translated(0, 4))
            anim.setKeyValueAt(0.8, geo.translated(0, -5))
            anim.setKeyValueAt(1.0, geo)
            anim.setEasingCurve(QEasingCurve.OutBounce)
            anim.start(QPropertyAnimation.DeleteWhenStopped)
        except Exception:
            pass

    def refresh(self) -> None:
        if self.bp_id is None:
            return
        try:
            bp = self.w.api.blueprint(self.bp_id)
        except ApiError as exc:
            QMessageBox.warning(self, "打不开这张蓝图", exc.message)
            self.w.show_page("catalog")
            return
        local = None
        try:
            local = self.w.api.get("/api/local/status")
        except ApiError:
            pass

        kind = bp.get("kind") or "factory"
        me = self.w.user or {}
        is_owner = bool(me and (
            me.get("id") == bp.get("uploader_id") or me.get("id") == bp.get("author_id")
            or (me.get("display_name") and me.get("display_name") in (bp.get("author_name") or ""))))
        host = QWidget()
        root = QHBoxLayout(host)
        root.setContentsMargins(0, 0, 8, 8)
        root.setSpacing(16)

        # ---------------- 左边：主体

        left = QVBoxLayout()
        left.setSpacing(14)

        main = QFrame()
        main.setProperty("card", True)
        ml = QVBoxLayout(main)
        ml.setContentsMargins(22, 18, 22, 18)
        ml.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(chip(kind))
        if bp.get("status") == "hidden":
            hh = QLabel("已下架")
            hh.setStyleSheet("color:#ff9b9b;border:1px solid rgba(255,120,120,.4);border-radius:9px;padding:1px 8px;font-size:11px;")
            head.addWidget(hh)
        head.addStretch(1)
        ml.addLayout(head)

        title = QLabel(bp.get("title") or "未命名蓝图")
        title.setStyleSheet("font-size: 25px; font-weight: 700;")
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ml.addWidget(title)
        if is_owner:
            erow = QHBoxLayout()
            erow.addWidget(lbl("这是你的投稿，可直接改：", "muted"))
            erow.addWidget(button("编辑信息 / 标签 / 产物 / 产量 / 价格…", "ghost",
                                  lambda: self.w.me_page._edit_my_bp(bp, after=self.refresh)))
            erow.addWidget(button("换预览图…", "ghost",
                                  lambda: self.w.me_page._set_preview_image(bp, after=self.refresh)))
            erow.addWidget(button("重新上传新版…", "ghost",
                                  lambda: self.w.submit_page.start_blueprint_version(bp)))
            erow.addStretch(1)
            ml.addLayout(erow)

        author_html = sponsor_name_html(bp.get("author_name") or "佚名",
                                    bool(bp.get("author_sponsor_active")))
        by = f"作者 <b style='color:#e6eefb'>{author_html}</b> · 上传于 {fmt_date(bp.get('created_at'))}"
        if me.get("id") == bp.get("uploader_id"):
            by += " · 你上传的"
        bylab = QLabel(by)
        bylab.setTextFormat(Qt.RichText)
        bylab.setStyleSheet("color:#8194b3;font-size:12px;")
        ml.addWidget(bylab)
        byrow = QHBoxLayout()
        if bp.get("author_id"):
            byrow.addWidget(link_button("查看作者主页",
                                        lambda i=int(bp["author_id"]): self.w.open_profile(i)))
        byrow.addWidget(lbl(f"使用这张蓝图：{bp.get('price', 1)} 积分（作者免费）", "muted"))
        if bp.get("latest_version_id"):
            byrow.addWidget(link_button("作者上传了新版本 →",
                                        lambda i=int(bp["latest_version_id"]): self.w.open_detail(i)))
        byrow.addStretch(1)
        ml.addLayout(byrow)

        pv = str(bp.get("preview") or "")
        pm = QPixmap()
        loaded = False
        if pv.startswith("data:image/") and ";base64," in pv:
            try:
                loaded = pm.loadFromData(QByteArray(base64.b64decode(pv.split(",", 1)[1]))) and not pm.isNull()
            except Exception:
                loaded = False
        if not loaded:
            fallback = {"factory": "factory.png", "dyson_sphere": "dyson_sphere.png",
                        "mecha": "mecha.png"}.get(kind, "factory.png")
            loaded = pm.load(str(asset_path("defaults/" + fallback))) and not pm.isNull()
        if loaded:
            pic = QLabel()
            pic.setPixmap(pm.scaledToWidth(520, Qt.SmoothTransformation))
            pic.setStyleSheet("border-radius: 10px;")
            ml.addWidget(pic)

        desc = QLabel((bp.get("description") or "作者没写说明。").strip())
        desc.setWordWrap(True)
        desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        desc.setStyleSheet("color:#b7c6dd;font-size:13px;")
        ml.addWidget(desc)

        entries: list[tuple[str, str]] = []
        nonman = "非制造型蓝图" in (bp.get("tags_list") or [])
        if kind == "factory":
            entries = [
                ("建筑数", f"{bp.get('buildings', 0)} 座"),
                ("占地", bp.get("bounds") or "—"),
                ("分类", (bp.get("category_path") or "—").replace("/", " › ")),
                ("游戏版本", bp.get("game_version") or "—"),
                ("数据版本", f"v{bp.get('data_version', 0)}"),
                ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("指纹", (bp.get("fingerprint") or "")[:16] + "…"),
            ]
        elif kind == "dyson_sphere":
            entries = [
                ("类型", "戴森球蓝图"), ("分类", (bp.get("category_path") or "—").replace("/", " › ")),
                ("游戏版本", bp.get("game_version") or "—"),
                ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("指纹", (bp.get("fingerprint") or "")[:16] + "…"),
            ]
        else:
            entries = [
                ("类型", "机甲外观"), ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("分类", (bp.get("category_path") or "—").replace("/", " › ")),
                ("指纹", (bp.get("fingerprint") or "")[:16] + "…"),
            ]
        entries.append(("使用积分", f"{bp.get('price', 1)} 分"))
        if kind == "factory" and nonman:
            entries.append(("类型", "非制造型蓝图（无输入 / 产出）"))
        if kind == "factory" and not nonman:
            pref = self.w.unit_pref
            for it in bp.get("inputs") or []:
                entries.append((f"输入 · {it.get('product') or '?'}",
                                rate_text(it.get("per_minute") or 0, pref) if it.get("per_minute") else "—"))
            for it in bp.get("outputs") or []:
                entries.append((f"产出 · {it.get('product') or '?'}",
                                rate_text(it.get("per_minute") or 0, pref) if it.get("per_minute") else "—"))
        if bp.get("original_author"):
            entries.append(("原署名", bp.get("original_author")))

        if kind == "factory" and not nonman:
            urow = QHBoxLayout()
            urow.addWidget(lbl("产量显示单位", "muted"))
            for code, text in (("min", "每分钟"), ("sec", "每秒")):
                ub = QPushButton(text)
                ub.setProperty("filter", True)
                ub.setCheckable(True)
                ub.setChecked(self.w.unit_pref == code)
                ub.setCursor(Qt.PointingHandCursor)
                ub.clicked.connect(lambda checked=False, cc=code: self._set_unit_pref(cc))
                urow.addWidget(ub)
            urow.addStretch(1)
            ml.addLayout(urow)

        grid = QGridLayout()
        grid.setSpacing(8)
        for i, (k, v) in enumerate(entries):
            grid.addWidget(self._meta_box(k, v), i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        ml.addLayout(grid)

        tags = bp.get("tags_list") or []
        if kind == "factory" and tags:
            tl = QVBoxLayout()
            tl.addWidget(lbl("标签（点一下 = 搜索这个标签）", "muted"))
            tgrid = QGridLayout()
            for i, t in enumerate(tags):
                tb = QPushButton(t)
                tb.setProperty("filter", True)
                tb.setCursor(Qt.PointingHandCursor)
                tb.setIcon(_tag_view_icon(t))
                tb.setIconSize(QSize(18, 18))
                tb.setToolTip("按「" + t + "」筛选")
                tb.clicked.connect(lambda checked=False, tt=t: self.w.show_tag(tt))
                tgrid.addWidget(tb, i // 4, i % 4)
            tl.addLayout(tgrid)
            ml.addLayout(tl)

        ml.addSpacing(4)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        sub_txt = "✓ 已订阅（点击取消）" if bp.get("subscribed") else "订阅这张蓝图"
        sub_btn = button(sub_txt, "ghost" if bp.get("subscribed") else "primary", self._toggle_subscribe)
        actions.addWidget(sub_btn)
        actions.addWidget(button("另存为…", "ghost", self._save_as))
        if kind != "mecha":
            actions.addWidget(button("复制蓝图码", "ghost", self._copy_code))
        if kind == "dyson_sphere" and local and local.get("enabled"):
            actions.addWidget(button("在游戏里应用", "gold", self._apply_dyson))
        actions.addWidget(button("举报与反馈", "danger", self._report))
        actions.addStretch(1)
        ml.addLayout(actions)
        left.addWidget(main)

        how = QFrame()
        how.setProperty("card", True)
        hl = QVBoxLayout(how)
        hl.setContentsMargins(22, 16, 22, 16)
        hl.addWidget(lbl("怎么装进游戏", "h2"))
        help_lab = QLabel(KIND_HELP.get(kind, KIND_HELP["factory"]))
        help_lab.setWordWrap(True)
        help_lab.setStyleSheet("color:#a9bcd6;font-size:13px;")
        hl.addWidget(help_lab)
        left.addWidget(how)
        left.addStretch(1)

        # ---------------- 右边：评分 + 本机

        right = QVBoxLayout()
        right.setSpacing(14)

        rate_card = QFrame()
        rate_card.setProperty("card", True)
        rc = QVBoxLayout(rate_card)
        rc.setContentsMargins(18, 16, 18, 16)
        rc.setSpacing(6)
        rc.addWidget(lbl("给它打个分", "h2"))
        stars_row = QHBoxLayout()
        stars_row.setSpacing(0)
        my = int(bp.get("my_rating") or 0)
        my_rated = bool(bp.get("my_rated"))
        self._my_rating = my
        self._star_buttons = []
        self._egg_btn = QPushButton()
        self._egg_btn.setProperty("sweat", True)
        self._egg_btn.setIcon(QIcon(make_sweat_bean_pixmap(30, bool(my_rated and my == 0))))
        self._egg_btn.setIconSize(QSize(30, 30))
        self._egg_btn.setFixedSize(36, 36)
        self._egg_btn.setCursor(Qt.PointingHandCursor)
        self._egg_btn.setToolTip("点这个流汗黄豆 = 0 星")
        self._egg_btn.clicked.connect(lambda: self._rate(0))
        stars_row.addWidget(self._egg_btn)
        for i in range(1, 6):
            sb = QPushButton("★")
            sb.setProperty("star", True)
            sb.setProperty("on", i <= my)
            sb.setCursor(Qt.PointingHandCursor)
            sb.setToolTip(f"{i} 星")
            sb.installEventFilter(self)
            sb.clicked.connect(lambda checked=False, ii=i: self._rate(ii))
            self._star_buttons.append(sb)
            stars_row.addWidget(sb)
        if my_rated:
            stars_row.addWidget(link_button("取消评分", self._clear_rating))
        stars_row.addStretch(1)
        rc.addLayout(stars_row)
        if me.get("id"):
            if my_rated:
                note = (f"你打了 {my} 星，再点可以改。" if my
                        else "你点了流汗黄豆（0 星）。再点星星可以改。")
            else:
                note = "点星星打分；鼠标划过去可以先预览。一人一票。"
        else:
            note = "登录以后才能打分。"
        rc.addWidget(lbl(note, "muted"))
        rc.addWidget(lbl("点左边流汗黄豆 = 打 0 星；再点星星可以改回来。", "muted"))
        avg = f"{float(bp.get('avg_rating')):.2f}" if bp.get("rating_count") else "—"
        rc.addWidget(lbl(f"平均 {avg} · {bp.get('rating_count', 0)} 人评 · 贝叶斯 {float(bp.get('bayes_rating') or 0):.2f}", "muted"))
        rc.addWidget(lbl("贝叶斯分：评的人少会往 3 分靠，免得一张五星就冲榜。", "muted", wrap=True))
        right.addWidget(rate_card)

        loc_card = QFrame()
        loc_card.setProperty("card", True)
        lc = QVBoxLayout(loc_card)
        lc.setContentsMargins(18, 16, 18, 16)
        lc.setSpacing(6)
        lc.addWidget(lbl("自动装进游戏", "h2"))
        if local and local.get("enabled"):
            path = QLabel(local["location"]["blueprint_dir"])
            path.setProperty("role", "path")
            path.setWordWrap(True)
            lc.addWidget(path)
            if kind == "factory":
                t = "工厂蓝图 → Blueprint\\订阅\\"
            elif kind == "dyson_sphere":
                t = "戴森球蓝图 → DysonBluePrint\\订阅\\"
            else:
                t = "机甲蓝图 → Customize\\Mecha\\"
            lc.addWidget(lbl(t, "muted", wrap=True))
            row = QHBoxLayout()
            row.addWidget(button("立即同步", "ghost", self._sync_now))
            row.addStretch(1)
            lc.addLayout(row)
        else:
            lc.addWidget(lbl("本机功能没开。", "muted", wrap=True))
        right.addWidget(loc_card)
        right.addStretch(1)

        leftw = QWidget()
        leftw.setLayout(left)
        leftw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        rightw = QWidget()
        rightw.setLayout(right)
        rightw.setFixedWidth(330)

        root.addWidget(leftw, 1)
        root.addWidget(rightw)

        self.scroll.setWidget(host)

        if self._egg_fx:
            self._egg_fx = False
            QTimer.singleShot(160, self._egg_animation)

    # ----- buttons

    def _set_unit_pref(self, pref: str) -> None:
        self.w.set_unit_pref(pref)
        self.refresh()

    def _toggle_subscribe(self) -> None:
        if not self.w.ensure_login():
            return
        try:
            r = self.w.api.post(f"/api/blueprints/{self.bp_id}/subscribe", {})
            subscribed = r["blueprint"].get("subscribed")
            if subscribed:
                self.w.statusBar().showMessage("已订阅，蓝图会自动同步到本机", 5000)
            else:
                removed = (r.get("sync") or {}).get("removed") or []
                if removed:
                    self.w.statusBar().showMessage("已取消订阅，已删除本机的订阅文件", 5000)
                else:
                    self.w.statusBar().showMessage("已取消订阅（本机没有对应的订阅文件）", 5000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "订阅失败", exc.message)

    def _save_as(self) -> None:
        try:
            bp = self.w.api.blueprint(self.bp_id)
        except ApiError as exc:
            QMessageBox.warning(self, "出错了", exc.message)
            return
        ext = ".mecha" if bp.get("kind") == "mecha" else ".txt"
        name = f"{bp.get('author_name') or '佚名'} - {bp.get('title') or '蓝图'}{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "另存蓝图文件", name,
                                              f"蓝图文件 (*{ext});;所有文件 (*)")
        if not path:
            return
        try:
            data = self.w.api.get_raw(f"/api/blueprints/{self.bp_id}/download")
            Path(path).write_bytes(data)
            self.w.statusBar().showMessage("已保存：" + path, 5000)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def _copy_code(self) -> None:
        try:
            data = self.w.api.get_raw(f"/api/blueprints/{self.bp_id}/download")
            QGuiApplication.clipboard().setText(data.decode("utf-8", "replace"))
            self.w.statusBar().showMessage("蓝图码已复制，进游戏 Ctrl+V", 5000)
        except ApiError as exc:
            QMessageBox.warning(self, "复制失败", exc.message)

    def _apply_dyson(self) -> None:
        """在游戏里一键应用：首次提示装 BepInEx 插件；然后写请求、等插件回话。"""
        try:
            bp = self.w.api.blueprint(self.bp_id)
            local = self.w.api.get("/api/local/status")
        except ApiError as exc:
            QMessageBox.warning(self, "出错了", exc.message)
            return
        loc = local.get("location") or {}
        game_dir = loc.get("game_dir") or loc.get("game_detected") or ""
        if not game_dir:
            QMessageBox.warning(self, "找不到游戏目录", "先到「我的 → 本机」把游戏目录填上。")
            return

        if not dysonmod.is_plugin_installed(game_dir):
            ans = QMessageBox.question(
                self, "还没装一键应用插件",
                "游戏里还没装 DSPM 的戴森球一键应用插件（BepInEx 插件）。\n"
                "点「是」装到游戏的 BepInEx\\plugins\\DSPMDysonApply，装完要重启游戏才生效。",
                QMessageBox.Yes | QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            try:
                dsts = dysonmod.install_plugin(game_dir)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "插件装不上", str(exc))
                return
            QMessageBox.information(
                self, "插件装好了",
                "装到了：\n" + "\n".join(str(x) for x in dsts) +
                "\n\n重启游戏后生效。重启后回来再点「在游戏里应用」。")
            return

        try:
            code = self.w.api.get_raw(f"/api/blueprints/{self.bp_id}/download").decode("utf-8-sig")
        except ApiError as exc:
            QMessageBox.warning(self, "读蓝图码失败", exc.message)
            return
        try:
            ts = dysonmod.write_apply_request(code, bp.get("title") or "")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "发不出去", str(exc))
            return
        self.w.statusBar().showMessage("已把蓝图发给游戏，等它回话…", 5000)
        dlg = ApplyWaitDialog(self, ts, bp.get("title") or "",
                              bool(local.get("game_running")))
        dlg.exec()
        self.refresh()

    def _sync_now(self) -> None:
        if not self.w.ensure_login():
            return
        try:
            rep = self.w.api.post("/api/local/sync", {})
            msg = (f"新装 {len(rep.get('installed', []))} 张，已有 {rep.get('unchanged', 0)} 张，"
                   f"订阅共 {rep.get('total', 0)} 张。")
            if rep.get("errors"):
                msg += f"\n有 {len(rep['errors'])} 个错误。"
            QMessageBox.information(self, "同步完成", msg)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "同步失败", exc.message)


class ApplyWaitDialog(QDialog):
    """等游戏插件回话：每 0.5 秒看一次状态文件。"""

    def __init__(self, parent, ts: str, title: str, game_running: bool):
        super().__init__(parent)
        self.ts = ts
        self.setWindowTitle("在游戏里应用戴森球蓝图")
        self.setModal(True)
        self.setMinimumWidth(500)

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(10)
        v.addWidget(lbl("在游戏里应用", "h1"))
        t = QLabel(f"已把《{title}》发给游戏…")
        t.setWordWrap(True)
        v.addWidget(t)

        self.msg = QLabel("等游戏接单…")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet("font-size:13px;color:#b7c6dd;")
        v.addWidget(self.msg)

        tips = []
        if not game_running:
            tips.append("没检测到游戏在运行：先开游戏、进存档，插件看到请求就会应用到当前星系的戴森球。")
        tips.append("优先用戴森球面板（按 Y）里选中的那颗球；没开面板就用你当前星系的戴森球。")
        tips.append("单层壳蓝图：按 Y 打开戴森球面板，点选目标层级（或先新建一层），插件会接着应用。")
        tips.append("等不下去了可以直接关掉这个窗口，不影响游戏。插件最多等 3 分钟。")
        tip = QLabel("\n".join("· " + x for x in tips))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8194b3;font-size:12px;")
        v.addWidget(tip)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("关闭", "ghost", self.accept))
        v.addLayout(row)

        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self._poll()

    def _poll(self) -> None:
        st = dysonmod.read_apply_status()
        if not st or str(st.get("ts")) != str(self.ts):
            return
        state = st.get("state") or ""
        msg = st.get("message") or ""
        if state == "ok":
            self.msg.setText("✓ " + msg)
            self.msg.setStyleSheet("font-size:14px;color:#7fe3a7;font-weight:600;")
            self.timer.stop()
        elif state == "error":
            self.msg.setText("✗ " + msg)
            self.msg.setStyleSheet("font-size:13px;color:#ff9b9b;")
            self.timer.stop()
        elif state == "waiting" and msg:
            self.msg.setText(msg)
            self.msg.setStyleSheet("font-size:13px;color:#ffc857;")


# --------------------------------------------------------------------------- #
# 投稿
# --------------------------------------------------------------------------- #

class SubmitPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self._new_version = None
        self._version_of = None
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 20)
        self.area.setSpacing(8)

    def start_new_version(self, report: dict) -> None:
        """从举报反馈点「上传新版」进来：上传成功后自动把这个举报标成「已上传新版本」。"""
        self._new_version = dict(report)
        self._version_of = None
        self.w.show_page("submit")

    def start_blueprint_version(self, bp: dict) -> None:
        """我的投稿→重新上传：传完挂成这张蓝图的新版本。"""
        self._version_of = dict(bp)
        self._new_version = None
        self.w.show_page("submit")

    def _set(self, widget: QWidget) -> None:
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    def refresh(self) -> None:
        u = self.w.user
        if not u:
            self._show_login()
        elif not (u.get("can_upload") or u.get("role") == "admin"):
            self._show_claim()
        else:
            self._show_form()

    # ----- 状态一：没登录

    def _show_login(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(lbl("投稿", "h1"))
        v.addStretch(1)
        box = QFrame()
        box.setProperty("card", True)
        b = QVBoxLayout(box)
        b.setContentsMargins(40, 40, 40, 40)
        b.setSpacing(8)
        t = lbl("投稿要先登录", "h2")
        t.setAlignment(Qt.AlignCenter)
        b.addWidget(t)
        s = lbl("普通用户注册就能订阅、打分；要上传蓝图，还得有管理员发的上传邀请码。", "muted", wrap=True)
        s.setAlignment(Qt.AlignCenter)
        b.addWidget(s)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("登录 / 注册", "primary", lambda: self.w.open_login()))
        row.addStretch(1)
        b.addLayout(row)
        v.addWidget(box)
        v.addStretch(1)
        self._set(w)

    # ----- 状态二：没上传资格

    def _show_claim(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(lbl("投稿", "h1"))
        v.addWidget(lbl("你现在是普通用户：能看、能订阅、能打分。要传蓝图，先填管理员发的上传邀请码。", "muted", wrap=True))
        v.addSpacing(8)

        box = QFrame()
        box.setProperty("card", True)
        b = QVBoxLayout(box)
        b.setContentsMargins(24, 20, 24, 20)
        b.setSpacing(8)
        b.addWidget(lbl("上传资格还没开", "h2"))
        b.addWidget(lbl("上传邀请码由管理员在「管理」页生成。一个码只能用一次，用完这个账号就是上传者了。",
                        "muted", wrap=True))
        row = QHBoxLayout()
        code = QLineEdit()
        code.setPlaceholderText("DSP-XXXX-XXXX")
        code.setMaximumWidth(260)
        row.addWidget(code)
        row.addWidget(button("激活上传资格", "gold", lambda: None))
        row.addStretch(1)
        b.addLayout(row)
        btn = row.itemAt(1).widget()

        def claim() -> None:
            try:
                r = self.w.api.post("/api/upload-invite", {"code": code.text().strip()})
                self.w.set_user(r["user"])
                self.w.statusBar().showMessage("上传资格开好了，可以投稿了", 5000)
                self.refresh()
            except ApiError as exc:
                QMessageBox.warning(self, "激活失败", exc.message)

        btn.clicked.connect(claim)
        code.returnPressed.connect(claim)
        v.addWidget(box)
        v.addStretch(1)
        self._set(w)

    # ----- 状态三：投稿表单

    def _show_form(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(lbl("投稿", "h1"))
        v.addWidget(lbl("选一个 .txt 或 .mecha，也可以直接贴蓝图码。校验不过、重复的会被挡下来。", "muted", wrap=True))

        box = QFrame()
        box.setProperty("card", True)
        f = QVBoxLayout(box)
        f.setContentsMargins(24, 18, 24, 18)
        f.setSpacing(7)

        row = QHBoxLayout()
        row.addWidget(lbl("蓝图类型", "muted"))
        kind_combo = QComboBox()
        for text, data in KIND_OPTIONS:
            kind_combo.addItem(text, data)
        kind_combo.setFixedWidth(170)
        row.addWidget(kind_combo)
        row.addSpacing(14)
        file_btn = button("选择文件…", "ghost")
        row.addWidget(file_btn)
        file_lbl = lbl("还没选文件", "muted")
        row.addWidget(file_lbl)
        row.addStretch(1)
        f.addLayout(row)

        hint = lbl("", "muted", wrap=True)
        f.addWidget(hint)
        drop = FileDropLabel("把蓝图文件拖到这里也行（.txt / .mecha），松手就算选中")
        f.addWidget(drop)

        text_edit = QPlainTextEdit()
        text_edit.setPlaceholderText("也可以直接把蓝图码贴在这里（BLUEPRINT:... 或 DYBP:...）")
        text_edit.setMinimumHeight(120)
        text_edit.setStyleSheet("font-family: Consolas, 'Cascadia Code'; font-size: 12px;")
        f.addWidget(text_edit)
        f.addWidget(lbl("标题", "muted"))
        title_edit = QLineEdit()
        title_edit.setPlaceholderText("不填就用蓝图里自带的名称 / 文件名")
        title_edit.setMaxLength(100)
        f.addWidget(title_edit)
        tv = QVBoxLayout()
        tag_label = lbl("标签（点图标选择；只在下面这些标签里选，不能手打）", "muted")
        tv.addWidget(tag_label)
        tag_picker = TagPicker(self.w)
        tv.addWidget(tag_picker)
        f.addLayout(tv)
        price_row = QHBoxLayout()
        price_row.addWidget(lbl("使用这张蓝图要多少积分", "muted"))
        price_spin = QSpinBox()
        maxp = int((self.w.user or {}).get("max_price") or 1)
        price_spin.setRange(0, max(1, maxp))
        price_spin.setValue(1)
        price_row.addWidget(price_spin)
        price_row.addWidget(lbl(
            f"地图作者 {self.w.level_name_of(self.w.user)} · "
            f"当前最高可设 {maxp} 积分（0 = 免费）", "muted"))
        price_row.addStretch(1)
        f.addLayout(price_row)
        prod_wrap = QWidget()
        prod_col = QVBoxLayout(prod_wrap)
        prod_col.setContentsMargins(0, 0, 0, 0)
        prod_col.setSpacing(6)
        nonman_cb = QCheckBox("非制造型蓝图（没有输入物料和产出）")
        prod_col.addWidget(nonman_cb)

        normal_box = QWidget()
        normal_col = QVBoxLayout(normal_box)
        normal_col.setContentsMargins(0, 0, 0, 0)
        normal_col.setSpacing(6)

        inputs_head = QHBoxLayout()
        inputs_head.addWidget(lbl("输入物料（工厂蓝图）", "muted"))
        add_input_btn = button("＋ 添加输入物料", "ghost")
        inputs_head.addWidget(add_input_btn)
        inputs_head.addStretch(1)
        normal_col.addLayout(inputs_head)
        inputs_host = QWidget()
        inputs_layout = QVBoxLayout(inputs_host)
        inputs_layout.setContentsMargins(0, 0, 0, 0)
        inputs_layout.setSpacing(4)
        normal_col.addWidget(inputs_host)

        outputs_head = QHBoxLayout()
        outputs_head.addWidget(lbl("产出物品（工厂蓝图）", "muted"))
        add_output_btn = button("＋ 添加产出物品", "ghost")
        outputs_head.addWidget(add_output_btn)
        outputs_head.addStretch(1)
        normal_col.addLayout(outputs_head)
        outputs_host = QWidget()
        outputs_layout = QVBoxLayout(outputs_host)
        outputs_layout.setContentsMargins(0, 0, 0, 0)
        outputs_layout.setSpacing(4)
        normal_col.addWidget(outputs_host)

        unit_row = QHBoxLayout()
        unit_row.addWidget(lbl("填写单位", "muted"))
        unit_combo = QComboBox()
        unit_combo.addItem("每分钟", "min")
        unit_combo.addItem("每秒", "sec")
        unit_combo.setCurrentIndex(1 if self.w.unit_pref == "sec" else 0)
        unit_row.addWidget(unit_combo)
        unit_row.addWidget(lbl("（输入和输出一起换；保存时统一换算）", "muted"))
        unit_row.addStretch(1)
        normal_col.addLayout(unit_row)
        prod_col.addWidget(normal_box)
        f.addWidget(prod_wrap)
        f.addWidget(lbl("说明", "muted"))
        desc_edit = QPlainTextEdit()
        desc_edit.setPlaceholderText("这是干什么用的、怎么摆、有什么要注意的。")
        desc_edit.setMaximumHeight(80)
        f.addWidget(desc_edit)

        bottom = QHBoxLayout()
        submit_btn = button("发布蓝图", "primary")
        bottom.addWidget(submit_btn)
        bottom.addWidget(lbl("第一个传这张图的人算作者。", "muted"))
        bottom.addStretch(1)
        f.addLayout(bottom)

        v.addWidget(box)
        v.addStretch(1)

        state = {"kind": "factory", "bytes": None, "name": ""}
        unit_state = {"unit": unit_combo.currentData() or "min"}
        input_rows: list[dict] = []
        output_rows: list[dict] = []
        filter_map = {"factory": "工厂蓝图 (*.txt);;所有文件 (*)",
                      "dyson_sphere": "戴森球蓝图 (*.txt);;所有文件 (*)",
                      "mecha": "机甲蓝图 (*.mecha);;所有文件 (*)"}

        def add_input_row(product: str = "", per_minute: float = 0.0) -> None:
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            pick = ProductChoiceButton(self.w, product, placeholder="选择输入物品…", mode="input")
            pick.setMinimumWidth(170)
            pick.setMaximumWidth(230)
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(0, 1000000000)
            spin.setSingleStep(1)
            spin.setValue(rate_display_value(per_minute, unit_state["unit"]))
            spin.setSuffix(" /秒" if unit_state["unit"] == "sec" else " /分")
            rm = button("删掉", "ghost")
            def remove_this() -> None:
                input_rows[:] = [x for x in input_rows if x["widget"] is not row]
                row.setParent(None)
                row.deleteLater()
            rm.clicked.connect(remove_this)
            hl.addWidget(pick)
            hl.addWidget(spin)
            hl.addWidget(rm)
            hl.addStretch(1)
            inputs_layout.addWidget(row)
            input_rows.append({"widget": row, "combo": pick, "spin": spin})

        def add_output_row(product: str = "", per_minute: float = 0.0) -> None:
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            pick = ProductChoiceButton(self.w, product, placeholder="选择产出物品…")
            pick.setMinimumWidth(170)
            pick.setMaximumWidth(260)
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setRange(0, 1000000000)
            spin.setSingleStep(1)
            spin.setValue(rate_display_value(per_minute, unit_state["unit"]))
            spin.setSuffix(" /秒" if unit_state["unit"] == "sec" else " /分")
            rm = button("删掉", "ghost")
            def remove_this() -> None:
                output_rows[:] = [x for x in output_rows if x["widget"] is not row]
                row.setParent(None)
                row.deleteLater()
            rm.clicked.connect(remove_this)
            hl.addWidget(pick)
            hl.addWidget(spin)
            hl.addWidget(rm)
            hl.addStretch(1)
            outputs_layout.addWidget(row)
            output_rows.append({"widget": row, "combo": pick, "spin": spin})

        def apply_unit() -> None:
            new = unit_combo.currentData() or "min"
            old = unit_state["unit"]
            if new == old:
                return
            factor = (1.0 / 60.0) if old == "min" else 60.0
            for row in output_rows:
                row["spin"].setValue(row["spin"].value() * factor)
            for row in input_rows:
                row["spin"].setValue(row["spin"].value() * factor)
            suffix = " /秒" if new == "sec" else " /分"
            for row in output_rows:
                row["spin"].setSuffix(suffix)
            for row in input_rows:
                row["spin"].setSuffix(suffix)
            unit_state["unit"] = new

        def apply_nonman(checked: bool) -> None:
            normal_box.setVisible(not checked)
            tag_picker.set_checked("非制造型蓝图", checked)

        def apply_kind() -> None:
            state["kind"] = kind_combo.currentData()
            k = state["kind"]
            state["bytes"] = None
            state["name"] = ""
            file_lbl.setText("还没选文件")
            prod_wrap.setVisible(k == "factory")
            tag_label.setVisible(k == "factory")
            tag_picker.setVisible(k == "factory")
            apply_nonman(nonman_cb.isChecked() if k == "factory" else False)
            if k == "factory":
                hint.setText("工厂蓝图：游戏 Blueprint 文件夹里的 .txt，开头是 BLUEPRINT:")
            elif k == "dyson_sphere":
                hint.setText("戴森球蓝图：.txt，开头是 DYBP:（戴森壳 / 戴森云）；不用填最终产物和产量。")
            else:
                hint.setText("机甲蓝图：Customize\\Mecha 里的 .mecha 文件，只能选文件传，不能贴码；不用填最终产物和产量。")
            text_edit.setVisible(k != "mecha")

        def load_file(path: str) -> None:
            k = state["kind"]
            p = Path(path)
            try:
                raw = p.read_bytes()
            except OSError as exc:
                QMessageBox.warning(self, "读不了文件", str(exc))
                return
            state["name"] = p.name
            file_lbl.setText(p.name)
            if k == "mecha":
                state["bytes"] = raw
            else:
                try:
                    text_edit.setPlainText(raw.decode("utf-8-sig").strip())
                except UnicodeDecodeError:
                    QMessageBox.warning(self, "读不了文件", "蓝图 .txt 要是 UTF-8 文本。")
                    return
                if not title_edit.text().strip():
                    title_edit.setText(p.stem[:100])
                state["bytes"] = None

        def pick_file() -> None:
            k = state["kind"]
            path, _ = QFileDialog.getOpenFileName(self, "选择蓝图文件", "", filter_map.get(k, "所有文件 (*)"))
            if path:
                load_file(path)

        def do_submit() -> None:
            kind = state["kind"]
            nonman = kind == "factory" and nonman_cb.isChecked()
            tags = list(tag_picker.selected_names()) if kind == "factory" else []
            if nonman and "非制造型蓝图" not in tags:
                tags.append("非制造型蓝图")
            body = {
                "kind": kind,
                "title": title_edit.text().strip(),
                "tags": ", ".join(tags),
                "description": desc_edit.toPlainText().strip(),
                "file_name": state.get("name") or "",
                "price": int(price_spin.value()),
            }
            if kind == "factory" and not nonman:
                unit = unit_state["unit"]
                outputs: list[dict] = []
                seen_out: set[str] = set()
                for row in output_rows:
                    name = (row["combo"].value or "").strip()
                    amount = float(row["spin"].value())
                    if not name and amount <= 0:
                        continue
                    if not name:
                        QMessageBox.information(self, "产出物品没选", "这行填了速度，还没选产出物品。")
                        return
                    if amount <= 0:
                        QMessageBox.information(self, "产出速度没填", f"「{name}」的产出速度要大于 0。")
                        return
                    if name in seen_out:
                        QMessageBox.information(self, "产出物品重复", f"「{name}」写了两次，留一行就行。")
                        return
                    seen_out.add(name)
                    outputs.append({"product": name,
                                    "per_minute": round(rate_to_min(amount, unit), 4)})
                if not outputs:
                    QMessageBox.information(self, "还差产出物品", "请至少填一个产出物品。")
                    return
                body["outputs"] = outputs
                inputs: list[dict] = []
                seen: set[str] = set()
                for row in input_rows:
                    name = (row["combo"].value or "").strip()
                    amount = float(row["spin"].value())
                    if not name and amount <= 0:
                        continue
                    if not name:
                        QMessageBox.information(self, "输入物料没选", "这行填了数量，还没选输入物品。")
                        return
                    if amount <= 0:
                        QMessageBox.information(self, "输入数量没填", f"「{name}」的输入数量要大于 0。")
                        return
                    if name in seen:
                        QMessageBox.information(self, "输入物料重复", f"「{name}」写了两次，留一行就行。")
                        return
                    seen.add(name)
                    inputs.append({"product": name,
                                   "per_minute": round(rate_to_min(amount, unit), 4)})
                body["inputs"] = inputs
            elif kind == "factory":
                body["final_product"] = ""
                body["per_minute"] = 0.0
                body["inputs"] = []
                body["outputs"] = []
            if kind == "mecha":
                if not state.get("bytes"):
                    QMessageBox.information(self, "还差文件", "机甲蓝图要先选一个 .mecha 文件。")
                    return
                body["content_base64"] = base64.b64encode(state["bytes"]).decode("ascii")
            else:
                body["text"] = text_edit.toPlainText()
            try:
                r = self.w.api.post("/api/blueprints", body)
                bpx = r["blueprint"]
                nv = self._new_version
                if nv:
                    self._new_version = None
                    try:
                        self.w.api.post(f"/api/reports/{nv['id']}/new-version",
                                        {"new_blueprint_id": int(bpx["id"])})
                        QMessageBox.information(
                            self, "新版本上传好了",
                            "举报者会收到新版本提示；他还能继续看新版本再反馈。")
                    except ApiError as exc:
                        QMessageBox.warning(self, "新版本传上去了，但举报没标上", exc.message)
                elif self._version_of:
                    src = self._version_of
                    self._version_of = None
                    try:
                        self.w.api.post(f"/api/blueprints/{src['id']}/new-version",
                                        {"new_blueprint_id": int(bpx["id"])})
                        QMessageBox.information(self, "新版本上传好了",
                                                "旧蓝图有了「查看新版本」的入口。")
                    except ApiError as exc:
                        QMessageBox.warning(self, "新版本传上去了，但没挂上", exc.message)
                else:
                    QMessageBox.information(self, "发布成功",
                                            f"《{bpx.get('title', '')}》已经进蓝图库了。")
                self.w.open_detail(int(bpx["id"]))
            except ApiError as exc:
                if exc.status == 409 and exc.data.get("blueprint_id"):
                    yes = QMessageBox.question(
                        self, "这张蓝图已经有了",
                        exc.message + "\n\n要不要打开已有的那张？",
                        QMessageBox.Yes | QMessageBox.No)
                    if yes == QMessageBox.Yes:
                        self.w.open_detail(int(exc.data["blueprint_id"]))
                else:
                    QMessageBox.warning(self, "投稿没成", exc.message)

        def _sync_nonman_tag(name: str, checked: bool) -> None:
            if name == "非制造型蓝图":
                nonman_cb.setChecked(checked)
        tag_picker.toggled.connect(_sync_nonman_tag)
        kind_combo.currentIndexChanged.connect(lambda _i: apply_kind())
        file_btn.clicked.connect(pick_file)
        drop.fileDropped.connect(load_file)
        add_input_btn.clicked.connect(lambda: add_input_row())
        add_output_btn.clicked.connect(lambda: add_output_row())
        unit_combo.currentIndexChanged.connect(lambda _i: apply_unit())
        nonman_cb.toggled.connect(apply_nonman)
        add_output_row()
        submit_btn.clicked.connect(do_submit)
        apply_kind()
        if self._new_version:
            nv = self._new_version
            idx = kind_combo.findData(nv.get("blueprint_kind") or "factory")
            if idx >= 0:
                kind_combo.blockSignals(True)
                kind_combo.setCurrentIndex(idx)
                kind_combo.blockSignals(False)
            title_edit.setText(nv.get("blueprint_title") or "")
            desc_edit.setPlainText(f"举报反馈 #{nv.get('id')} 的新版本。")
            apply_kind()
        elif self._version_of:
            vo = self._version_of
            idx = kind_combo.findData(vo.get("kind") or "factory")
            if idx >= 0:
                kind_combo.blockSignals(True)
                kind_combo.setCurrentIndex(idx)
                kind_combo.blockSignals(False)
            title_edit.setText(vo.get("title") or "")
            tag_picker.set_selected(vo.get("tags_list") or [])
            nonman_cb.setChecked("非制造型蓝图" in (vo.get("tags_list") or []))
            price_spin.setValue(min(maxp, int(vo.get("price") or 1)))
            for row in list(output_rows):
                row["widget"].setParent(None)
                row["widget"].deleteLater()
            output_rows.clear()
            outs = vo.get("outputs") or []
            if not outs and vo.get("final_product") and vo.get("final_product") != "未分类":
                outs = [{"product": vo.get("final_product"),
                         "per_minute": float(vo.get("per_minute") or 0)}]
            for it in outs:
                add_output_row(str(it.get("product") or ""), float(it.get("per_minute") or 0))
            if not output_rows:
                add_output_row()
            for it in vo.get("inputs") or []:
                add_input_row(str(it.get("product") or ""), float(it.get("per_minute") or 0))
            apply_kind()
        # 内容自身的最小高度锁住；窗口不够高时滚动，不把控件挤扁。
        v.setSizeConstraint(QLayout.SetMinimumSize)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(w)
        self._set(scroll)



# --------------------------------------------------------------------------- #
# 我的（订阅 / 投稿 / 本机）
# --------------------------------------------------------------------------- #

class MePage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self.uploads_page = 1
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 18)
        self.area.setSpacing(8)

    def _set(self, widget: QWidget) -> None:
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    def refresh(self) -> None:
        u = self.w.user
        if not u:
            w = QWidget()
            v = QVBoxLayout(w)
            v.addWidget(lbl("我的", "h1"))
            v.addStretch(1)
            t = lbl("先登录", "h2")
            t.setAlignment(Qt.AlignCenter)
            v.addWidget(t)
            s = lbl("登录后能看自己的订阅、投稿和本机蓝图目录。", "muted")
            s.setAlignment(Qt.AlignCenter)
            v.addWidget(s)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(button("登录 / 注册", "primary", self.w.open_login))
            row.addStretch(1)
            v.addLayout(row)
            v.addStretch(1)
            self._set(w)
            return

        try:
            subs = self.w.api.get("/api/me/subscriptions")["items"]
            updata = self.w.api.get(f"/api/me/uploads?page={self.uploads_page}&page_size=20")
            ups = updata["items"]
            ups_total = updata["total"]
            fb = self.w.api.get("/api/my/feedback")
        except ApiError as exc:
            QMessageBox.warning(self, "加载失败", exc.message)
            return
        local = None
        try:
            local = self.w.api.get("/api/local/status")
        except ApiError:
            local = None

        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(lbl("我的", "h1"))
        role = self.w.level_name_of(u)
        v.addWidget(lbl(f"{sponsor_name_html(u.get('display_name', ''), bool(u.get('sponsor_active')))}"
                        f"（@{_html_escape(u.get('username', ''))}）· {role} · "
                        f"{fmt_date(u.get('created_at'))} 加入", "muted"))
        v.addWidget(link_button("我的个人主页 →", lambda: self.w.open_profile(int(u["id"]))))
        v.addSpacing(4)

        tabs = QTabWidget()
        self._uploads_total = ups_total
        tabs.addTab(self._subs_tab(subs), f"我的订阅 ({len(subs)})")
        tabs.addTab(self._uploads_tab(ups, ups_total), f"我的投稿 ({ups_total})")
        tabs.addTab(self._feedback_tab(fb),
                    f"举报与反馈 ({len({x['id'] for x in (fb.get('authored') or []) + (fb.get('reported') or [])})})")
        tabs.addTab(self._local_tab(local), "本机")
        v.addWidget(tabs, 1)
        self._set(w)

    # ----- 我的订阅

    def _subs_tab(self, subs: list[dict]) -> QWidget:
        if not subs:
            w = QWidget()
            v = QVBoxLayout(w)
            t = lbl("还没订阅。去蓝图广场逛逛 →", "muted")
            t.setAlignment(Qt.AlignCenter)
            v.addWidget(t)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(button("去蓝图广场", "primary", lambda: self.w.show_page("catalog")))
            row.addStretch(1)
            v.addLayout(row)
            v.addStretch(1)
            return w
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 8, 8, 8)
        grid.setSpacing(14)
        grid.setAlignment(Qt.AlignTop)
        for i, bp in enumerate(subs):
            c = BlueprintCard(bp)
            c.clicked.connect(self.w.open_detail)
            grid.addWidget(c, i // 3, i % 3)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        scroll.setWidget(host)
        return scroll

    # ----- 我的投稿

    def _uploads_tab(self, ups: list[dict], total: int = 0) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8, 8, 8)
        v.setSpacing(8)
        if not ups:
            t = lbl("还没投过稿。有上传资格后去「投稿」发第一张。", "muted")
            v.addWidget(t)
        for bp in ups:
            row = QFrame()
            row.setProperty("card", True)
            rl = QVBoxLayout(row)
            rl.setContentsMargins(12, 8, 12, 8)
            rl.setSpacing(4)
            top = QHBoxLayout()
            title = link_button(bp.get("title") or "未命名蓝图",
                                lambda i=int(bp["id"]): self.w.open_detail(i))
            top.addWidget(title)
            top.addStretch(1)
            st = "已下架" if bp.get("status") == "hidden" else "已发布"
            meta = f"{st} · 评分 {float(bp['avg_rating']):.2f}" if bp.get("rating_count") else f"{st} · 评分 —"
            meta += f" · 使用 {bp.get('use_count', 0)}"
            m = lbl(meta, "muted")
            top.addWidget(m)
            rl.addLayout(top)
            rate_txt = (f"{float(bp.get('per_minute')):g} /分"
                        if bp.get("per_minute") else "—")
            rl.addWidget(lbl("产物：" + (bp.get("final_product") or "未分类")
                             + f" · {rate_txt} · 标签："
                             + ("、".join(bp.get("tags_list") or []) or "（无）")
                             + f" · 使用要 {bp.get('price', 1)} 积分", "muted", wrap=True))
            acts = QHBoxLayout()
            acts.addWidget(button("改信息/标签…", "ghost", lambda b=bp: self._edit_my_bp(b)))
            acts.addWidget(button("换预览图…", "ghost", lambda b=bp: self._set_preview_image(b)))
            acts.addWidget(button("重新上传…", "ghost", lambda b=bp: self._reupload_my_bp(b)))
            acts.addStretch(1)
            rl.addLayout(acts)
            v.addWidget(row)
        if total > 20:
            pages = (total + 19) // 20
            pager = QHBoxLayout()
            pager.addWidget(button("← 上一页", "ghost", lambda: self._uploads_go(-1)))
            pager.addWidget(lbl(f"第 {self.uploads_page} / {pages} 页 · 共 {total} 张", "muted"))
            pager.addWidget(button("下一页 →", "ghost", lambda: self._uploads_go(1)))
            pager.addStretch(1)
            v.addLayout(pager)
        v.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _uploads_go(self, delta: int) -> None:
        total = getattr(self, "_uploads_total", 0)
        if not total:
            try:
                total = self.w.api.get("/api/me/uploads?page=1&page_size=1")["total"]
            except ApiError:
                return
        pages = max(1, (total + 19) // 20)
        self.uploads_page = max(1, min(pages, self.uploads_page + delta))
        self.refresh()

    def _reupload_my_bp(self, bp: dict) -> None:
        self.w.submit_page.start_blueprint_version(bp)

    def _edit_my_bp(self, bp: dict, after=None) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("修改我的蓝图")
        dlg.setMinimumWidth(560)
        v = QVBoxLayout(dlg)
        form = QFormLayout()
        title = QLineEdit(bp.get("title") or "")
        desc = QPlainTextEdit(bp.get("description") or "")
        desc.setMaximumHeight(110)
        price = QSpinBox()
        price.setRange(0, int((self.w.user or {}).get("max_price") or 1))
        price.setValue(max(0, min(price.maximum(), int(bp.get("price") or 0))))
        kind = bp.get("kind") or "factory"
        form.addRow("标题", title)
        tag_picker = None
        if kind == "factory":
            tag_picker = TagPicker(self.w, bp.get("tags_list") or [])
            form.addRow("标签（图标点选）", tag_picker)
        form.addRow("使用积分", price)

        unit_state = {"unit": self.w.unit_pref}
        unit_combo = QComboBox()
        unit_combo.addItem("每分钟", "min")
        unit_combo.addItem("每秒", "sec")
        unit_combo.setCurrentIndex(1 if unit_state["unit"] == "sec" else 0)
        nonman_cb = None
        input_rows: list[dict] = []
        output_rows: list[dict] = []
        if kind == "factory":
            nonman_cb = QCheckBox("非制造型蓝图（没有输入物料和产出）")
            nonman_cb.setChecked("非制造型蓝图" in (bp.get("tags_list") or []))

            inputs_host = QWidget()
            inputs_layout = QVBoxLayout(inputs_host)
            inputs_layout.setContentsMargins(0, 0, 0, 0)
            inputs_layout.setSpacing(4)
            add_input_btn = button("＋ 添加输入物料", "ghost")
            inputs_layout.addWidget(add_input_btn)
            def add_input_row(prod: str = "", per_minute: float = 0.0) -> None:
                row_w = QWidget()
                hl = QHBoxLayout(row_w)
                hl.setContentsMargins(0, 0, 0, 0)
                pick = ProductChoiceButton(self.w, prod, placeholder="选择输入物品…", mode="input")
                pick.setMinimumWidth(170)
                spin = QDoubleSpinBox()
                spin.setDecimals(3)
                spin.setRange(0, 1000000000)
                spin.setSingleStep(1)
                spin.setValue(rate_display_value(per_minute, unit_state["unit"]))
                spin.setSuffix(" /秒" if unit_state["unit"] == "sec" else " /分")
                rm = button("删掉", "ghost")
                def remove_this() -> None:
                    input_rows[:] = [x for x in input_rows if x["widget"] is not row_w]
                    row_w.setParent(None)
                    row_w.deleteLater()
                rm.clicked.connect(remove_this)
                hl.addWidget(pick)
                hl.addWidget(spin)
                hl.addWidget(rm)
                hl.addStretch(1)
                inputs_layout.insertWidget(inputs_layout.count() - 1, row_w)
                input_rows.append({"widget": row_w, "combo": pick, "spin": spin})
            for it in bp.get("inputs") or []:
                add_input_row(str(it.get("product") or ""), float(it.get("per_minute") or 0))
            add_input_btn.clicked.connect(lambda: add_input_row())

            outputs_host = QWidget()
            outputs_layout = QVBoxLayout(outputs_host)
            outputs_layout.setContentsMargins(0, 0, 0, 0)
            outputs_layout.setSpacing(4)
            add_output_btn = button("＋ 添加产出物品", "ghost")
            outputs_layout.addWidget(add_output_btn)
            def add_output_row(prod: str = "", per_minute: float = 0.0) -> None:
                row_w = QWidget()
                hl = QHBoxLayout(row_w)
                hl.setContentsMargins(0, 0, 0, 0)
                pick = ProductChoiceButton(self.w, prod, placeholder="选择产出物品…")
                pick.setMinimumWidth(170)
                spin = QDoubleSpinBox()
                spin.setDecimals(3)
                spin.setRange(0, 1000000000)
                spin.setSingleStep(1)
                spin.setValue(rate_display_value(per_minute, unit_state["unit"]))
                spin.setSuffix(" /秒" if unit_state["unit"] == "sec" else " /分")
                rm = button("删掉", "ghost")
                def remove_this() -> None:
                    output_rows[:] = [x for x in output_rows if x["widget"] is not row_w]
                    row_w.setParent(None)
                    row_w.deleteLater()
                rm.clicked.connect(remove_this)
                hl.addWidget(pick)
                hl.addWidget(spin)
                hl.addWidget(rm)
                hl.addStretch(1)
                outputs_layout.insertWidget(outputs_layout.count() - 1, row_w)
                output_rows.append({"widget": row_w, "combo": pick, "spin": spin})
            outs = bp.get("outputs") or []
            if not outs and bp.get("final_product") and bp.get("final_product") != "未分类":
                outs = [{"product": bp.get("final_product"),
                         "per_minute": float(bp.get("per_minute") or 0)}]
            for it in outs:
                add_output_row(str(it.get("product") or ""), float(it.get("per_minute") or 0))
            if not output_rows:
                add_output_row()
            add_output_btn.clicked.connect(lambda: add_output_row())

            def apply_unit() -> None:
                new = unit_combo.currentData() or "min"
                old = unit_state["unit"]
                if new == old:
                    return
                factor = (1.0 / 60.0) if old == "min" else 60.0
                for r in output_rows:
                    r["spin"].setValue(r["spin"].value() * factor)
                for r in input_rows:
                    r["spin"].setValue(r["spin"].value() * factor)
                suffix = " /秒" if new == "sec" else " /分"
                for r in output_rows:
                    r["spin"].setSuffix(suffix)
                for r in input_rows:
                    r["spin"].setSuffix(suffix)
                unit_state["unit"] = new
            unit_combo.currentIndexChanged.connect(lambda _i: apply_unit())

            normal_box = QWidget()
            nf = QFormLayout(normal_box)
            nf.setContentsMargins(0, 0, 0, 0)
            nf.addRow("输入物料", inputs_host)
            nf.addRow("产出物品", outputs_host)
            nf.addRow("填写单位", unit_combo)
            form.addRow("蓝图类型", nonman_cb)
            form.addRow(normal_box)

            def apply_nonman(checked: bool) -> None:
                normal_box.setVisible(not checked)
                tag_picker.set_checked("非制造型蓝图", checked)
            nonman_cb.toggled.connect(apply_nonman)
            def sync_nonman_tag(name: str, checked: bool) -> None:
                if name == "非制造型蓝图":
                    nonman_cb.setChecked(checked)
            tag_picker.toggled.connect(sync_nonman_tag)
            apply_nonman(nonman_cb.isChecked())

        form.addRow("说明", desc)
        v.addLayout(form)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("取消", "ghost", dlg.reject))
        row.addWidget(button("保存", "primary", dlg.accept))
        v.addLayout(row)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            payload = {"title": title.text().strip(),
                       "price": int(price.value()),
                       "description": desc.toPlainText().strip()}
            if kind == "factory":
                unit = unit_state["unit"]
                tags = list(tag_picker.selected_names())
                if nonman_cb.isChecked() and "非制造型蓝图" not in tags:
                    tags.append("非制造型蓝图")
                payload["tags"] = ", ".join(tags)
                if nonman_cb.isChecked():
                    payload["inputs"] = []
                    payload["outputs"] = []
                else:
                    payload["inputs"] = [
                        {"product": (r["combo"].value or "").strip(),
                         "per_minute": round(rate_to_min(r["spin"].value(), unit), 4)}
                        for r in input_rows
                        if (r["combo"].value or "").strip() or r["spin"].value() > 0]
                    payload["outputs"] = [
                        {"product": (r["combo"].value or "").strip(),
                         "per_minute": round(rate_to_min(r["spin"].value(), unit), 4)}
                        for r in output_rows
                        if (r["combo"].value or "").strip() or r["spin"].value() > 0]
            self.w.api.post(f"/api/my/blueprints/{bp['id']}/edit", payload)
            self.w.statusBar().showMessage("蓝图信息改好了", 3000)
            (after or self.refresh)()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _set_preview_image(self, bp: dict, after=None) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择蓝图预览图", "", "图片 (*.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*)")
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "读不了图片", "这张图片打不开。")
            return
        if img.width() > 640:
            img = img.scaled(640, 10000, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "JPEG", 82)
        raw = bytes(buf.data())
        buf.close()
        avatar = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
        try:
            self.w.api.post(f"/api/blueprints/{bp['id']}/preview", {"preview": avatar})
            self.w.statusBar().showMessage("预览图换好了", 3000)
            (after or self.refresh)()
        except ApiError as exc:
            QMessageBox.warning(self, "预览图换不了", exc.message)

    # ----- 举报与反馈

    STATUS_LABEL = {
        "open": "等作者处理", "new_version": "作者上传了新版本，等你确认",
        "resolved": "已处理", "dismissed": "已驳回", "arbitration": "已申请裁决",
        "arbitration_void": "裁决流局（等平台人工处理）",
    }

    def _feedback_tab(self, fb: dict) -> QWidget:
        authored = fb.get("authored") or []
        reported = fb.get("reported") or []
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8, 8, 8)
        v.setSpacing(8)

        def lname(level) -> str:
            try:
                return self.w.level_names.get(int(level), str(level))
            except (TypeError, ValueError):
                return str(level)

        v.addWidget(lbl("别人对我蓝图的举报 / 反馈", "h2"))
        if not authored:
            v.addWidget(lbl("暂时没有。", "muted"))
        for rep in authored:
            card = QFrame()
            card.setProperty("card", True)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(4)
            hl = QHBoxLayout()
            hl.addWidget(link_button(f"《{rep.get('blueprint_title') or '蓝图'}》",
                                    lambda i=int(rep["blueprint_id"]): self.w.open_detail(i)))
            hl.addWidget(lbl(f"· {rep.get('reason') or ''}", "muted"))
            hl.addStretch(1)
            hl.addWidget(lbl(self.STATUS_LABEL.get(rep.get("status") or "open", rep.get("status") or ""), "muted"))
            cl.addLayout(hl)
            if rep.get("detail"):
                cl.addWidget(lbl("举报说明：" + rep["detail"], "muted", wrap=True))
            cl.addWidget(lbl(
                f"#{rep['id']} · 举报人 {rep.get('reporter_name') or ''}（{lname(rep.get('reporter_level'))}）"
                f" · {fmt_time(rep.get('created_at'))}", "muted"))
            br = QHBoxLayout()
            if rep.get("new_blueprint_id"):
                br.addWidget(link_button("查看新版本",
                                         lambda i=int(rep["new_blueprint_id"]): self.w.open_detail(i)))
            br.addWidget(button("处理举报…", "primary", lambda r=rep: self._handle_feedback(r)))
            if not rep.get("arbitration_id"):
                br.addWidget(button("申请裁决", "ghost",
                                    lambda r=rep: self._open_arbitration(r)))
            else:
                br.addWidget(link_button("查看裁决", lambda: self.w.show_page("arbitration")))
            br.addStretch(1)
            cl.addLayout(br)
            v.addWidget(card)

        v.addSpacing(8)
        v.addWidget(lbl("我提交的举报 / 反馈", "h2"))
        if not reported:
            v.addWidget(lbl("你还没提交过。", "muted"))
        for rep in reported:
            card = QFrame()
            card.setProperty("card", True)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            cl.setSpacing(4)
            hl = QHBoxLayout()
            hl.addWidget(link_button(f"《{rep.get('blueprint_title') or '蓝图'}》",
                                    lambda i=int(rep["blueprint_id"]): self.w.open_detail(i)))
            hl.addWidget(lbl(f"· {rep.get('reason') or ''}", "muted"))
            hl.addStretch(1)
            hl.addWidget(lbl(self.STATUS_LABEL.get(rep.get("status") or "open", rep.get("status") or ""), "muted"))
            cl.addLayout(hl)
            if rep.get("new_blueprint_id"):
                cl.addWidget(lbl("作者已经上传了一版新蓝图，点进去看看是不是还是原来的问题；"
                                 "还有问题就在新版本的详情页点「举报与反馈」继续。", "muted", wrap=True))
            br = QHBoxLayout()
            if rep.get("new_blueprint_id"):
                br.addWidget(button("查看新版本", "ghost",
                                    lambda i=int(rep["new_blueprint_id"]): self.w.open_detail(i)))
            if rep.get("arbitration_id"):
                br.addWidget(link_button("查看裁决", lambda: self.w.show_page("arbitration")))
            br.addStretch(1)
            cl.addLayout(br)
            v.addWidget(card)
        v.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _start_new_version(self, report: dict) -> None:
        self.w.submit_page.start_new_version(report)

    def _handle_feedback(self, report: dict) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("处理举报与反馈")
        box.setText(
            f"《{report.get('blueprint_title') or ''}》\n"
            f"举报/反馈：{report.get('reason') or ''}\n"
            + ((report.get("detail") or "").strip() or "（没写说明）") + "\n\n"
            "处理方式：\n• 上传新版本：保存后会通知举报者去看新版\n"
            "• 申请裁决：觉得举报没道理，交给裁决庭公开投票")
        upload_btn = box.addButton("上传新版本", QMessageBox.ButtonRole.AcceptRole)
        arb_btn = box.addButton("申请裁决", QMessageBox.ButtonRole.ActionRole)
        box.addButton("先不处理", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is upload_btn:
            self._start_new_version(report)
        elif box.clickedButton() is arb_btn:
            self._open_arbitration(report)

    def _open_arbitration(self, report: dict) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self, "申请赛博判官评审",
            "把举报交给大家公开评审（48 小时，满 11 位判官才开奖）。\n"
            "写一句你的申诉（会公开显示给判官看）：",
            "我认为这个举报不成立，因为……")
        if not ok:
            return
        try:
            self.w.api.post(f"/api/reports/{report['id']}/arbitration",
                            {"appeal_text": text.strip()})
            self.w.statusBar().showMessage("已经提交到裁决庭了", 4000)
            self.w.show_page("arbitration")
        except ApiError as exc:
            QMessageBox.warning(self, "申请不了", exc.message)

    # ----- 本机

    def _local_tab(self, local: dict | None) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8, 8, 8)
        v.setSpacing(10)

        if not local:
            v.addWidget(lbl("本机功能没开。", "muted"))
            v.addStretch(1)
            scroll.setWidget(host)
            return scroll

        loc = local["location"]
        src = {"path.txt": "Configs\\path.txt 指定", "default": "默认文档目录",
               "manual": "手动指定"}.get(loc.get("source"), loc.get("source"))

        info = QFrame()
        info.setProperty("card", True)
        il = QVBoxLayout(info)
        il.setContentsMargins(18, 14, 18, 14)
        il.setSpacing(6)
        il.addWidget(lbl("本机 · 蓝图目录", "h2"))
        exists = loc.get("exists")
        dot = "<span style='color:#4ade80'>●</span>" if exists else "<span style='color:#ffc857'>●</span>"
        st = QLabel(f"{dot} {'Blueprint 目录存在' if exists else 'Blueprint 目录还没建（同步时会建）'}"
                    f" · {src}")
        st.setTextFormat(Qt.RichText)
        st.setStyleSheet("font-size:12px;")
        il.addWidget(st)
        pathlab = QLabel(loc.get("blueprint_dir", ""))
        pathlab.setProperty("role", "path")
        pathlab.setWordWrap(True)
        pathlab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        il.addWidget(pathlab)
        il.addWidget(lbl(f"游戏目录：{loc.get('game_detected') or '没找到（可在下面手动填）'}", "muted", wrap=True))
        il.addWidget(lbl(f"path.txt：{loc.get('override_raw') or '没写（用默认文档目录）'}", "muted", wrap=True))
        last = fmt_time(local.get("last_sync_at")) if local.get("last_sync_at") else "还没同步过"
        il.addWidget(lbl(f"上次同步：{last} · {len(local.get('items') or [])} 张", "muted"))
        pg = loc.get("game_dir") or loc.get("game_detected") or ""
        il.addWidget(lbl(
            "戴森球一键应用插件：" + ("已装" if dysonmod.is_plugin_installed(pg) else
                                     "未装（戴森球蓝图详情页点「在游戏里应用」会提示装）"), "muted"))
        if local.get("game_running"):
            il.addWidget(lbl("⚠ 游戏正在运行", "err"))
        row = QHBoxLayout()
        row.addWidget(button("立即同步订阅", "primary", self._sync_now))
        row.addStretch(1)
        il.addLayout(row)
        v.addWidget(info)

        # 手动设置
        settings = QFrame()
        settings.setProperty("card", True)
        sl = QVBoxLayout(settings)
        sl.setContentsMargins(18, 14, 18, 14)
        sl.setSpacing(6)
        sl.addWidget(lbl("手动设置目录", "h2"))
        sl.addWidget(lbl("自动找不到游戏目录时手填；一般留空就行。", "muted", wrap=True))
        sl.addWidget(lbl("游戏目录", "muted"))
        game_edit = QLineEdit(local.get("game_dir_setting") or "")
        game_edit.setPlaceholderText(r"例如 G:\SteamLibrary\steamapps\common\Dyson Sphere Program")
        sl.addWidget(game_edit)
        sl.addWidget(lbl("手动指定蓝图目录", "muted"))
        bp_edit = QLineEdit(local.get("manual_blueprint_dir") or "")
        bp_edit.setPlaceholderText(r"例如 H:\DSP BP\Dyson Sphere Program\Blueprint")
        sl.addWidget(bp_edit)
        row = QHBoxLayout()
        row.addWidget(button("保存设置", "ghost", lambda: self._save_local(game_edit, bp_edit)))
        row.addStretch(1)
        sl.addLayout(row)
        v.addWidget(settings)

        # 迁移
        mig = QFrame()
        mig.setProperty("card", True)
        ml = QVBoxLayout(mig)
        ml.setContentsMargins(18, 14, 18, 14)
        ml.setSpacing(6)
        ml.addWidget(lbl("换个地方放游戏数据（蓝图、存档一起搬）", "h2"))
        note = ("C 盘快满了？可以把游戏数据换到别的盘。自己不用研究配置，照这几步：\n"
                "1. 先把游戏关掉。\n"
                "2. 在硬盘里新建一个空文件夹（比如 D:\\戴森球数据），里面不要放别的东西。\n"
                "3. 点下面的按钮，选中这个空文件夹。\n"
                "4. 程序会把你的蓝图、存档、机甲外观等数据复制过去，再告诉游戏以后用新位置。旧文件不删。\n"
                "   （反悔可以点「撤销上次迁移」，新位置的文件也会留着。）")
        nl = lbl(note, "muted", wrap=True)
        nl.setMaximumWidth(760)
        ml.addWidget(nl)
        row = QHBoxLayout()
        row.addWidget(button("选择空文件夹并迁移…", "gold",
                             lambda: self._pick_migrate(loc)))
        undo = local.get("undo_migration")
        if undo:
            row.addWidget(button("撤销上次迁移", "ghost", lambda: self._undo_migration(local)))
        row.addStretch(1)
        ml.addLayout(row)
        if undo:
            ml.addWidget(lbl(
                f"可撤销：上次从 {undo.get('old_docs_root', '')} 迁到了 {undo.get('new_docs_root', '')}。"
                "撤销只把 path.txt 改回去，新目录的数据留着不删。", "muted", wrap=True))
        else:
            ml.addWidget(lbl("现在没有可撤销的迁移。", "muted"))
        v.addWidget(mig)
        v.addStretch(1)

        scroll.setWidget(host)
        return scroll

    def _sync_now(self) -> None:
        try:
            rep = self.w.api.post("/api/local/sync", {})
            msg = (f"新装 {len(rep.get('installed', []))} 张，已有 {rep.get('unchanged', 0)} 张，"
                   f"订阅共 {rep.get('total', 0)} 张。")
            if rep.get("errors"):
                msg += f"\n有 {len(rep['errors'])} 个错误。"
            QMessageBox.information(self, "同步完成", msg)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "同步失败", exc.message)

    def _save_local(self, game_edit: QLineEdit, bp_edit: QLineEdit) -> None:
        try:
            self.w.api.post("/api/local/settings", {
                "game_dir": game_edit.text().strip(),
                "manual_blueprint_dir": bp_edit.text().strip(),
            })
            self.w.statusBar().showMessage("本机设置已保存", 4000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "保存失败", exc.message)

    def _pick_migrate(self, loc: dict) -> None:
        start = ""
        try:
            docs = str(loc.get("docs_root") or "")
            if docs:
                start = str(Path(docs).parent)
        except Exception:
            start = ""
        new_root = QFileDialog.getExistingDirectory(self, "选择新的数据目录位置", start)
        if not new_root:
            return
        try:
            if any(x.name.lower() != "desktop.ini" for x in Path(new_root).iterdir()):
                QMessageBox.information(self, "请选一个空文件夹",
                                        "这个文件夹里已经有东西了。请在硬盘里新建一个空文件夹再选。\n"
                                        "空文件夹里不要放别的东西。")
                return
        except OSError as exc:
            QMessageBox.warning(self, "读不了这个文件夹", str(exc))
            return
        self._migrate(new_root, loc)

    def _undo_migration(self, local: dict) -> None:
        undo = local.get("undo_migration") or {}
        old = undo.get("old_docs_root") or ""
        if not old:
            return
        ok = QMessageBox.question(
            self, "撤销上次迁移",
            f"会让游戏回到原来的数据位置：\n{old}\n\n"
            "新位置的文件不会删（只是游戏不再用它）。游戏要先关掉。继续？",
            QMessageBox.Yes | QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            QApplication.processEvents()
            rep = self.w.api.post("/api/local/migrate/undo", {}, timeout=3600)
            QApplication.restoreOverrideCursor()
            QMessageBox.information(
                self, "撤销好了",
                f"path.txt 已经改回：\n{rep.get('restored_docs_root', '')}\n\n"
                f"蓝图目录：\n{rep.get('restored_blueprint_dir', '')}")
            self.refresh()
        except ApiError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "撤销没成", exc.message)
        except Exception as exc:  # noqa: BLE001
            try:
                QApplication.restoreOverrideCursor()
            except Exception:
                pass
            QMessageBox.warning(self, "撤销没成", str(exc))

    def _migrate(self, new_root: str, loc: dict) -> None:
        if not new_root:
            QMessageBox.information(self, "还差新位置", "先填新位置。")
            return
        ok = QMessageBox.question(
            self, "确认迁移",
            f"程序会把你的蓝图、存档、机甲外观等数据复制到：\n{new_root}\n\n"
            "然后把游戏指向新位置。旧位置的文件不删。游戏要先关掉。继续？",
            QMessageBox.Yes | QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            QApplication.processEvents()
            rep = self.w.api.post("/api/local/migrate", {"new_docs_root": new_root}, timeout=3600)
            QApplication.restoreOverrideCursor()
            QMessageBox.information(
                self, "迁移完成",
                f"复制了 {rep.get('files', 0)} 个文件（{fmt_bytes(rep.get('bytes'))}）。\n"
                f"新蓝图目录：\n{rep.get('new_blueprint_dir', '')}\n\n"
                f"旧目录还在：\n{rep.get('old_blueprint_dir', '')}\n\n"
                f"path.txt 备份：{rep.get('path_backup', '')}")
            self.refresh()
        except ApiError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "迁移没成", exc.message)
        except Exception as exc:  # noqa: BLE001
            try:
                QApplication.restoreOverrideCursor()
            except Exception:
                pass
            QMessageBox.warning(self, "迁移没成", str(exc))


class ProfilePage(QWidget):
    """个人主页：头像、称号、B站、统计、TA 的蓝图。"""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.uid: int | None = None
        self.active_tab = 0
        self.uploads_page = 1
        self._uploads_total = 0
        self.uploads_q = ""
        self.uploads_kind = ""
        self.uploads_sort = "composite"
        self.uploads_category = ""
        self.uploads_version = ""
        self.uploads_product = ""
        self.uploads_tag_view = ""
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 16, 28, 16)
        self.area.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(link_button("← 返回蓝图广场", lambda: self.w.show_page("catalog")))
        top.addStretch(1)
        self.area.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.area.addWidget(self.scroll, 1)

    def load(self, uid: int) -> None:
        self.uid = int(uid)
        self.refresh()

    def refresh(self) -> None:
        if self.uid is None:
            return
        try:
            r = self.w.api.get(f"/api/users/{self.uid}")
        except ApiError as exc:
            self.show_message(exc.message)
            return
        u = r.get("user") or {}
        st = r.get("stats") or {}
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 8)
        v.setSpacing(10)
        head = QFrame()
        head.setProperty("card", True)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(20, 16, 20, 16)
        av = QLabel()
        av.setPixmap(make_avatar_pixmap(u, 96))
        av.setFixedSize(96, 96)
        hl.addWidget(av)
        info = QVBoxLayout()
        nh = QHBoxLayout()
        name_lbl = lbl(sponsor_name_html(u.get("display_name") or u.get("username") or "",
                                     bool(u.get("sponsor_active"))), "h1")
        name_lbl.setTextFormat(Qt.RichText)
        nh.addWidget(name_lbl)
        eq = u.get("equipped") or {}
        if eq.get("title"):
            title_name = {"title_tyson": "🏆 戴森球大亨", "title_traveler": "🌌 光年旅人",
                          "title_fisher": "🐟 摸鱼达人"}.get(eq.get("title"), "")
            if title_name:
                nh.addWidget(lbl(title_name, "muted"))
        nh.addStretch(1)
        is_self = bool(self.w.user and self.w.user.get("id") == self.uid)
        if not is_self:
            following = bool(r.get("is_following"))
            nh.addWidget(button("已关注" if following else "＋ 关注",
                                "ghost" if following else "primary",
                                lambda: self._toggle_follow(following)))
        info.addLayout(nh)
        badges = [f"@{u.get('username', '')}",
                  self.w.level_names.get(int(u.get("level") or 5), str(u.get("level") or 5)),
                  u.get("author_level_name") or f"Lv.{u.get('author_level') or 1}",
                  "星冕赞助者" if u.get("sponsor_active") else "未赞助",
                  f"关注 {st.get('following', 0)}", f"粉丝 {st.get('followers', 0)}"]
        info.addWidget(lbl(" · ".join(badges), "muted"))
        if u.get("bio"):
            info.addWidget(lbl(u["bio"], "muted", wrap=True))
        if u.get("bilibili_uid"):
            buid = str(u["bilibili_uid"])
            br = QHBoxLayout()
            br.addWidget(lbl("B站主页：", "muted"))
            br.addWidget(link_button(f"space.bilibili.com/{buid} ↗",
                                     lambda: self._open_bili(buid)))
            br.addWidget(link_button("复制链接", lambda: self._copy_bili(buid)))
            br.addStretch(1)
            info.addLayout(br)
        if is_self:
            info.addWidget(link_button("去设置里编辑资料 / B站 UID",
                                       lambda: self.w.show_page("settings")))
        hl.addLayout(info, 1)
        v.addWidget(head)

        stats = QHBoxLayout()
        rating_txt = (f"{st.get('avg_rating')} · {st.get('rating_count', 0)} 人"
                      if st.get("avg_rating") is not None else "—")
        for k, val in (("蓝图", st.get("blueprints", 0)), ("总使用", st.get("uses", 0)),
                       ("评分", rating_txt), ("积分", u.get("points", 0)),
                       ("作者经验", u.get("author_exp", 0))):
            box = QFrame()
            box.setProperty("card", True)
            box.setMinimumWidth(0)
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.addWidget(lbl(str(val), "h2"))
            bl.addWidget(lbl(k, "muted"))
            stats.addWidget(box, 1)
        v.addLayout(stats)
        v.addWidget(lbl("我的蓝图" if is_self else "TA 的蓝图", "h2"))
        bps = r.get("blueprints") or []
        if not bps:
            v.addWidget(lbl("TA 还没有发布蓝图。", "muted"))
        else:
            grid = QGridLayout()
            grid.setSpacing(12)
            for i, bp in enumerate(bps):
                c = BlueprintCard(bp)
                c.clicked.connect(self.w.open_detail)
                grid.addWidget(c, i // 3, i % 3)
            for i in range(3):
                grid.setColumnStretch(i, 1)
            v.addLayout(grid)
        v.addStretch(1)
        if is_self:
            tabs = QTabWidget()
            tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            tabs.setMinimumWidth(0)
            tabs.addTab(host, "我的主页")
            tabs.addTab(self._self_follows_tab(), "我的关注")
            tabs.addTab(self._self_uploads_tab(), "投稿管理")
            tabs.addTab(self._self_feedback_tab(), "举报与反馈")
            tabs.addTab(self._self_subs_tab(), "我的订阅")
            tabs.addTab(self._self_local_tab(), "本机 / 设置")
            tabs.setCurrentIndex(max(0, min(self.active_tab, tabs.count() - 1)))
            tabs.currentChanged.connect(lambda i: setattr(self, "active_tab", int(i)))
            self.scroll.setWidget(tabs)
        else:
            self.scroll.setWidget(host)

    def _toggle_follow(self, following: bool) -> None:
        if not self.w.ensure_login():
            return
        try:
            self.w.api.post(f"/api/users/{self.uid}/follow", {"on": not following})
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "关注失败", exc.message)

    def _open_bili(self, uid: str) -> None:
        url = "https://space.bilibili.com/" + str(uid)
        if not open_external_url(url):
            QMessageBox.information(self, "链接没打开", "手动复制到浏览器：\n" + url)

    def _copy_bili(self, uid: str) -> None:
        url = "https://space.bilibili.com/" + str(uid)
        QApplication.clipboard().setText(url)
        self.w.statusBar().showMessage("已复制 B 站链接：" + url, 4000)

    def _self_uploads_tab(self) -> QWidget:
        try:
            views = self.w.api.get("/api/tag-views").get("views") or []
            facets = self.w.api.get("/api/facets?" + urllib.parse.urlencode(
                {"kind": self.uploads_kind, "q": self.uploads_q}))
        except ApiError as exc:
            return self._plain_tab(exc.message)
        view = next((v for v in views if v.get("name") == self.uploads_tag_view), None)
        crit = (view or {}).get("criteria") or {}
        params = {
            "page": self.uploads_page, "page_size": 30,
            "q": self.uploads_q, "kind": self.uploads_kind, "sort": self.uploads_sort,
            "category_path": self.uploads_category,
            "version_family": self.uploads_version, "product": self.uploads_product,
            "tag": crit.get("tag", "") or "", "without_tag": crit.get("without_tag", "") or "",
        }
        try:
            data = self.w.api.get("/api/me/uploads?" + urllib.parse.urlencode(params))
        except ApiError as exc:
            return self._plain_tab(exc.message)
        items = data.get("items") or []
        total = int(data.get("total", 0))
        self._uploads_total = total
        pages = max(1, (total + 29) // 30)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8, 8, 8)
        v.setSpacing(8)
        v.addWidget(lbl(f"我的投稿共 {total} 张 · 第 {self.uploads_page} / {pages} 页 · "
                        "搜索沿用广场的条件（标题/作者/标签/产物）；点卡片进详情，详情页顶部可编辑.",
                        "muted", wrap=True))

        row1 = QHBoxLayout()
        search = QLineEdit(self.uploads_q)
        search.setPlaceholderText("搜我的投稿：标题 / 作者 / 标签 / 最终产物…")
        search.setClearButtonEnabled(True)
        search.setMinimumWidth(230)
        search.setMaximumWidth(330)
        search.returnPressed.connect(lambda: self._uploads_set_filter(q=search.text().strip()))
        def _search_text_changed(text: str) -> None:
            if not text.strip() and self.uploads_q:
                self._uploads_set_filter(q="")
        search.textChanged.connect(_search_text_changed)
        row1.addWidget(search)
        row1.addWidget(button("搜索", "ghost",
                               lambda: self._uploads_set_filter(q=search.text().strip())))
        row1.addSpacing(8)
        kind_combo = QComboBox()
        for text, k in (("全部类型", ""), ("工厂蓝图", "factory"),
                        ("戴森球蓝图", "dyson_sphere"), ("机甲蓝图", "mecha")):
            kind_combo.addItem(text, k)
        kind_combo.setCurrentIndex(max(0, kind_combo.findData(self.uploads_kind)))
        kind_combo.currentIndexChanged.connect(
            lambda _i: self._uploads_set_filter(kind=kind_combo.currentData() or ""))
        row1.addWidget(kind_combo)
        row1.addWidget(lbl("排序", "muted"))
        sort_combo = QComboBox()
        for text, k in (("综合", "composite"), ("评分", "rating"),
                        ("使用数", "uses"), ("最新", "new")):
            sort_combo.addItem(text, k)
        sort_combo.setCurrentIndex(max(0, sort_combo.findData(self.uploads_sort)))
        sort_combo.currentIndexChanged.connect(
            lambda _i: self._uploads_set_filter(sort=sort_combo.currentData() or "composite"))
        row1.addWidget(sort_combo)
        row1.addWidget(button("全部重置", "ghost", self._reset_uploads_filters))
        row1.addStretch(1)
        v.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(lbl("分类", "muted"))
        cat_combo = QComboBox()
        cat_combo.setMinimumWidth(170)
        cat_combo.addItem("全部分类", "")
        for c in facets.get("categories") or []:
            cat_combo.addItem(str(c.get("name") or ""), str(c.get("name") or ""))
        if cat_combo.findData(self.uploads_category) < 0:
            self.uploads_category = ""
        cat_combo.setCurrentIndex(max(0, cat_combo.findData(self.uploads_category)))
        cat_combo.currentIndexChanged.connect(
            lambda _i: self._uploads_set_filter(category=cat_combo.currentData() or ""))
        row2.addWidget(cat_combo)
        row2.addWidget(lbl("版本", "muted"))
        ver_combo = QComboBox()
        ver_combo.setMinimumWidth(105)
        ver_combo.addItem("全部版本", "")
        for x in facets.get("versions") or []:
            ver_combo.addItem(str(x.get("name") or ""), str(x.get("name") or ""))
        if ver_combo.findData(self.uploads_version) < 0:
            self.uploads_version = ""
        ver_combo.setCurrentIndex(max(0, ver_combo.findData(self.uploads_version)))
        ver_combo.currentIndexChanged.connect(
            lambda _i: self._uploads_set_filter(version=ver_combo.currentData() or ""))
        row2.addWidget(ver_combo)
        row2.addWidget(lbl("产物", "muted"))
        product_combo = ProductChoiceButton(self.w, self.uploads_product, allow_all=True,
                                            allow_unknown=True, placeholder="全部产物")
        product_combo.setMaximumWidth(250)
        product_combo.on_change = lambda: self._uploads_set_filter(product=product_combo.value or "")
        row2.addWidget(product_combo)
        row2.addWidget(lbl("标签页", "muted"))
        tag_combo = QComboBox()
        tag_combo.addItem("全部标签", "")
        for vw in views:
            if vw.get("name"):
                tag_combo.addItem(str(vw["name"]), str(vw["name"]))
        tag_combo.setCurrentIndex(max(0, tag_combo.findData(self.uploads_tag_view)))
        tag_combo.currentIndexChanged.connect(
            lambda _i: self._uploads_set_filter(tag_view=tag_combo.currentData() or ""))
        row2.addWidget(tag_combo)
        row2.addStretch(1)
        v.addLayout(row2)

        if not items:
            v.addWidget(lbl("没找到符合条件的投稿；换个条件或清空筛选试试。" if any(
                [self.uploads_q, self.uploads_kind, self.uploads_category, self.uploads_version,
                 self.uploads_product, self.uploads_tag_view])
                else "还没有投稿。", "muted"))
        else:
            grid = QGridLayout()
            grid.setSpacing(12)
            for i, bp in enumerate(items):
                c = BlueprintCard(bp)
                c.clicked.connect(self.w.open_detail)
                grid.addWidget(c, i // 3, i % 3)
            for i in range(3):
                grid.setColumnStretch(i, 1)
            v.addLayout(grid)
        pager = QHBoxLayout()
        prevb = button("← 上一页", "ghost", lambda: self._self_uploads_go(-1))
        prevb.setEnabled(self.uploads_page > 1)
        pager.addWidget(prevb)
        pager.addWidget(lbl(f"第 {self.uploads_page} / {pages} 页", "muted"))
        nextb = button("下一页 →", "ghost", lambda: self._self_uploads_go(1))
        nextb.setEnabled(self.uploads_page < pages)
        pager.addWidget(nextb)
        pager.addStretch(1)
        v.addLayout(pager)
        v.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _uploads_set_filter(self, **changes) -> None:
        for key, value in changes.items():
            setattr(self, "uploads_" + key, value)
        self.uploads_page = 1
        self.active_tab = 2
        self.refresh()

    def _reset_uploads_filters(self) -> None:
        self.uploads_q = ""
        self.uploads_kind = ""
        self.uploads_sort = "composite"
        self.uploads_category = ""
        self.uploads_version = ""
        self.uploads_product = ""
        self.uploads_tag_view = ""
        self.uploads_page = 1
        self.active_tab = 2
        self.refresh()

    def _self_uploads_go(self, delta: int) -> None:
        pages = max(1, (self._uploads_total + 29) // 30)
        self.uploads_page = max(1, min(pages, self.uploads_page + delta))
        self.active_tab = 2
        self.refresh()

    def _self_follows_tab(self) -> QWidget:
        try:
            following = self.w.api.get(f"/api/users/{self.uid}/following").get("users") or []
            followers = self.w.api.get(f"/api/users/{self.uid}/followers").get("users") or []
        except ApiError as exc:
            return self._plain_tab(exc.message)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8, 8, 8)
        v.setSpacing(8)

        def section(title: str, users: list[dict], empty_text: str = "") -> None:
            v.addWidget(lbl(f"{title}（{len(users)}）", "h2"))
            if not users and empty_text:
                v.addWidget(lbl(empty_text, "muted"))
            for u in users:
                card = QFrame()
                card.setProperty("card", True)
                h = QHBoxLayout(card)
                h.setContentsMargins(12, 8, 12, 8)
                av = QLabel()
                av.setPixmap(make_avatar_pixmap(u, 46))
                av.setFixedSize(46, 46)
                h.addWidget(av)
                info = QVBoxLayout()
                info.addWidget(lbl(sponsor_name_html(u.get("display_name") or u.get("username") or "",
                                                  bool(u.get("sponsor_active"))), "h3"))
                lv = self.w.level_names.get(int(u.get("level") or 5), str(u.get("level") or 5))
                info.addWidget(lbl(f"@{u.get('username','')} · {lv} · "
                                   f"{u.get('author_level_name') or ''}", "muted"))
                if u.get("bio"):
                    info.addWidget(lbl(u["bio"], "muted"))
                h.addLayout(info, 1)
                h.addWidget(link_button("去主页 →",
                                        lambda uid=int(u["id"]): self.w.open_profile(uid)))
                v.addWidget(card)

        section("我关注的人", following, "还没有。去别人的主页点「关注」就能在这里看到。")
        v.addSpacing(8)
        section("关注我的人", followers)
        v.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _self_feedback_tab(self) -> QWidget:
        try:
            fb = self.w.api.get("/api/my/feedback")
        except ApiError as exc:
            return self._plain_tab(exc.message)
        return self.w.me_page._feedback_tab(fb)

    def _self_subs_tab(self) -> QWidget:
        try:
            subs = self.w.api.get("/api/me/subscriptions").get("items") or []
        except ApiError as exc:
            return self._plain_tab(exc.message)
        return self.w.me_page._subs_tab(subs)

    def _self_local_tab(self) -> QWidget:
        try:
            local = self.w.api.get("/api/local/status")
        except ApiError:
            local = None
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 8, 0, 0)
        v.addWidget(self.w.me_page._local_tab(local), 1)
        v.addWidget(button("打开完整设置（本机数据 / 迁移 / 备份）", "ghost",
                           lambda: self.w.show_page("settings")))
        return box

    @staticmethod
    def _plain_tab(text: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(lbl(text, "muted", wrap=True))
        v.addStretch(1)
        return w

    def show_message(self, text: str) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(lbl(text, "muted", wrap=True))
        lay.addStretch(1)
        self.scroll.setWidget(w)


# --------------------------------------------------------------------------- #
# 裁决（像美团的争议评审：看双方、下载、投票 + 评论）
# --------------------------------------------------------------------------- #

class SponsorListDialog(QDialog):
    """星冕赞助者名单：可搜名字/@账号，点「去主页」看人。"""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.w = window
        self.setWindowTitle("星冕赞助者名单")
        self.resize(660, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 14)
        v.setSpacing(8)
        v.addWidget(lbl("✦ 星冕赞助者名单", "h1"))
        v.addWidget(lbl("赞助是自愿支持，不是会员，不卖功能特权。名单按赞助先后排。", "muted", wrap=True))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜赞助者名字 / @账号……")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.reload)
        v.addWidget(self.search)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        host = QWidget()
        self.listv = QVBoxLayout(host)
        self.listv.setContentsMargins(0, 4, 8, 4)
        self.listv.setSpacing(8)
        self.scroll.setWidget(host)
        v.addWidget(self.scroll, 1)
        self.reload()

    def reload(self) -> None:
        while self.listv.count():
            it = self.listv.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        q = self.search.text().strip()
        try:
            data = self.w.api.get("/api/sponsors?" + urllib.parse.urlencode({"q": q}))
        except ApiError as exc:
            self.listv.addWidget(lbl(exc.message, "muted", wrap=True))
            self.listv.addStretch(1)
            return
        rows = data.get("sponsors") or []
        self.listv.addWidget(lbl(f"共 {data.get('total', len(rows))} 位星冕赞助者", "h3"))
        if not rows:
            self.listv.addWidget(lbl("没搜到这个名字的赞助者。" if q else "还没有星冕赞助者。", "muted"))
        for u in rows:
            card = QFrame()
            card.setProperty("card", True)
            h = QHBoxLayout(card)
            h.setContentsMargins(12, 8, 12, 8)
            av = QLabel()
            av.setPixmap(make_avatar_pixmap(u, 44))
            av.setFixedSize(44, 44)
            h.addWidget(av)
            info = QVBoxLayout()
            nm = lbl(sponsor_name_html(u.get("display_name") or u.get("username") or "",
                                       bool(u.get("sponsor_active"))), "h3")
            nm.setTextFormat(Qt.RichText)
            info.addWidget(nm)
            lv = self.w.level_names.get(int(u.get("level") or 5), str(u.get("level") or 5))
            info.addWidget(lbl(f"@{u.get('username', '')} · {lv} · "
                               f"{u.get('author_level_name') or ''}", "muted"))
            if u.get("bio"):
                info.addWidget(lbl(u["bio"], "muted", wrap=True))
            h.addLayout(info, 1)
            h.addWidget(link_button("去主页 →",
                                    lambda uid=int(u["id"]): (self.accept(), self.w.open_profile(uid))))
            self.listv.addWidget(card)
        self.listv.addStretch(1)


class WalletPage(QWidget):
    """积分商城：签到、积分换装扮、赞助者名单与赞助入口。"""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 18)
        self.area.setSpacing(8)

    def _set(self, widget: QWidget) -> None:
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    def refresh(self) -> None:
        u = self.w.user
        if not u:
            w = QWidget()
            v = QVBoxLayout(w)
            v.addWidget(lbl("积分商城", "h1"))
            v.addWidget(lbl("登录后可以签到、拿积分换装扮，也可以查看星冕赞助者名单。", "muted"))
            row = QHBoxLayout()
            row.addWidget(button("登录 / 注册", "primary", self.w.open_login))
            row.addWidget(button("赞助者名单 →", "ghost", self._open_sponsors))
            row.addStretch(1)
            v.addLayout(row)
            v.addStretch(1)
            self._set(w)
            return
        try:
            wallet = self.w.api.get("/api/me/wallet")
            shop = self.w.api.get("/api/shop")
        except ApiError as exc:
            QMessageBox.warning(self, "加载失败", exc.message)
            return

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 8)
        v.setSpacing(10)
        v.addWidget(lbl("积分商城", "h1"))
        v.addWidget(lbl(f"当前积分 {wallet.get('points', 0)} · "
                        f"作者等级 {wallet.get('author_level_name', '')}"
                        f" · 最高定价 {wallet.get('max_price', 1)} 积分", "h2"))

        # 作者经验条：只展示进度，不公示算法；ⓘ 悬停说明满级 Lv.10。
        exp = int(wallet.get("author_exp") or 0)
        lvl = int(wallet.get("author_level") or 1)
        exp_row = QHBoxLayout()
        exp_row.setSpacing(8)
        exp_row.addWidget(lbl("作者经验", "muted"))
        bar = QProgressBar()
        bar.setFixedHeight(18)
        bar.setTextVisible(True)
        bar.setStyleSheet(
            "QProgressBar{background-color:#0c2630;border:1px solid #1e3d48;"
            "border-radius:6px;text-align:center;color:#e7f4ef;font-size:11px;}"
            "QProgressBar::chunk{border-radius:5px;background-color:#e4c57b;}")
        if lvl >= 10:
            bar.setRange(0, 1)
            bar.setValue(1)
            bar.setFormat("Lv.10 · 已满级")
        else:
            nxt = int(economy.AUTHOR_LEVEL_THRESHOLDS[lvl])
            bar.setRange(0, max(1, nxt))
            bar.setValue(min(exp, nxt))
            bar.setFormat(f"{exp} / {nxt} 经验")
        exp_row.addWidget(bar, 1)
        info = QLabel("ⓘ")
        info.setStyleSheet("color:#e4c57b;font-size:15px;font-weight:700;")
        info.setCursor(Qt.WhatsThisCursor)
        tip_text = f"作者等级最高 Lv.10，当前 {wallet.get('author_level_name', '')} · {exp} 经验。"
        info.setToolTip(tip_text)
        bar.setToolTip(tip_text)
        exp_row.addWidget(info)
        v.addLayout(exp_row)
        if wallet.get("sponsor_active"):
            v.addWidget(lbl("✦ 你已是星冕赞助者，感谢支持。", "muted"))

        # 签到
        sign = QFrame()
        sign.setProperty("card", True)
        sl = QVBoxLayout(sign)
        sl.setContentsMargins(18, 12, 18, 12)
        sl.addWidget(lbl("每日签到", "h2"))
        sl.addWidget(lbl("每天签到 +10 积分（每天一次）。10 积分够下 10 张 1 积分的普通蓝图。",
                         "muted", wrap=True))
        if wallet.get("checked_in_today"):
            sl.addWidget(lbl("今天已经签到过了，明天再来。", "muted"))
        else:
            srow = QHBoxLayout()
            srow.addWidget(button("今天签到", "gold", self._checkin))
            srow.addStretch(1)
            sl.addLayout(srow)
        v.addWidget(sign)

        # 赞助（不是会员；没有功能特权）
        sp = QFrame()
        sp.setProperty("card", True)
        spl = QVBoxLayout(sp)
        spl.setContentsMargins(18, 12, 18, 12)
        spl.setSpacing(6)
        spl.addWidget(lbl("赞助", "h2"))
        spl.addWidget(lbl("赞助不是会员，也不卖功能特权，只是自愿支持。名字会进「星冕赞助者名单」。",
                          "muted", wrap=True))
        banner = QLabel()
        pm = QPixmap(str(asset_path("defaults/sponsor_placeholder.png")))
        if not pm.isNull():
            banner.setPixmap(pm.scaled(960, 230, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        banner.setAlignment(Qt.AlignCenter)
        spl.addWidget(banner)
        srow = QHBoxLayout()
        srow.addWidget(button("查看赞助者名单 →", "ghost", self._open_sponsors))
        srow.addWidget(button("赞助入口（筹备中）", "primary", self._open_sponsor_entry))
        srow.addStretch(1)
        spl.addLayout(srow)
        v.addWidget(sp)

        # 商城
        shopc = QFrame()
        shopc.setProperty("card", True)
        shl = QVBoxLayout(shopc)
        shl.setContentsMargins(18, 12, 18, 12)
        shl.addWidget(lbl("积分换装扮", "h2"))
        grid = QGridLayout()
        for i, it in enumerate(shop.get("items") or []):
            box = QFrame()
            bl = QVBoxLayout(box)
            bl.addWidget(lbl(f"{it.get('icon') or '🎨'}  {it.get('name')}", "h2"))
            bl.addWidget(lbl(f"{it.get('price')} 积分 · {it.get('description') or ''}", "muted", wrap=True))
            if it.get("owned"):
                eq = (u.get("equipped") or {})
                if eq.get(it.get("kind")) == it.get("code"):
                    bl.addWidget(lbl("已装备", "muted"))
                else:
                    bl.addWidget(button("装备", "ghost",
                                        lambda c=it.get("code"): self._equip(c)))
            else:
                bl.addWidget(button(f"购买（{it.get('price')} 分）", "ghost",
                                    lambda c=it.get("code"): self._buy(c)))
            grid.addWidget(box, i // 4, i % 4)
        shl.addLayout(grid)
        v.addWidget(shopc)
        v.addStretch(1)
        scroll.setWidget(host)
        self._set(scroll)

    def _checkin(self) -> None:
        try:
            r = self.w.api.post("/api/checkin", {})
            self.w.set_user(r["user"])
            QMessageBox.information(self, "签到成功", f"+{r['checkin'].get('gained', 10)} 积分，"
                                                      f"现在有 {r['checkin'].get('points', 0)} 分。")
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "签到不了", exc.message)

    def _open_sponsors(self) -> None:
        SponsorListDialog(self.w, self).exec()

    def _open_sponsor_entry(self) -> None:
        QMessageBox.information(self, "赞助入口筹备中", "赞助通道暂时还没开，先不收款。\n"
                                                        "开了会在这里和更新公告里说。")

    def _buy(self, code: str) -> None:
        try:
            r = self.w.api.post("/api/shop/buy", {"code": code})
            self.w.set_user(r["user"])
            QMessageBox.information(self, "买好了", "装扮已经进你的仓库，可以点装备了。")
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "买不了", exc.message)

    def _equip(self, code: str) -> None:
        try:
            r = self.w.api.post("/api/shop/equip", {"code": code})
            self.w.set_user(r["user"])
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "装不上", exc.message)


# --------------------------------------------------------------------------- #
# 裁决（像美团的争议评审：看双方、下载、投票 + 评论）
# --------------------------------------------------------------------------- #

class ArbitrationPage(QWidget):
    """裁决庭：照着美团「小美评审团 / 赛博判官」的公开评审来。"""

    RESULT_LABEL = {"problem": "举报成立（蓝图有问题）",
                    "ok": "举报不成立（蓝图没问题）", "void": "流局（不足 11 人 / 平票）"}

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 16)
        v.setSpacing(8)
        v.addWidget(lbl("裁决庭 · 赛博判官", "h1"))
        v.addWidget(lbl("蓝图的举报被作者申诉后，就变成公开评审：任何登录且不是当事人的用户都能当赛博判官——"
                        "看举报和作者申诉、下载原版和新版自己试、投「举报成立 / 不成立」并写判词。"
                        "评审 48 小时；满 11 位判官才开奖，多数（风纪委员 1 票记 10 票）的一边胜；"
                        "不足 11 人或平票就流局。", "muted", wrap=True))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        v.addWidget(self.scroll, 1)

    def refresh(self) -> None:
        try:
            cases = self.w.api.get("/api/arbitration").get("cases", [])
        except ApiError as exc:
            self.show_message(exc.message)
            return
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 4, 8, 8)
        v.setSpacing(10)
        if not cases:
            v.addWidget(lbl("还没有裁决案例。作者对举报有异议时，可以在「我的 → 举报与反馈」里申请裁决。",
                            "muted", wrap=True))
        for case in cases:
            v.addWidget(self._case_card(case))
        v.addStretch(1)
        self.scroll.setWidget(host)

    def _status_text(self, case: dict) -> str:
        if case.get("status") == "voting":
            dl = int(case.get("deadline_at") or 0)
            remain = max(0, dl - int(time.time()))
            if remain:
                return f"评审中 · 还剩 {remain // 3600} 小时 {(remain % 3600) // 60} 分"
            return "评审中 · 等待结算"
        result = case.get("result") or ""
        return "已结案：" + self.RESULT_LABEL.get(result, result or "已结案")

    def _case_card(self, case: dict) -> QWidget:
        card = QFrame()
        card.setProperty("card", True)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(lbl(f"赛博判官 · 案例 #{case['id']} · 《{case.get('blueprint_title') or ''}》", "h2"))
        head.addStretch(1)
        head.addWidget(lbl(self._status_text(case), "muted"))
        cl.addLayout(head)
        cl.addWidget(lbl(f"作者：{case.get('blueprint_author') or '—'} · "
                         f"举报人：{case.get('reporter_name') or '—'} · "
                         f"{fmt_time(case.get('created_at'))}", "muted"))
        if case.get("deadline_at") and case.get("status") == "voting":
            cl.addWidget(lbl("投票截止：" + fmt_time(case.get("deadline_at")), "muted"))
        if case.get("report_reason"):
            cl.addWidget(lbl(f"举报理由：{case.get('report_reason')}", "muted", wrap=True))
        if case.get("report_detail"):
            cl.addWidget(lbl(f"举报说明：{case.get('report_detail')}", "muted", wrap=True))
        appeal = (case.get("appeal_text") or "").strip()
        cl.addWidget(lbl("作者申诉：" + (appeal or "（作者没写申诉）"), "muted", wrap=True))
        row = QHBoxLayout()
        row.addWidget(link_button("查看被举报的蓝图", lambda i=int(case["blueprint_id"]): self.w.open_detail(i)))
        if case.get("new_blueprint_id"):
            row.addWidget(link_button("查看作者的新版本",
                                      lambda i=int(case["new_blueprint_id"]): self.w.open_detail(i)))
        row.addWidget(button("下载被举报版本…", "ghost",
                             lambda i=int(case["blueprint_id"]): self._save_bp(i)))
        if case.get("new_blueprint_id"):
            row.addWidget(button("下载新版本…", "ghost",
                                 lambda i=int(case["new_blueprint_id"]): self._save_bp(i)))
        row.addStretch(1)
        cl.addLayout(row)
        cl.addWidget(lbl(f"判官 {case.get('juror_count', 0)} 人 / 需要 11 人；"
                         f"加权票：举报成立 {case.get('problem_weight', 0)} · "
                         f"举报不成立 {case.get('ok_weight', 0)}", "muted"))

        votes = case.get("votes") or []
        me_id = (self.w.user or {}).get("id")
        myv = next((x for x in votes if x.get("user_id") == me_id), None)
        involved = bool(me_id and (me_id == case.get("author_id") or me_id == case.get("reporter_id")))
        if case.get("status") == "voting":
            if not self.w.user:
                cl.addWidget(lbl("登录后可以当赛博判官：投票 + 写判词。", "muted"))
            elif involved:
                cl.addWidget(lbl("你是这个案例的当事人（作者 / 举报人），可以看和下载，但不能投票。", "muted"))
            else:
                vote_row = QHBoxLayout()
                comment = QLineEdit()
                comment.setPlaceholderText("写判词：你为什么觉得举报成立 / 不成立？")
                comment.setMaximumWidth(460)
                vote_row.addWidget(comment)
                vote_row.addWidget(button("举报成立（蓝图有问题）", "danger",
                                          lambda: self._vote(case, 1, comment.text())))
                vote_row.addWidget(button("举报不成立（蓝图没问题）", "ghost",
                                          lambda: self._vote(case, -1, comment.text())))
                vote_row.addStretch(1)
                cl.addLayout(vote_row)
                if myv:
                    cl.addWidget(lbl(("你投了：" + ("举报成立" if int(myv.get("vote", 0)) > 0
                                                   else "举报不成立")
                                      + (" · 权重 10 票" if int(myv.get("weight", 1)) == 10 else "")
                                      + "（截止前可以改票）"), "muted"))
        for vv in votes:
            if not (vv.get("comment") or "").strip():
                continue
            lvl = int(vv.get("user_level") or 5)
            title = self.w.level_names.get(lvl, str(lvl))
            extra = " · 10 票" if int(vv.get("weight", 1)) == 10 else ""
            cl.addWidget(lbl(f"判官 {sponsor_name_html(vv.get('user_name') or '', bool(vv.get('sponsor_active')))}"
                             f"【{title}{extra}】：{_html_escape(vv.get('comment') or '')}",
                             "muted", wrap=True))
        if case.get("status") == "voting" and self.w.user and permissions.is_admin(self.w.user):
            ar = QHBoxLayout()
            ar.addStretch(1)
            ar.addWidget(button("管理员：立即按现有票数结案", "ghost",
                               lambda: self._admin_settle(case)))
            cl.addLayout(ar)
        return card

    def _vote(self, case: dict, vote: int, comment: str) -> None:
        if not self.w.ensure_login():
            return
        try:
            self.w.api.post(f"/api/arbitration/{case['id']}/vote",
                            {"vote": vote, "comment": comment})
        except ApiError as exc:
            QMessageBox.warning(self, "没投上", exc.message)
            return
        pos = self.scroll.verticalScrollBar().value()
        self.refresh()
        self.scroll.verticalScrollBar().setValue(pos)

    def _admin_settle(self, case: dict) -> None:
        if QMessageBox.question(self, "立即结案", "按现有票数结案（测试 / 人工介入用）？") != QMessageBox.Yes:
            return
        try:
            self.w.api.post(f"/api/admin/arbitration/{case['id']}/settle", {})
        except ApiError as exc:
            QMessageBox.warning(self, "结不了案", exc.message)
            return
        self.refresh()

    def _save_bp(self, bp_id: int) -> None:
        try:
            bp = self.w.api.blueprint(bp_id)
            data = self.w.api.get_raw(f"/api/blueprints/{bp_id}/download")
        except ApiError as exc:
            QMessageBox.warning(self, "下载失败", exc.message)
            return
        ext = ".mecha" if bp.get("kind") == "mecha" else ".txt"
        name = f"{bp.get('author_name') or '佚名'} - {bp.get('title') or '蓝图'}{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "保存裁决蓝图", name,
                                              f"蓝图 (*{ext});;所有文件 (*)")
        if not path:
            return
        try:
            Path(path).write_bytes(data)
            self.w.statusBar().showMessage("已保存：" + path, 4000)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def show_message(self, text: str) -> None:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 40, 0, 0)
        lab = lbl(text, "muted", wrap=True)
        lab.setAlignment(Qt.AlignCenter)
        lay.addWidget(lab)
        self.scroll.setWidget(host)


# --------------------------------------------------------------------------- #
# 设置
# --------------------------------------------------------------------------- #

class SettingsPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 18)
        self.area.setSpacing(8)

    def _set(self, widget: QWidget) -> None:
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    def refresh(self) -> None:
        u = self.w.user
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 8)
        v.setSpacing(10)
        v.addWidget(lbl("设置", "h1"))
        v.addWidget(lbl("账号、本机数据、版本信息。", "muted"))

        # -------- 账号
        acc = QFrame()
        acc.setProperty("card", True)
        al = QVBoxLayout(acc)
        al.setContentsMargins(18, 14, 18, 14)
        al.setSpacing(8)
        al.addWidget(lbl("账号", "h2"))
        if not u:
            al.addWidget(lbl("先登录，才能改用户名和密码。", "muted"))
            row = QHBoxLayout()
            row.addWidget(button("登录 / 注册", "primary", self.w.open_login))
            row.addStretch(1)
            al.addLayout(row)
        else:
            al.addWidget(lbl(f"@{u.get('username', '')} · {u.get('display_name', '')} · "
                             f"{self.w.level_name_of(u)}", "muted"))
            avrow = QHBoxLayout()
            avlab = QLabel()
            avlab.setPixmap(make_avatar_pixmap(u, 64))
            avlab.setFixedSize(64, 64)
            avrow.addWidget(avlab)
            avrow.addWidget(button("上传头像…", "ghost", self._pick_avatar))
            for _i in (1, 2, 3):
                avrow.addWidget(button(f"默认头像 {_i}", "ghost",
                                      lambda i=_i: self._set_default_avatar(i)))
            avrow.addStretch(1)
            al.addLayout(avrow)
            row = QHBoxLayout()
            row.addWidget(lbl("用户名", "muted"))
            disp = QLineEdit(u.get("display_name") or "")
            disp.setMaximumWidth(280)
            row.addWidget(disp)
            buid = QLineEdit(u.get("bilibili_uid") or "")
            buid.setPlaceholderText("只填 B站 UID 纯数字")
            buid.setMaximumWidth(160)
            row.addWidget(lbl("B站 UID", "muted"))
            row.addWidget(buid)
            bio = QLineEdit(u.get("bio") or "")
            bio.setPlaceholderText("签名（别人能在你的主页看到）")
            bio.setMaximumWidth(260)
            row.addWidget(bio)
            row.addWidget(button("保存用户名 / 签名", "ghost",
                                 lambda: self._save_profile(disp, bio, buid)))
            row.addStretch(1)
            al.addLayout(row)
            al.addWidget(lbl("B 站只认 UID 纯数字，主页链接自动生成；别的地址写不进去。", "muted"))
            al.addWidget(link_button("我的个人主页 →",
                                     lambda: self.w.open_profile(int(u["id"]))))
            al.addWidget(lbl("登录状态：本机会记住登录（30 天）。要换号或注销，点左下角「退出登录」。", "muted"))
            row = QHBoxLayout()
            oldp = QLineEdit()
            oldp.setEchoMode(QLineEdit.Password)
            oldp.setPlaceholderText("原密码")
            oldp.setMaximumWidth(180)
            newp = QLineEdit()
            newp.setEchoMode(QLineEdit.Password)
            newp.setPlaceholderText("新密码（至少 6 位）")
            newp.setMaximumWidth(180)
            newp2 = QLineEdit()
            newp2.setEchoMode(QLineEdit.Password)
            newp2.setPlaceholderText("再输一遍新密码")
            newp2.setMaximumWidth(180)
            row.addWidget(oldp)
            row.addWidget(newp)
            row.addWidget(newp2)
            row.addWidget(button("修改密码", "ghost",
                                 lambda: self._change_password(oldp, newp, newp2)))
            row.addStretch(1)
            al.addLayout(row)
            al.addWidget(lbl("改密码后，别的设备上的登录会失效；本机还是登录状态。", "muted"))
        v.addWidget(acc)

        # -------- 本机 / 数据
        try:
            local = self.w.api.get("/api/local/status")
        except ApiError:
            local = None
        dat = QFrame()
        dat.setProperty("card", True)
        dl = QVBoxLayout(dat)
        dl.setContentsMargins(18, 14, 18, 14)
        dl.setSpacing(8)
        dl.addWidget(lbl("本机数据", "h2"))
        p = QLabel(str(self.w.data_dir))
        p.setProperty("role", "path")
        p.setWordWrap(True)
        p.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dl.addWidget(p)
        row = QHBoxLayout()
        row.addWidget(button("打开数据目录", "ghost",
                             lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.w.data_dir)))))
        row.addWidget(button("备份数据库…", "ghost", self._backup_db))
        row.addStretch(1)
        dl.addLayout(row)
        if local:
            loc = local.get("location") or {}
            pg = loc.get("game_dir") or loc.get("game_detected") or ""
            dl.addWidget(lbl(f"当前蓝图目录：{loc.get('blueprint_dir', '—')}", "muted", wrap=True))
            dl.addWidget(lbl("戴森球一键应用插件：" +
                             ("已装" if dysonmod.is_plugin_installed(pg) else "未装"), "muted"))
        dl.addWidget(lbl("数据都在本机：SQLite 数据库 + uploads 文件夹。没有联网上传。", "muted"))
        v.addWidget(dat)

        # -------- 关于
        ab = QFrame()
        ab.setProperty("card", True)
        bl = QVBoxLayout(ab)
        bl.setContentsMargins(18, 14, 18, 14)
        bl.setSpacing(4)
        bl.addWidget(lbl("关于", "h2"))
        bl.addWidget(lbl(f"DSP 蓝图库 v{__version__} · 戴森球计划蓝图管理平台 · 桌面版", "muted"))
        bl.addWidget(lbl("数据目录、迁移撤销、插件说明都放在项目的 docs 文件夹里。", "muted"))
        v.addWidget(ab)
        v.addStretch(1)
        scroll.setWidget(host)
        self._set(scroll)

    def _save_profile(self, edit: QLineEdit, bio: QLineEdit | None = None,
                      buid: QLineEdit | None = None) -> None:
        try:
            body = {"display_name": edit.text().strip()}
            if bio is not None:
                body["bio"] = bio.text().strip()
            if buid is not None:
                body["bilibili_uid"] = buid.text().strip()
            r = self.w.api.post("/api/account/profile", body)
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)
            return
        self.w.set_user(r["user"])
        self.w.statusBar().showMessage("用户名改好了", 3000)
        self.refresh()

    def _set_default_avatar(self, n: int) -> None:
        try:
            r = self.w.api.post("/api/account/avatar", {"avatar": f"default:{n}"})
            self.w.set_user(r["user"])
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "换不了头像", exc.message)

    def _pick_avatar(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择头像", "", "图片 (*.png *.jpg *.jpeg *.gif *.webp);;所有文件 (*)")
        if not path:
            return
        p = Path(path)
        try:
            data = p.read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "读不了", str(exc))
            return
        if len(data) > 700_000:
            QMessageBox.information(self, "文件太大", "头像压到 700KB 以内再传。")
            return
        ext = p.suffix.lower().lstrip(".")
        mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif",
                "webp": "webp"}.get(ext)
        if not mime:
            QMessageBox.information(self, "格式不对", "头像用 PNG / JPG / GIF / WebP。")
            return
        avatar = "data:image/" + mime + ";base64," + base64.b64encode(data).decode("ascii")
        try:
            r = self.w.api.post("/api/account/avatar", {"avatar": avatar})
            self.w.set_user(r["user"])
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "换不了头像", exc.message)

    def _change_password(self, oldp: QLineEdit, newp: QLineEdit, newp2: QLineEdit) -> None:
        if newp.text() != newp2.text():
            QMessageBox.information(self, "密码不一样", "两次输入的新密码不一样。")
            return
        try:
            self.w.api.post("/api/account/password", {
                "old_password": oldp.text(), "new_password": newp.text()})
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)
            return
        oldp.clear()
        newp.clear()
        newp2.clear()
        QMessageBox.information(self, "改好了", "密码改好了；本机还是登录状态。")

    def _backup_db(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(
            self, "备份数据库", str(self.w.data_dir / "dspm-backup.db"),
            "SQLite 数据库 (*.db);;所有文件 (*.*)")
        if not dest:
            return
        try:
            src = sqlite3.connect(self.w.data_dir / "dspm.db")
            dst = sqlite3.connect(dest)
            with dst:
                src.backup(dst)
            dst.close()
            src.close()
            QMessageBox.information(self, "备份好了", f"备份到了：\n{dest}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "备份失败", str(exc))


# --------------------------------------------------------------------------- #
# 管理（上传邀请码 / 用户 / 蓝图）—— 单独窗口，只有管理员能打开
# --------------------------------------------------------------------------- #


class BlueprintEditDialog(QDialog):
    """管理员改一张蓝图（标题、作者、分类、标签、描述、类型、状态）。"""

    def __init__(self, parent, bp: dict):
        super().__init__(parent)
        self.setWindowTitle(f"编辑蓝图 #{bp.get('id')}")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit(bp.get("title") or "")
        self.author = QLineEdit(bp.get("author_name") or "")
        self.category = QLineEdit(bp.get("category_path") or bp.get("category") or "")
        self.category.setPlaceholderText("竖杠命名的原目录：D-糖/F-白糖")
        self.tags = QLineEdit(",".join(bp.get("tags_list") or []))
        self.kind = QComboBox()
        for k, text in KIND_OPTIONS:
            self.kind.addItem(text.replace("蓝图", ""), k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(bp.get("kind") or "factory")))
        self.status = QComboBox()
        self.status.addItem("已发布", "published")
        self.status.addItem("已下架", "hidden")
        self.status.setCurrentIndex(max(0, self.status.findData(bp.get("status") or "published")))
        self.desc = QPlainTextEdit(bp.get("description") or "")
        self.desc.setMinimumHeight(120)
        form.addRow("标题", self.title)
        form.addRow("作者", self.author)
        form.addRow("分类路径", self.category)
        form.addRow("标签（逗号分隔）", self.tags)
        form.addRow("类型", self.kind)
        form.addRow("状态", self.status)
        form.addRow("说明", self.desc)
        v.addLayout(form)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("取消", "ghost", self.reject))
        row.addWidget(button("保存", "primary", self.accept))
        v.addLayout(row)

    def values(self) -> dict:
        return {
            "title": self.title.text().strip(),
            "author_name": self.author.text().strip(),
            "category_path": self.category.text().strip(),
            "tags": self.tags.text().strip(),
            "kind": self.kind.currentData(),
            "status": self.status.currentData(),
            "description": self.desc.toPlainText().strip(),
        }


class _NumItem(QTableWidgetItem):
    """让「权限等级 / 首次登录 / ID」按数字排，不是按字符串。"""

    def __lt__(self, other):
        a = self.data(Qt.UserRole)
        b = other.data(Qt.UserRole)
        try:
            return float(a) < float(b)
        except (TypeError, ValueError):
            return super().__lt__(other)


class AdminPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self.new_code: str | None = None
        self.admin_q = ""
        self.level_names = dict(permissions.DEFAULT_LEVEL_NAMES)
        self.is_top = permissions.is_top(window.user)
        self.tab_index = 0
        self.user_sort_col = 0
        self.user_sort_order = Qt.AscendingOrder
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 18)
        self.area.setSpacing(8)

    def _set(self, widget: QWidget) -> None:
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    def refresh(self) -> None:
        u = self.w.user
        if not permissions.is_admin(u):
            w = QWidget()
            v = QVBoxLayout(w)
            v.addWidget(lbl("管理", "h1"))
            v.addWidget(lbl("只有管理员能看。", "muted"))
            v.addStretch(1)
            self._set(w)
            return
        try:
            invites = self.w.api.get("/api/admin/invites")["invites"]
            users = self.w.api.get("/api/admin/users")["users"]
            lvs = self.w.api.get("/api/levels")["levels"]
            self.level_names = {int(x["level"]): x["name"] for x in lvs}
            self.is_top = permissions.is_top(u)
            reports = self.w.api.get("/api/admin/reports")["reports"]
            qq = urllib.parse.urlencode({"all": 1, "page_size": 100, "sort": "new",
                                         "q": self.admin_q})
            bps = self.w.api.get("/api/blueprints?" + qq)
        except ApiError as exc:
            QMessageBox.warning(self, "管理数据加载失败", exc.message)
            return

        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(lbl("管理端", "h1"))
        v.addWidget(lbl("仅管理员。这里管全站的蓝图库（改标题 / 分类 / 作者 / 上下架）和作者账号。", "muted"))
        tabs = QTabWidget()
        tabs.addTab(self._users_tab(users), f"用户 ({len(users)})")
        tabs.addTab(self._blueprints_tab(bps.get("items", [])), f"蓝图 ({bps.get('total', 0)})")
        tabs.addTab(self._reports_tab(reports), f"举报与反馈 ({len(reports)})")
        tabs.addTab(self._invites_tab(invites), f"上传邀请码 ({len(invites)})")
        tabs.setCurrentIndex(max(0, min(self.tab_index, tabs.count() - 1)))
        tabs.currentChanged.connect(self._remember_tab)
        v.addWidget(tabs, 1)
        self._set(w)

    def _remember_tab(self, index: int) -> None:
        self.tab_index = int(index)

    # ----- invites

    def _invites_tab(self, invites: list[dict]) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 10, 4, 4)
        v.setSpacing(8)
        v.addWidget(lbl("上传邀请码只用来开上传资格，不是注册用的。一个码只能用一次。", "muted", wrap=True))

        form = QHBoxLayout()
        note_edit = QLineEdit()
        note_edit.setPlaceholderText("给谁用 / 备注")
        note_edit.setMaximumWidth(240)
        expiry = QComboBox()
        expiry.setFixedWidth(120)
        for text, val in (("永久", 0), ("7 天", 7), ("30 天", 30), ("90 天", 90), ("自定义…", -1)):
            expiry.addItem(text, val)
        expiry.setCurrentIndex(0)
        expiry.setToolTip("默认永久。可以选 7 / 30 / 90 天，或选「自定义…」手输天数。")
        custom_days = QSpinBox()
        custom_days.setRange(1, 3650)
        custom_days.setValue(30)
        custom_days.setSuffix(" 天")
        custom_days.setVisible(False)

        def sync_expiry() -> None:
            custom_days.setVisible(expiry.currentData() == -1)

        def chosen_days() -> int:
            val = expiry.currentData()
            if val == -1:
                return int(custom_days.value())
            return int(val)  # 0 = 永久

        expiry.currentIndexChanged.connect(lambda _i: sync_expiry())
        form.addWidget(note_edit)
        form.addWidget(expiry)
        form.addWidget(custom_days)
        form.addWidget(button("生成上传邀请码", "primary", lambda: self._create_invite(note_edit, chosen_days)))
        form.addStretch(1)
        v.addLayout(form)
        v.addWidget(lbl("默认永久。选「自定义…」可以自己填天数（1~3650）。", "muted"))

        if self.new_code:
            bar = QHBoxLayout()
            cl = QLabel(self.new_code)
            cl.setProperty("role", "code")
            cl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            bar.addWidget(cl)
            bar.addWidget(button("复制", "ghost", lambda: self._copy(self.new_code or "")))
            bar.addStretch(1)
            v.addLayout(bar)
            v.addWidget(lbl("新码只在这里显眼地放一次；下面表格里也能翻到。", "muted"))

        table = QTableWidget(len(invites), 4)
        table.setHorizontalHeaderLabels(["邀请码", "备注", "状态", "创建"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, inv in enumerate(invites):
            table.setItem(i, 0, QTableWidgetItem(inv["code"]))
            table.setItem(i, 1, QTableWidgetItem(inv.get("note") or ""))
            if inv.get("used_by"):
                stt = "已用 · " + (inv.get("used_by_name") or "")
            elif not inv.get("expires_at"):
                stt = "没用 · 永久"
            elif inv["expires_at"] < __import__("time").time():
                stt = "已过期"
            else:
                stt = "没用 · 到 " + fmt_date(inv["expires_at"])
            table.setItem(i, 2, QTableWidgetItem(stt))
            table.setItem(i, 3, QTableWidgetItem(fmt_date(inv.get("created_at"))))
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        v.addWidget(table, 1)

        revoke = button("删除选中的未用邀请码", "danger", lambda: self._revoke_selected(table))
        v.addWidget(revoke)
        return w

    def _create_invite(self, note_edit: QLineEdit, get_days) -> None:
        try:
            days_val = int(get_days() or 0)
            r = self.w.api.post("/api/admin/invites", {
                "note": note_edit.text().strip(),
                "expires_days": days_val if days_val else None,
            })
            self.new_code = r["code"]
            self.w.statusBar().showMessage("上传邀请码生成好了：" + r["code"], 6000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "生成失败", exc.message)

    def _copy(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self.w.statusBar().showMessage("已复制：" + text, 3000)

    def _revoke_selected(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个没用的邀请码。")
            return
        code = table.item(row, 0).text()
        try:
            self.w.api.delete("/api/admin/invites/" + code)
            self.w.statusBar().showMessage("删了：" + code, 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "删不了", exc.message)

    # ----- users

    def _users_tab(self, users: list[dict]) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 10, 4, 4)
        table = QTableWidget(len(users), 7)
        table.setHorizontalHeaderLabels(["ID", "登录账号", "用户名", "权限等级", "上传资格", "首次登录", "认领"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, u in enumerate(users):
            idit = _NumItem(str(u["id"]))
            idit.setData(Qt.UserRole, int(u["id"]))
            table.setItem(i, 0, idit)
            table.setItem(i, 1, QTableWidgetItem(u["username"]))
            user_display = u.get("display_name") or ""
            if int(u.get("sponsor_since") or 0) > 0:
                user_display += "  ✦ 星冕赞助者"
            table.setItem(i, 2, QTableWidgetItem(user_display))
            lvl = int(u.get("level") or 5)
            lvel = _NumItem(f"{lvl} · {self.level_names.get(lvl, '')}")
            lvel.setData(Qt.UserRole, lvl)
            table.setItem(i, 3, lvel)
            table.setItem(i, 4, QTableWidgetItem("有" if (u.get("can_upload") or lvl <= 2) else "无"))
            fl = u.get("first_login_at")
            flit = _NumItem(fmt_date(fl) if fl else "未登录过")
            flit.setData(Qt.UserRole, int(fl) if fl else 0)
            table.setItem(i, 5, flit)
            if u.get("is_author"):
                cl = "已认领" if u.get("claimed_at") else "未认领"
            else:
                cl = "—"
            table.setItem(i, 6, QTableWidgetItem(cl))
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        for c in range(7):
            if c != 2:
                table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        table.setSortingEnabled(True)
        table.sortItems(self.user_sort_col, self.user_sort_order)
        table.horizontalHeader().sortIndicatorChanged.connect(self._on_user_sort)
        table.cellClicked.connect(lambda r, c, tt=table: self._user_cell_clicked(tt, r, c))
        v.addWidget(table, 1)
        row = QHBoxLayout()
        row.addWidget(button("给选中用户开上传资格", "ghost", lambda: self._set_upload(table, True)))
        row.addWidget(button("收回选中用户的上传资格", "danger", lambda: self._set_upload(table, False)))
        row.addWidget(button("新建作者账号…", "primary", self._new_user))
        row.addWidget(button("改用户名…", "ghost", lambda: self._rename_user(table)))
        row.addWidget(button("重置密码…", "ghost", lambda: self._reset_user_password(table)))
        row.addWidget(button("查看账号密码…", "ghost", self._view_credentials))
        row.addWidget(button("分享账号…", "ghost", lambda: self._share_user(table)))
        row.addWidget(button("调积分…", "ghost", lambda: self._adjust_points(table)))
        row.addWidget(button("设为赞助者…", "ghost", lambda: self._set_sponsor(table, True)))
        row.addWidget(button("取消赞助者", "ghost", lambda: self._set_sponsor(table, False)))
        if self.is_top:
            row.addWidget(button("等级名称…", "ghost", self._edit_level_names))
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(lbl("1 天尊（最高）/ 2 管理员（能进管理端）/ 3 风纪委员 / 4 认证成员 / 5 普通用户 / 6 游客。"
                        "点权限等级那格可以直接改（只有天尊能）；表头可以点着排序。"
                        "「首次登录」没登录过的就写未登录过。", "muted", wrap=True))
        return w

    def _set_upload(self, table: QTableWidget, on: bool) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        try:
            self.w.api.post(f"/api/admin/users/{uid}/upload", {"can_upload": on})
            self.w.statusBar().showMessage("上传资格已更新", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _new_user(self) -> None:
        username, ok = QInputDialog.getText(self, "新建作者账号", "用户名（2~24 个字，中文/字母/数字/_/-）：")
        if not ok or not username.strip():
            return
        display, ok = QInputDialog.getText(self, "新建作者账号", "用户名 / 署名（显示的名字）：", text=username.strip())
        if not ok:
            return
        pwd, ok = QInputDialog.getText(self, "新建作者账号", "初始密码（至少 6 位）：")
        if not ok or not pwd:
            return
        try:
            self.w.api.post("/api/admin/users", {"username": username.strip(),
                                                  "display_name": display.strip(),
                                                  "password": pwd, "can_upload": True})
            self.w.statusBar().showMessage("作者账号建好了：" + username.strip(), 4000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "建不了", exc.message)

    def _rename_user(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        name, ok = QInputDialog.getText(self, "改用户名", "新的用户名：",
                                         text=table.item(row, 2).text())
        if not ok or not name.strip():
            return
        try:
            self.w.api.post(f"/api/admin/users/{uid}/edit", {"display_name": name.strip()})
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _reset_user_password(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        pwd, ok = QInputDialog.getText(self, "重置密码", f"给 @{table.item(row, 1).text()} 设置新密码：")
        if not ok or not pwd:
            return
        try:
            self.w.api.post(f"/api/admin/users/{uid}/edit", {"password": pwd})
            QMessageBox.information(self, "改好了", "密码重置好了。")
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _on_user_sort(self, col: int, order: int) -> None:
        self.user_sort_col = int(col)
        self.user_sort_order = order

    def _user_cell_clicked(self, table: QTableWidget, row: int, col: int) -> None:
        if col == 3:
            self._set_level(table, row)

    def _set_level(self, table: QTableWidget, row: int | None = None) -> None:
        if not self.is_top:
            QMessageBox.information(self, "权限等级", "只有天尊能改别人的权限等级。")
            return
        row = table.currentRow() if row is None else int(row)
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        try:
            cur = int((table.item(row, 3).text() or "5").split(" ")[0])
        except (ValueError, AttributeError):
            cur = 5
        items = [f"{lvl} · {self.level_names.get(lvl, '')}" for lvl in range(1, 7)]
        text, ok = QInputDialog.getItem(
            self, "设置权限等级", f"@{table.item(row, 1).text()} 的权限：", items,
            max(0, min(5, cur - 1)), False)
        if not ok:
            return
        try:
            lvl = int(text.split(" ")[0])
            self.w.api.post(f"/api/admin/users/{uid}/level", {"level": lvl})
            self.w.statusBar().showMessage("权限等级改好了", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _edit_level_names(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("改权限等级名称")
        box = QVBoxLayout(dlg)
        box.addWidget(lbl("六个等级的名字都可以改（1 级最高）。只有天尊能改。", "muted"))
        form = QFormLayout()
        edits = {}
        for i in range(1, 7):
            e = QLineEdit(self.level_names.get(i, ""))
            e.setMaxLength(16)
            form.addRow(f"{i} 级", e)
            edits[i] = e
        box.addLayout(form)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("取消", "ghost", dlg.reject))
        row.addWidget(button("保存", "primary", dlg.accept))
        box.addLayout(row)
        if dlg.exec() != QDialog.Accepted:
            return
        names = {str(i): edits[i].text().strip() for i in range(1, 7)}
        try:
            self.w.api.post("/api/admin/level-names", {"names": names})
            try:
                self.w.main._load_levels()
                self.w.main.sidebar.refresh_user()
            except Exception:
                pass
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _view_credentials(self) -> None:
        try:
            users = self.w.api.get("/api/admin/users")["users"]
        except ApiError as exc:
            QMessageBox.warning(self, "打不开", exc.message)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("账号密码一览")
        dlg.setMinimumSize(720, 520)
        v = QVBoxLayout(dlg)
        v.addWidget(lbl("改名 / 重设密码 / 新建账号之后，这里的密码会跟着更新。"
                        "没记录的是从旧版本沿用、只能重设一次。", "muted", wrap=True))
        text = QPlainTextEdit()
        text.setReadOnly(True)
        lines = ["登录账号\t密码\t用户名 / 署名\t权限等级\t认领"]
        for u in users:
            pwd = u.get("initial_password") or "（没有记录，点重置密码）"
            lvl = int(u.get("level") or 5)
            cl = "已认领" if u.get("claimed_at") else ("未认领" if u.get("is_author") else "—")
            lines.append(f"{u['username']}\t{pwd}\t{u.get('display_name', '')}\t"
                         f"{lvl} {self.level_names.get(lvl, '')}\t{cl}")
        text.setPlainText("\n".join(lines))
        v.addWidget(text, 1)
        row = QHBoxLayout()
        row.addWidget(button("复制全部", "ghost",
                             lambda: QGuiApplication.clipboard().setText(text.toPlainText())))
        row.addStretch(1)
        row.addWidget(button("关闭", "primary", dlg.accept))
        v.addLayout(row)
        dlg.exec()

    def _share_user(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个要分享的账号。")
            return
        uid = int(table.item(row, 0).text())
        try:
            users = self.w.api.get("/api/admin/users")["users"]
            u = next(x for x in users if int(x["id"]) == uid)
        except (ApiError, StopIteration) as exc:
            QMessageBox.warning(self, "分享失败", str(exc))
            return
        pwd = u.get("initial_password") or ""
        if not pwd:
            QMessageBox.information(self, "没有初始密码",
                                    "这个账号没有记录初始密码，先点「重置密码…」。")
            return
        name = u.get("display_name") or u["username"]
        share_text = (
            "【DSP 蓝图库】账号分享\n"
            f"用户名：{u['username']}\n密码：{pwd}\n\n"
            "登录后请到「设置」里改密码。")
        try:
            from html import escape as _esc
            share_dir = Path(self.w.main.data_dir) / "share"
            share_dir.mkdir(parents=True, exist_ok=True)
            html_path = share_dir / f"账号卡-{u['username']}.html"
            html_path.write_text(
                "<!doctype html><meta charset='utf-8'><title>DSP 蓝图库账号</title>"
                "<body style='font-family:Microsoft YaHei;background:#0b1525;color:#e6eefb;"
                "padding:40px'><h1>DSP 蓝图库 · 账号分享</h1>"
                + "<p style='font-size:20px'>用户名：<b>" + _esc(u["username"]) + "</b></p>"
                + "<p style='font-size:20px'>密码：<b>" + _esc(pwd) + "</b></p>"
                + "<p>用户名：" + _esc(name) + "　权限等级：" + _esc(
                    self.level_names.get(int(u.get("level") or 5), "")) + "</p>"
                + "<p>登录后请到「设置」里改密码。这个文件就是账号卡，别乱传。</p></body>",
                encoding="utf-8")
            QGuiApplication.clipboard().setText(
                share_text + "\n账号卡：" + html_path.as_uri())
            QMessageBox.information(
                self, "分享账号",
                "分享文案已复制到剪贴板。\n\n"
                f"还生成了一个本地账号卡（自己双击就能看）：\n{html_path}\n\n"
                "这个软件现在没有公网服务器，所以没有别人点开就能用的网址；"
                "把账号卡的 HTML 文件一起发过去就行。")
        except OSError as exc:
            QMessageBox.warning(self, "分享失败", str(exc))

    def _adjust_points(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        txt, ok = QInputDialog.getText(self, "调积分",
                                       f"给 @{table.item(row, 1).text()} 加多少积分？（负数就是减）")
        if not ok or not txt.strip():
            return
        try:
            delta = int(txt.strip())
        except ValueError:
            QMessageBox.warning(self, "不对", "积分要是整数。")
            return
        try:
            self.w.api.post(f"/api/admin/users/{uid}/points", {"delta": delta,
                                                                "reason": "管理员调整"})
            self.refresh()
            self.w.statusBar().showMessage("积分调好了", 3000)
        except ApiError as exc:
            QMessageBox.warning(self, "调不了", exc.message)

    def _set_sponsor(self, table: QTableWidget, on: bool) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        name = table.item(row, 2).text()
        verb = "设为星冕赞助者" if on else "取消赞助者"
        if QMessageBox.question(self, verb, f"{verb}：{name}？\n"
                                                "这只是一个荣誉称号，没有会员/付费特权。") != QMessageBox.Yes:
            return
        try:
            self.w.api.post(f"/api/admin/users/{uid}/sponsor", {"on": on})
            self.refresh()
            self.w.statusBar().showMessage("赞助者名单已更新", 3000)
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    # ----- blueprints

    def _blueprints_tab(self, bps: list[dict]) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 10, 4, 4)
        sr = QHBoxLayout()
        self.bp_search = QLineEdit(self.admin_q)
        self.bp_search.setPlaceholderText("搜蓝图 / 作者 / 标签，然后回车（只显示前 100 条）")
        self.bp_search.setClearButtonEnabled(True)
        self.bp_search.returnPressed.connect(
            lambda: self._set_bp_search(self.bp_search.text()))
        def _bp_search_changed(text: str) -> None:
            if not text.strip() and self.admin_q:
                self._set_bp_search("")
        self.bp_search.textChanged.connect(_bp_search_changed)
        sr.addWidget(self.bp_search, 1)
        sr.addWidget(button("搜索", "ghost",
                            lambda: self._set_bp_search(self.bp_search.text())))
        sr.addWidget(button("全部重置", "ghost",
                            lambda: self._set_bp_search("")))
        v.addLayout(sr)
        table = QTableWidget(len(bps), 7)
        table.setHorizontalHeaderLabels(["ID", "标题", "类型", "作者", "状态", "评分", "使用"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, bp in enumerate(bps):
            table.setItem(i, 0, QTableWidgetItem(str(bp["id"])))
            ti = QTableWidgetItem(bp.get("title") or "")
            ti.setData(Qt.UserRole, bp)
            table.setItem(i, 1, ti)
            table.setItem(i, 2, QTableWidgetItem(kind_label(bp.get("kind"))))
            table.setItem(i, 3, QTableWidgetItem(bp.get("author_name") or ""))
            table.setItem(i, 4, QTableWidgetItem("已发布" if bp.get("status") == "published" else "已下架"))
            table.setItem(i, 5, QTableWidgetItem(
                f"{float(bp['avg_rating']):.2f}" if bp.get("rating_count") else "—"))
            table.setItem(i, 6, QTableWidgetItem(str(bp.get("use_count", 0))))
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for c in (0, 2, 3, 4, 5, 6):
            table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        v.addWidget(table, 1)
        row = QHBoxLayout()
        row.addWidget(button("编辑选中蓝图…", "ghost", lambda: self._edit_blueprint(table)))
        row.addWidget(button("改选中蓝图的作者…", "ghost", lambda: self._edit_author(table)))
        row.addWidget(button("下架 / 上架选中的蓝图", "ghost", lambda: self._toggle_status(table)))
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _set_bp_search(self, q: str) -> None:
        self.admin_q = q.strip()
        self.refresh()

    def _selected_bp(self, table: QTableWidget) -> dict | None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一张蓝图。")
            return None
        return table.item(row, 1).data(Qt.UserRole)

    def _edit_author(self, table: QTableWidget) -> None:
        bp = self._selected_bp(table)
        if not bp:
            return
        name, ok = QInputDialog.getText(self, "改作者", "新的作者名：", text=bp.get("author_name") or "")
        if not ok or not name.strip():
            return
        try:
            self.w.api.post(f"/api/admin/blueprints/{bp['id']}/author", {"author_name": name.strip()})
            self.w.statusBar().showMessage("作者改了", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _edit_blueprint(self, table: QTableWidget) -> None:
        bp = self._selected_bp(table)
        if not bp:
            return
        dlg = BlueprintEditDialog(self, bp)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            self.w.api.post(f"/api/admin/blueprints/{bp['id']}/edit", dlg.values())
            self.w.statusBar().showMessage("蓝图改好了", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _toggle_status(self, table: QTableWidget) -> None:
        bp = self._selected_bp(table)
        if not bp:
            return
        new = "hidden" if bp.get("status") == "published" else "published"
        try:
            self.w.api.post(f"/api/admin/blueprints/{bp['id']}/status", {"status": new})
            self.w.statusBar().showMessage("已下架" if new == "hidden" else "已上架", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    # ----- reports

    def _reports_tab(self, reports: list[dict]) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 10, 4, 4)
        v.addWidget(lbl("风纪委员（3 级）的举报排最上面，标成「最高级举报」；普通用户（5 级）的举报排后面。",
                        "muted", wrap=True))
        if not reports:
            v.addWidget(lbl("没有待处理的举报。", "muted"))
            v.addStretch(1)
            return w
        table = QTableWidget(len(reports), 7)
        table.setHorizontalHeaderLabels(["优先级", "举报人", "等级", "蓝图", "理由", "说明", "时间"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, rep in enumerate(reports):
            lvl = int(rep.get("reporter_level") or 5)
            pr = "★ 风纪委员·最高级" if lvl == 3 else ("管理员" if lvl <= 2 else "普通")
            it = QTableWidgetItem(pr)
            it.setData(Qt.UserRole, rep["id"])
            table.setItem(i, 0, it)
            table.setItem(i, 1, QTableWidgetItem(rep.get("reporter_name") or ""))
            table.setItem(i, 2, QTableWidgetItem(f"{lvl} · {self.level_names.get(lvl, '')}"))
            table.setItem(i, 3, QTableWidgetItem(rep.get("blueprint_title") or f"#{rep.get('blueprint_id')}"))
            table.setItem(i, 4, QTableWidgetItem(rep.get("reason") or ""))
            table.setItem(i, 5, QTableWidgetItem(rep.get("detail") or ""))
            table.setItem(i, 6, QTableWidgetItem(fmt_time(rep.get("created_at"))))
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for c in (0, 1, 2, 4, 6):
            table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        v.addWidget(table, 1)
        row = QHBoxLayout()
        row.addWidget(button("标为已处理", "ghost", lambda: self._close_report(table, "resolved")))
        row.addWidget(button("驳回这条举报", "danger", lambda: self._close_report(table, "dismissed")))
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _close_report(self, table: QTableWidget, status: str) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先选中一条举报。")
            return
        rid = table.item(row, 0).data(Qt.UserRole)
        try:
            self.w.api.post(f"/api/admin/reports/{rid}/close", {"status": status})
            self.w.statusBar().showMessage("举报处理好了", 3000)
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)


# --------------------------------------------------------------------------- #
# 登录 / 注册 对话框
# --------------------------------------------------------------------------- #


class AdminWindow(QMainWindow):
    """管理端：跟用户端分开的窗口，只有管理员能打开（蓝图编辑 + 作者管理）。"""

    def __init__(self, main_window: MainWindow):
        super().__init__(main_window)
        self.main = main_window
        self.api = main_window.api
        self.user = main_window.user
        self.setWindowTitle("DSP 蓝图库 · 管理端（仅管理员）")
        self.resize(1280, 860)
        self.page = AdminPage(self)
        self.setCentralWidget(self.page)
        self.page.refresh()

    def closeEvent(self, event):  # noqa: N802
        try:
            if self.main._admin_window is self:
                self.main._admin_window = None
        except Exception:
            pass
        super().closeEvent(event)


class LoginDialog(QDialog):
    def __init__(self, window: MainWindow):
        super().__init__(window)
        self.w = window
        self.user = None
        self.setWindowTitle("登录 / 注册")
        self.setModal(True)
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)

        self.err = lbl("", "err", wrap=True)
        self.err.setVisible(False)

        if window.needs_setup:
            self._build_setup(root)
        else:
            tabs = QTabWidget()
            tabs.addTab(self._build_login(), "登录")
            tabs.addTab(self._build_register(), "注册")
            root.addWidget(tabs)
        root.addWidget(self.err)

    def _show_err(self, text: str) -> None:
        self.err.setText(text)
        self.err.setVisible(True)

    def _build_setup(self, root: QVBoxLayout) -> None:
        root.addWidget(lbl("第一次用", "h1"))
        t = lbl("库里还没有账号。先建一个管理员，以后上传邀请码都归你发。", "muted", wrap=True)
        root.addWidget(t)

        form = QFormLayout()
        form.setSpacing(8)
        self.setup_username = QLineEdit()
        self.setup_display = QLineEdit()
        self.setup_password = QLineEdit()
        self.setup_password.setEchoMode(QLineEdit.Password)
        form.addRow("管理员登录账号", self.setup_username)
        form.addRow("用户名（显示的名字）", self.setup_display)
        form.addRow("密码（至少 6 位）", self.setup_password)
        root.addLayout(form)

        btn = button("建好并进去", "primary", self._do_setup)
        self.setup_password.returnPressed.connect(self._do_setup)
        root.addWidget(btn)

    def _do_setup(self) -> None:
        try:
            r = self.w.api.setup_admin(self.setup_username.text().strip(),
                                       self.setup_display.text().strip(),
                                       self.setup_password.text())
            self.user = r["user"]
            self.accept()
        except ApiError as exc:
            self._show_err(exc.message)

    def _build_login(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 16, 14, 14)
        v.setSpacing(8)
        v.addWidget(lbl("回到你的订阅和投稿。", "muted"))
        form = QFormLayout()
        form.setSpacing(8)
        self.login_username = QLineEdit()
        self.login_password = QLineEdit()
        self.login_password.setEchoMode(QLineEdit.Password)
        form.addRow("登录账号", self.login_username)
        form.addRow("密码", self.login_password)
        v.addLayout(form)
        self.remember = QCheckBox("记住登录状态（下次打开不用重新输入）")
        self.remember.setChecked(True)
        v.addWidget(self.remember)
        v.addWidget(button("登录", "primary", self._do_login))
        self.login_password.returnPressed.connect(self._do_login)
        return w

    def _do_login(self) -> None:
        try:
            r = self.w.api.login(self.login_username.text().strip(), self.login_password.text())
            if not self.remember.isChecked():
                self.w.api.forget_saved_cookies()
            self.user = r["user"]
            self.accept()
        except ApiError as exc:
            self._show_err(exc.message)

    def _build_register(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 16, 14, 14)
        v.setSpacing(8)
        v.addWidget(lbl("注册只要用户名和密码，不要邀请码。上传资格要另外在「投稿」页填上传邀请码。",
                        "muted", wrap=True))
        form = QFormLayout()
        form.setSpacing(8)
        self.reg_username = QLineEdit()
        self.reg_display = QLineEdit()
        self.reg_display.setMaxLength(24)
        self.reg_password = QLineEdit()
        self.reg_password.setEchoMode(QLineEdit.Password)
        form.addRow("登录账号", self.reg_username)
        form.addRow("用户名（显示的名字）", self.reg_display)
        form.addRow("密码（至少 6 位）", self.reg_password)
        v.addLayout(form)
        v.addWidget(button("注册", "gold", self._do_register))
        self.reg_password.returnPressed.connect(self._do_register)
        return w

    def _do_register(self) -> None:
        try:
            r = self.w.api.register(self.reg_username.text().strip(),
                                    self.reg_display.text().strip(),
                                    self.reg_password.text())
            self.user = r["user"]
            self.accept()
        except ApiError as exc:
            self._show_err(exc.message)
