"""戴森球计划蓝图管理平台 · 桌面程序主窗口。

默认在同一进程启动本地 HTTP 服务。指定远程服务器时仅运行 Qt 客户端。
"""

from __future__ import annotations

import base64
import os
import stat
import time
import urllib.parse
import webbrowser
from pathlib import Path

from PySide6.QtCore import (
    QBuffer,
    QEasingCurve,
    QEvent,
    QIODevice,
    QPoint,
    QPropertyAnimation,
    QSize,
    QSignalBlocker,
    Signal,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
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
from ..bpcheck import DYSON_PREFIX, MAX_TEXT_BYTES, PREFIX
from ..config import load_local_config
from ..kinds import KIND_EXT, kind_label
from ..input_items import INPUT_EXTRA_ICONS, INPUT_GROUP_ORDER, INPUT_GROUPS
from ..profiles import DEFAULT_HINT, MAX_NICKNAME, NicknameError, bilibili_uid, nickname
from ..paths import replace_file
from ..product_data import GROUP_ORDER, PRODUCT_GROUPS
from ..product_icons import PRODUCT_ICON_FILES
from ..rates import rate_text
from ..sync import safe_file_name, target_path, update_local_settings
from .api import ApiError
from .connections import ConnectionsPage
from .equivalent import EquivalentEdit
from .library import LibraryPanel
from .loading import ProfileTab, fetch_catalog, fetch_detail, fetch_profile
from .navigation import ReturnPoint, restore_after_layout
from .tasks import LatestRequest, OperationDialog, run_operation
from .personal import CompareButton, ComparisonBar, PersonalPage, set_favorite
from .production import ProductionEditor
from .theme import asset_path, make_icon, reduced_motion
from .widgets import (
    BlueprintCard,
    ElidedLabel,
    set_scroll_content,
    button,
    chip,
    fmt_bytes,
    fmt_date,
    fmt_time,
    hline,
    lbl,
    login_label,
    link_button,
    literal_text,
    make_alien_pixmap,
    make_avatar_pixmap,
    make_emoji_pixmap,
    make_gear_pixmap,
    make_sweat_bean_pixmap,
    make_white_icon,
    polish,
    sponsor_name_html,
)

KIND_OPTIONS = [("工厂蓝图", "factory"), ("戴森球蓝图", "dyson_sphere"), ("机甲蓝图", "mecha")]
KIND_HELP = {
    "factory": "点订阅后，文件会自动放进 Blueprint\\订阅\\。进游戏的蓝图界面，找到「订阅」文件夹就能用。",
    "dyson_sphere": "原版游戏：点「复制蓝图码」，进戴森球面板粘贴。\n更快：点「在游戏里应用」——装了 DSPM 一键应用插件（第一次点按钮会帮你装，装完重启游戏）后，程序把码发给游戏。戴森球面板（Y）开着，就用面板里选中的那颗球；没开面板，就用当前星系的球。单层壳要先在戴森球面板点选目标层级。",
    "mecha": "订阅后 .mecha 会放进 Customize\\Mecha\\（文件名带 [订阅] 前缀）。\n游戏里按 C → 装甲自定义 → 左侧选择 → 加载。",
}


REMOTE_HELP = {
    "factory": "点「复制蓝图码」，进入游戏的蓝图界面粘贴。也可以另存文件后手动导入。",
    "dyson_sphere": "点「复制蓝图码」，进入游戏的戴森球面板粘贴。单层壳需要先选择目标层级。",
    "mecha": "将 .mecha 文件另存到游戏的 Customize\\Mecha\\ 目录，再进入装甲自定义界面加载。",
}


def _remote_origin(window) -> str:
    api = getattr(window, "api", None)
    return api.base if getattr(api, "remote", False) is True else ""


def open_external_url(url: str) -> bool:
    """交给系统的默认浏览器，只有明确失败时才尝试下一个处理方式。"""
    target = QUrl(url, QUrl.StrictMode)
    if not target.isValid() or target.scheme() != "https" or not target.host():
        return False
    if os.name == "nt":
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            return True
        except OSError:
            pass
    try:
        if QDesktopServices.openUrl(target):
            return True
    except (OSError, RuntimeError):
        pass
    if os.name == "nt":  # webbrowser 在 Windows 默认也会调用 startfile。
        return False
    try:
        return bool(webbrowser.open(url))
    except (OSError, webbrowser.Error):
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
        self.next_data_dir: Path | None = None
        self._trail = []
        self._admin_window = None
        self.level_names = dict(permissions.DEFAULT_LEVEL_NAMES)
        cfg = load_local_config(self.data_dir)
        self.unit_pref = cfg.get("unit_pref") if cfg.get("unit_pref") in ("min", "sec") else "min"

        origin = _remote_origin(self)
        self.setWindowTitle("DSP 蓝图库 · 戴森球计划蓝图管理平台 · 测试版" + (f" · {origin}" if origin else ""))
        if origin:
            server = lbl("远程库  " + origin, "muted")
            server.setObjectName("remoteOrigin")
            server.setMaximumWidth(450)
            server.setToolTip(literal_text(origin))
            self.statusBar().addPermanentWidget(server)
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
        content = QVBoxLayout()
        content.setSpacing(0)
        content.addWidget(self.stack, 1)
        self.comparison = ComparisonBar(self)
        content.addWidget(self.comparison)
        outer.addLayout(content, 1)

        self.catalog_page = CatalogPage(self)
        self.personal_page = PersonalPage(self)
        self.detail_page = DetailPage(self)
        self.submit_page = SubmitPage(self)
        self.me_page = MePage(self)
        self.arbitration_page = ArbitrationPage(self)
        self.wallet_page = WalletPage(self)
        self.profile_page = ProfilePage(self)
        self.connections_page = ConnectionsPage(self)
        self.settings_page = SettingsPage(self)
        for page in (self.catalog_page, self.personal_page, self.detail_page, self.submit_page,
                     self.me_page, self.arbitration_page, self.wallet_page, self.profile_page,
                     self.connections_page, self.settings_page):
            self.stack.addWidget(page)

        back = QShortcut(QKeySequence("Alt+Left"), self)
        back.activated.connect(self.go_back)
        self.statusBar().showMessage("就绪")
        self._boot_user()
        self._load_levels()
        self.sidebar.refresh_user()
        self.show_page("catalog")
        self.update_request = LatestRequest(self)
        self.update_request.loaded.connect(self._show_available_update)
        self.announcement = QTimer(self)
        self.announcement.setSingleShot(True)
        self.announcement.timeout.connect(self._maybe_update_announcement)
        if not origin:
            self.announcement.start(1400)

    # ----- 账号状态

    def set_unit_pref(self, pref: str) -> None:
        self.unit_pref = "sec" if pref == "sec" else "min"
        try:
            update_local_settings(self.data_dir, unit_pref=self.unit_pref)
        except (OSError, ValueError):
            self.statusBar().showMessage("单位偏好仅在本次运行生效，请检查本机配置。", 5000)

    def _boot_user(self) -> None:
        try:
            me = self.api.me()
            self.user = me.get("user")
            self.needs_setup = not _remote_origin(self) and bool(me.get("needs_setup"))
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
            box.setTextFormat(Qt.PlainText)
            box.setText("这次有这些变化：\n\n" + body)
            box.exec()
            try:
                self.api.post("/api/update/announced", {})
            except ApiError:
                pass
        if state.get("feed_configured"):
            api = self.api
            self.update_request.start(lambda: api.get("/api/update/check"))

    def _show_available_update(self, result):
        if result.get("update_available"):
            msg = (f"发现新版本 {result.get('latest')}（当前 {result.get('current')}）。\n\n"
                   + "\n".join("· " + str(n) for n in (result.get("notes") or [])[:10]))
            if result.get("download_url"):
                msg += "\n\n下载：" + str(result.get("download_url"))
            QMessageBox.information(self, "发现新版本", literal_text(msg))

    def level_name_of(self, user: dict | None) -> str:
        if not user:
            return "游客"
        try:
            lvl = int(user.get("level") or permissions.level_of(user))
        except (TypeError, ValueError):
            lvl = 5
        return self.level_names.get(lvl, permissions.DEFAULT_LEVEL_NAMES.get(lvl, str(lvl)))

    def set_user(self, user: dict | None) -> None:
        changed = (self.user or {}).get("id") != (user or {}).get("id")
        if changed:
            self._trail.clear()
            if self.user:
                if self._admin_window is not None:
                    self._admin_window.close()
                self.catalog_page.reset_account()
                self.submit_page.reset_account()
                self.settings_page._set(QWidget())
                self.wallet_page._set(QWidget())
            self.profile_page.reset_account()
            self.connections_page.reset_account()
            self.personal_page.reset_account()
            self.arbitration_page.reset_account()
            self.comparison.clear()
            self.detail_page.reset_account()
            self._set_back_label(self.detail_page)
            self._set_back_label(self.profile_page)
        self.user = user
        if user:
            self.needs_setup = False
        self.sidebar.refresh_user()
        if changed and (not user or self.current_key == "connections"):
            # 登出或在私人名单中换号后，不保留上一账号的导航状态。
            self.show_page("catalog")

    def handle_user_button(self) -> None:
        if self.user:
            self.logout()
        else:
            self.open_login()

    def open_login(self) -> bool:
        dlg = LoginDialog(self)
        user = dlg.user if dlg.exec() == QDialog.Accepted else None
        dlg.deleteLater()
        if user:
            self.set_user(user)
            self._show_session_warning()
            self.statusBar().showMessage("已登录：" + (user.get("display_name") or ""), 4000)
            self.refresh_current()
            return True
        return False

    def ensure_login(self) -> bool:
        if self.user:
            return True
        return self.open_login()

    def _show_session_warning(self):
        warning = getattr(self.api, "session_warning", "")
        if warning:
            QMessageBox.warning(self, "登录状态", warning)

    def logout(self) -> None:
        if not self._save_before_leaving(all_drafts=True):
            return
        self.api.logout()
        self.set_user(None)
        self.statusBar().showMessage("已退出登录", 4000)
        self._show_session_warning()

    # ----- 路由

    def _save_before_leaving(self, *, all_drafts=False) -> bool:
        if all_drafts:
            saved = self.submit_page.flush_pending()
        else:
            saved = self.current_key != "submit" or self.submit_page.flush_draft()
        if saved:
            return True
        return QMessageBox.question(
            self, "草稿未保存", "写入草稿失败。离开后可能丢失最近的修改，仍要离开吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _activate(self, key, page, nav):
        if self.current_key == "settings" and key != "settings":
            self.settings_page.clear_passwords()
        if self.current_key == "detail" and key != "detail":
            self.detail_page.request.invalidate()
        if self.current_key == "profile" and key != "profile":
            self.profile_page.request.invalidate()
        if self.current_key == "connections" and key != "connections":
            self.connections_page.request.invalidate()
        if self.current_key == "personal" and key != "personal":
            self.personal_page.request.invalidate()
        self.current_key = key
        self.stack.setCurrentWidget(page)
        self.sidebar.set_active(nav)

    def show_page(self, key: str) -> None:
        if not self._save_before_leaving():
            return
        self._trail.clear()
        if key == "me" and self.user:
            self._profile(int(self.user["id"]))
            return
        pages = {"catalog": self.catalog_page, "personal": self.personal_page, "submit": self.submit_page,
                 "me": self.me_page, "arbitration": self.arbitration_page,
                 "wallet": self.wallet_page, "settings": self.settings_page}
        page = pages.get(key)
        if page is None:
            return
        self._activate(key, page, key)
        try:
            page.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "出错了", exc.message)

    def open_library(self, path: Path) -> None:
        if _remote_origin(self):
            return
        self.next_data_dir = path
        if not self.close():
            self.next_data_dir = None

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
        if self.current_key == "connections":
            if self.user and self.connections_page.kind in ConnectionsPage.TITLES:
                self.connections_page.refresh()
            else:
                self.show_page("catalog")
            return
        self.show_page(self.current_key)

    def _blueprint_status_changed(self, bp: dict) -> None:
        """管理端是独立窗口，只刷新当前展示蓝图的页面，保留投稿和设置中的输入。"""
        if bp["status"] != "published" and (self.comparison.anchor or {}).get("id") == bp["id"]:
            self.comparison.clear()
        if self.current_key == "detail" and self.detail_page.bp_id == bp["id"]:
            self.detail_page.refresh()
        elif self.current_key in ("catalog", "personal"):
            self.stack.currentWidget().refresh(ReturnPoint.capture(self))
        elif self.current_key == "profile" and self.profile_page.active_tab != ProfileTab.FEEDBACK:
            self.profile_page.refresh(ReturnPoint.capture(self))

    def _remember_source(self):
        point = ReturnPoint.capture(self)
        if point:
            self._trail.append(point)

    def _set_back_label(self, page):
        target = self._trail[-1].label if self._trail else "蓝图广场"
        page.back_button.setText(f"← 返回{target}")

    def open_detail(self, bp_id: int) -> None:
        if not self._save_before_leaving():
            return
        self._remember_source()
        self._detail(bp_id)

    def _detail(self, bp_id, origin=None):
        self._activate("detail", self.detail_page, "catalog")
        self._set_back_label(self.detail_page)
        self.detail_page.load(int(bp_id), origin)

    def open_profile(self, user_id: int) -> None:
        if not self._save_before_leaving():
            return
        self._remember_source()
        self._profile(int(user_id))

    def _profile(self, user_id, origin=None):
        own = self.user and user_id == self.user.get("id")
        self.profile_page.active_tab = origin.tab if origin else ProfileTab.OVERVIEW
        self._activate("profile", self.profile_page, "me" if own else "")
        self._set_back_label(self.profile_page)
        self.profile_page.load(user_id, origin)

    def open_connections(self, kind: str) -> None:
        if (self.current_key != "profile" or not self.user or self.profile_page.uid != self.user["id"]
                or kind not in ConnectionsPage.TITLES):
            return
        self._remember_source()
        self._connections(kind)

    def _connections(self, kind, origin=None):
        self._activate("connections", self.connections_page, "me")
        self._set_back_label(self.connections_page)
        self.connections_page.load(kind, origin)

    def go_back(self) -> None:
        if self.current_key not in ("detail", "profile", "connections"):
            return
        if not self._trail:
            self.show_page("catalog")
            return
        point = self._trail.pop()
        if point.key == "catalog":
            self._activate("catalog", self.catalog_page, "catalog")
            self.catalog_page.refresh(point)
        elif point.key == "personal":
            self._activate("personal", self.personal_page, "personal")
            self.personal_page.refresh(point)
        elif point.key == "detail":
            self._detail(point.identity, point)
        elif point.key == "profile":
            self._profile(point.identity, point)
        elif point.key == "connections":
            self._connections(point.connection_kind, point)
        elif point.key == "settings":
            self._activate("settings", self.settings_page, "settings")
            self.settings_page.resume(point)
        else:
            self.show_page(point.key)
            page = self.stack.currentWidget()
            restore_after_layout(page, point, page)

    def show_tag(self, tag: str) -> None:
        """详情页点标签 → 回广场把该标签加进叠加筛选。"""
        cp = self.catalog_page
        view = next((v for v in cp.views if (v.get("criteria") or {}).get("tag") == tag), None)
        if view:
            cp.apply_view(view, refresh=False)
        else:
            cp.apply_view(None, refresh=False)
            cp.q = tag
            with QSignalBlocker(cp.search):
                cp.search.setText(tag)
        cp.page = 1
        self.show_page("catalog")

    def closeEvent(self, event):  # noqa: N802
        if (any(d.running for d in self.findChildren(OperationDialog))
                or not self._save_before_leaving(all_drafts=True)):
            event.ignore()
            return
        self.announcement.stop()
        self.update_request.invalidate()
        self.catalog_page.request.invalidate()
        self.personal_page.stop()
        self.detail_page.request.invalidate()
        self.profile_page.request.invalidate()
        self.connections_page.request.invalidate()
        if self._admin_window is not None:
            self._admin_window.close()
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
        self.setFixedWidth(204)

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 18, 14, 12)
        v.setSpacing(4)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(40, 40)
        logo.setAlignment(Qt.AlignCenter)
        _lp = QPixmap(str(asset_path("brand/dsp-logo.png")))
        if _lp.isNull():
            _lp = make_icon(80).pixmap(80, 80)
        _lp = _lp.scaled(80, 80, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        _lp.setDevicePixelRatio(2)
        logo.setPixmap(_lp)
        brand.addWidget(logo)
        tv = QVBoxLayout()
        tv.setSpacing(0)
        tv.addWidget(lbl("DSP 蓝图库", "brand"))
        tv.addWidget(lbl("戴森球计划", "brandGame"))
        brand.addLayout(tv)
        brand.addStretch(1)
        v.addLayout(brand)
        v.addSpacing(8)

        self.nav_buttons: dict[str, QPushButton] = {}
        nav_icons = {"catalog": "dsp-icon-40.png", "submit": "factory-40-icon.png",
                     "me": "mech-tech.png", "wallet": "matrix-1.png"}
        for key, text in (("catalog", "蓝图广场"), ("personal", "收藏与历史"),
                          ("submit", "发布蓝图"), ("me", "个人主页"),
                          ("arbitration", "裁决庭 · 测试"), ("wallet", "积分商城"), ("settings", "设置")):
            if key in ("catalog", "arbitration", "settings"):
                if key != "catalog":
                    v.addSpacing(8)
                v.addWidget(lbl({"catalog": "蓝图库", "arbitration": "社区",
                                 "settings": "系统"}[key], "navGroup"))
            b = QPushButton(text)
            b.setProperty("nav", True)
            b.setProperty("active", False)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, k=key: self.w.show_page(k))
            if key == "settings":
                b.setIcon(QIcon(make_gear_pixmap(20)))
            elif key == "personal":
                b.setIcon(QIcon(str(asset_path("icons/bookmark.svg"))))
            elif key == "arbitration":
                b.setIcon(QIcon(make_alien_pixmap(20)))
            else:
                b.setIcon(make_white_icon("icons/" + nav_icons.get(key, "dsp-icon-40.png"), 20))
            b.setIconSize(QSize(20, 20))
            self.nav_buttons[key] = b
            v.addWidget(b)

        self.admin_btn = QPushButton("进入管理端 →")
        self.admin_btn.setProperty("variant", "ghost")
        self.admin_btn.setCursor(Qt.PointingHandCursor)
        self.admin_btn.clicked.connect(self.w.open_admin_window)
        self.admin_btn.setVisible(False)
        v.addSpacing(8)
        v.addWidget(self.admin_btn)

        v.addStretch(1)

        self.avatar_lbl = QLabel()
        self.avatar_lbl.setFixedSize(42, 42)
        v.addWidget(hline())
        v.addSpacing(8)
        identity = QHBoxLayout()
        identity.setSpacing(8)
        identity.addWidget(self.avatar_lbl)
        account = QVBoxLayout()
        account.setSpacing(2)
        self.uname = ElidedLabel("未登录")
        self.uname.setObjectName("sidebarName")
        self.sponsor_badge = lbl("✦ 星冕赞助者")
        self.sponsor_badge.setObjectName("sidebarSponsor")
        self.sponsor_badge.hide()
        self.urole = ElidedLabel("注册后能订阅、打分")
        self.urole.setObjectName("sidebarRole")
        account.addWidget(self.uname)
        account.addWidget(self.sponsor_badge, 0, Qt.AlignLeft)
        account.addWidget(self.urole)
        identity.addLayout(account, 1)
        v.addLayout(identity)
        self.user_btn = QPushButton("登录 / 注册")
        self.user_btn.setProperty("variant", "ghost")
        self.user_btn.setCursor(Qt.PointingHandCursor)
        self.user_btn.clicked.connect(self.w.handle_user_button)
        v.addSpacing(4)
        v.addWidget(self.user_btn)

        vv = QLabel(f"v{__version__} · 桌面版")
        vv.setObjectName("sidebarVersion")
        vv.setAlignment(Qt.AlignCenter)
        v.addWidget(vv)

        self._active_button = None
        self._marker = QFrame(self)
        self._marker.setObjectName("navMarker")
        self._marker.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._marker.setFixedSize(4, 20)
        self._marker.hide()
        self._motion = QPropertyAnimation(self._marker, b"pos", self)
        self._motion.setDuration(120)
        self._motion.setEasingCurve(QEasingCurve.OutCubic)
        for b in self.nav_buttons.values():
            b.setFocusPolicy(Qt.StrongFocus)
            b.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self._active_button and event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show):
            self._position_marker(animate=False)
        if event.type() == QEvent.KeyPress and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier):
            key = event.key()
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if not event.isAutoRepeat():
                    obj.click()
                return True
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
                items = [b for b in self.nav_buttons.values() if b.isVisible() and b.isEnabled()]
                if obj in items:
                    index = items.index(obj)
                    dest = {Qt.Key_Up: index - 1, Qt.Key_Down: index + 1,
                            Qt.Key_Home: 0, Qt.Key_End: len(items) - 1}[key]
                    items[dest % len(items)].setFocus(Qt.TabFocusReason)
                    return True
        return super().eventFilter(obj, event)

    def _position_marker(self, *, animate: bool) -> None:
        self._motion.stop()
        target = self._active_button
        if target is None or not target.isVisible():
            self._marker.hide()
            return
        pos = target.pos() + QPoint(3, (target.height() - self._marker.height()) // 2)
        if animate and self._marker.isVisible() and self._marker.pos() != pos and not reduced_motion():
            self._motion.setStartValue(self._marker.pos())
            self._motion.setEndValue(pos)
            self._motion.start()
        else:
            self._marker.move(pos)
        self._marker.show()
        self._marker.raise_()

    def set_active(self, key: str) -> None:
        self._active_button = self.nav_buttons.get(key)
        for k, b in self.nav_buttons.items():
            active = k == key
            if b.property("active") != active:
                b.setProperty("active", active)
                b.setAccessibleDescription("当前页面" if active else "")
                polish(b).update()
        admin = permissions.is_admin(self.w.user)
        self.admin_btn.setVisible(bool(admin))
        self._position_marker(animate=True)

    def refresh_user(self) -> None:
        u = self.w.user
        self.sponsor_badge.setVisible(bool(u and u.get("sponsor_active")))
        if u:
            name = u.get("display_name") or u.get("username") or ""
            self.uname.set_full_text(name)
            role = self.w.level_name_of(u)
            self.urole.set_full_text(role)
            self.uname.setToolTip(literal_text(f"{name} · @{u.get('username', '')}"))
            self.user_btn.setText("退出登录")
        else:
            self.uname.set_full_text("未登录")
            self.uname.setToolTip("")
            self.urole.set_full_text("首次使用，请先设置" if self.w.needs_setup else "登录后可订阅和评分")
            self.user_btn.setText("创建管理员" if self.w.needs_setup else login_label(self.w))
        avatar = make_avatar_pixmap(u or {"display_name": "游"}, 84)
        avatar.setDevicePixelRatio(2)
        self.avatar_lbl.setPixmap(avatar)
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


class _TagButton(QPushButton):
    """自定义标签可以很长，使用当前列宽省略文字，悬停时仍显示全名。"""

    def __init__(self, name: str, criteria: dict | None):
        super().__init__(name)
        self.name = name
        self.setToolTip(literal_text(name))
        self.setAccessibleName(name)
        self.setProperty("filter", True)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        if criteria is not None:
            self.setIcon(_tag_view_icon(name, criteria))
            self.setIconSize(QSize(17, 17))
        self.setMinimumWidth(112 if name == "非制造型蓝图" else 72)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        padding = 18 if self.icon().isNull() else 39
        self.setText(self.fontMetrics().elidedText(self.name, Qt.ElideRight, self.width() - padding))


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
        columns = 3
        names = {str(name).strip() for name in (selected or [])}
        for j, v in enumerate(views):
            name = str(v.get("name") or "").strip()
            if not name or name in self.buttons:
                continue
            b = _TagButton(name, v.get("criteria") or {})
            b.setChecked(name in names)
            b.clicked.connect(lambda checked=False, n=name: self._on_click(n, checked))
            grid.addWidget(b, j // columns, j % columns)
            self.buttons[name] = b
        # 只在管理员预设里显示可选标签，保存时保留导入的其他标签。
        self.other_names = [n for n in selected or [] if n not in self.buttons and n != "非制造型蓝图"]
        for c in range(columns):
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

    def set_checked(self, name: str, checked: bool = True) -> None:
        if name in self.buttons:
            self.buttons[name].setChecked(checked)

    def selected_names(self) -> list[str]:
        return [n for n, b in self.buttons.items() if b.isChecked()] + self.other_names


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


class _CatalogFilters(QWidget):
    """类型切换与筛选项能放下时共用一行，窄窗口下分成两行。"""

    def __init__(self, kinds: QFrame, filters: QHBoxLayout):
        super().__init__()
        # 避免单行的最小宽度先撑大页面，导致收不到较窄的 resize 事件。
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(kinds)
        row.addLayout(filters, 1)

    def event(self, event):
        if event.type() in (QEvent.Resize, QEvent.LayoutRequest):
            row = self.layout()
            needed = (row.itemAt(0).minimumSize().width() + row.spacing()
                      + row.itemAt(1).minimumSize().width())
            direction = QHBoxLayout.TopToBottom if self.width() < needed else QHBoxLayout.LeftToRight
            row.setDirection(direction)
        return super().event(event)


class _CatalogSearch(QLineEdit):
    """空闲时显示本机查找快捷键，输入或窗口过窄时让出空间。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("catalogSearch")
        self.setPlaceholderText("搜索蓝图、作者、标签或产物")
        self.setAccessibleName(self.placeholderText())
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(270)
        self.setMaximumWidth(410)
        shortcut = QKeySequence(QKeySequence.StandardKey.Find).toString(QKeySequence.NativeText)
        self.setToolTip(f"{self.placeholderText()}  ·  {shortcut}")
        self._hint = QLabel(shortcut, self)
        self._hint.setObjectName("searchShortcut")
        self._hint.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.textChanged.connect(self._place_hint)

    def setText(self, text):
        super().setText(text)
        if self.signalsBlocked():  # 组合预设会在阻止信号时填入关键词
            self._place_hint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_hint()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._hint.hide()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._place_hint()

    def _place_hint(self):
        hint = self._hint
        hint.adjustSize()
        room = self.width() - self.fontMetrics().horizontalAdvance(self.placeholderText())
        hint.move(self.width() - hint.width() - 10, (self.height() - hint.height()) // 2)
        hint.setVisible(not self.text() and not self.hasFocus() and room >= hint.width() + 42)


class CatalogPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.q = ""
        self.kind = ""
        self.sort = "composite"
        self.page = 1
        self.category_top = ""
        self.version_family = ""
        self.tag = ""
        self.without_tag = ""
        self.product = ""
        self.dyson_equivalent = ""
        self.active_view_id: int | None = None
        self.views: list[dict] = []

        self.total_pages = 1
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._load_failed)
        self._origin = None
        self.view_buttons: dict[int | None, QPushButton] = {}
        v = QVBoxLayout(self)
        v.setContentsMargins(26, 22, 26, 14)
        v.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        heading = QVBoxLayout()
        heading.setSpacing(4)
        heading.addWidget(lbl("蓝图广场", "h1"))
        self.stats_lbl = lbl("", "muted")
        self.stats_lbl.setObjectName("catalogStats")
        self.stats_lbl.setTextFormat(Qt.RichText)
        self.stats_lbl.setWordWrap(True)
        heading.addWidget(self.stats_lbl)
        top.addLayout(heading, 4)
        self.search = _CatalogSearch()
        self.search.returnPressed.connect(self.on_search)
        self.search.textChanged.connect(self._on_search_text)
        find = QShortcut(QKeySequence.StandardKey.Find, self)
        find.setContext(Qt.WidgetWithChildrenShortcut)
        find.activated.connect(self.search.setFocus)
        find.activated.connect(self.search.selectAll)
        top.addWidget(self.search, 3)
        submit = button("搜索", "primary", self.on_search)
        submit.setFixedSize(78, 38)
        top.addWidget(submit)
        v.addLayout(top)
        v.addSpacing(2)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        kinds = QFrame()
        kinds.setObjectName("kindSwitch")
        switches = QHBoxLayout(kinds)
        switches.setContentsMargins(3, 3, 3, 3)
        switches.setSpacing(2)
        self.kind_group = QButtonGroup(self)
        self.kind_buttons: dict[str, QPushButton] = {}
        for k, text in (("", "全部"), ("factory", "工厂"), ("dyson_sphere", "戴森球"), ("mecha", "机甲")):
            b = button(text)
            b.setCheckable(True)
            b.setChecked(k == self.kind)
            b.clicked.connect(lambda checked=False, kk=k: self.set_kind(kk))
            self.kind_group.addButton(b)
            self.kind_buttons[k] = b
            switches.addWidget(b)
        self.cat_combo = QComboBox()
        self.cat_combo.setAccessibleName("分类")
        self.cat_combo.currentIndexChanged.connect(self.on_category)
        self.ver_combo = QComboBox()
        self.ver_combo.setAccessibleName("版本")
        self.ver_combo.currentIndexChanged.connect(self.on_version)
        self.product_combo = ProductChoiceButton(
            self.w, "", allow_all=True, allow_unknown=True,
            placeholder="全部产物", on_change=self.on_product, parent=self)
        self.product_combo.setCursor(Qt.PointingHandCursor)
        self.equivalent_combo = QComboBox()
        self.equivalent_combo.setAccessibleName("戴森球当量")
        self.equivalent_combo.addItem("全部当量", "")
        self.equivalent_combo.currentIndexChanged.connect(self.on_equivalent)
        self.equivalent_combo.hide()
        self.sort_combo = QComboBox()
        self.sort_combo.setAccessibleName("排序")
        for text, data in (("综合排序", "composite"), ("评分最高", "rating"),
                           ("使用最多", "uses"), ("最新发布", "new")):
            self.sort_combo.addItem(text, data)
        self.sort_combo.setToolTip("综合排序按评分和使用量加权计算")
        self.sort_combo.currentIndexChanged.connect(self.on_sort)
        for widget, width in ((self.cat_combo, 122), (self.ver_combo, 116),
                              (self.product_combo, 120), (self.equivalent_combo, 138), (self.sort_combo, 104)):
            widget.setMinimumWidth(width)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            widget.setFixedHeight(36)
            tools.addWidget(widget, 1)
        tools.addSpacing(4)
        tools.addWidget(link_button("全部重置", self.reset_filters))
        v.addWidget(_CatalogFilters(kinds, tools))

        self.view_buttons_layout = QGridLayout()
        self.view_buttons_layout.setHorizontalSpacing(6)
        self.view_buttons_layout.setVerticalSpacing(5)
        v.addLayout(self.view_buttons_layout)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        v.addWidget(self.scroll, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.prev_btn = button("←  上一页", "ghost", self.prev_page)
        self.page_lbl = lbl("", "muted")
        self.page_lbl.setObjectName("catalogStatus")
        self.page_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.next_btn = button("下一页  →", "ghost", self.next_page)
        bottom.addWidget(self.page_lbl, 1)
        bottom.addWidget(self.prev_btn)
        bottom.addWidget(self.next_btn)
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

    def reset_account(self) -> None:
        self.request.invalidate()
        self.reset_filters(refresh=False)
        self._fill_facet_combos({})
        self.product_combo.set_value("")
        self._fill_view_buttons(self.views)
        set_scroll_content(self.scroll, QWidget())

    def reset_filters(self, *, refresh=True) -> None:
        self.sort = "composite"
        with QSignalBlocker(self.sort_combo):
            self.sort_combo.setCurrentIndex(self.sort_combo.findData(self.sort))
        self.q = self.kind = self.category_top = self.version_family = self.product = ""
        self.dyson_equivalent = ""
        self.search.setText("")
        self.apply_view(None, refresh=refresh)

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.kind_buttons[kind].setChecked(True)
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

    def on_equivalent(self, _index: int) -> None:
        self.dyson_equivalent = self.equivalent_combo.currentData() or ""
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

    def _set_status(self, text: str, state: str = "ready") -> None:
        self.page_lbl.setText(text)
        self.page_lbl.setAccessibleName(text)
        if self.page_lbl.property("state") != state:
            self.page_lbl.setProperty("state", state)
            polish(self.page_lbl).update()

    def refresh(self, origin=None) -> None:
        self._origin = origin
        self.q = self.search.text().strip()
        self.prev_btn.setEnabled(False)
        self.next_btn.setEnabled(False)
        self.scroll.setEnabled(False)
        if _remote_origin(self.w) and not self.w.user:
            self.request.invalidate()
            self.scroll.setEnabled(True)
            self._set_status("请先登录")
            self.stats_lbl.clear()
            self._empty("登录远程蓝图库", "请先核对服务器地址，登录后浏览和订阅蓝图。",
                        login_label(self.w), self.w.open_login)
            return
        self._set_status("正在加载蓝图…", "busy")
        dyson = self.kind == "dyson_sphere"
        self.product_combo.setVisible(not dyson)
        self.equivalent_combo.setVisible(dyson)
        if dyson:
            self.product = ""
        else:
            self.dyson_equivalent = ""
        params = dict(q=self.q, kind=self.kind, sort=self.sort, category_path=self.category_top,
                      version_family=self.version_family, tag=self.tag, without_tag=self.without_tag,
                      product=self.product, page_size=15)
        if self.dyson_equivalent:
            params["dyson_equivalent"] = self.dyson_equivalent
        api, page, view = self.w.api, self.page, self.active_view_id
        self.request.start(lambda: fetch_catalog(api, params, page, view))

    def _load_failed(self, message):
        self.scroll.setEnabled(True)
        self._set_status("加载失败，可重新加载", "error")
        self.stats_lbl.clear()
        self._empty("蓝图列表加载失败", message, "重新加载", self.refresh, failed=True)

    def _render(self, result):
        facets, views, filters, data, self.page, self.total_pages = result
        self.scroll.setEnabled(True)
        self.category_top = filters["category_path"]
        self.version_family = filters["version_family"]
        self.product = filters["product"]
        self.dyson_equivalent = filters.get("dyson_equivalent", "")
        self._fill_facet_combos(facets)
        self.product_combo.set_value(self.product)
        self._fill_view_buttons(views)
        st = data.get("stats") or {}
        self.stats_lbl.setText(" &nbsp; · &nbsp; ".join(
            f"<b style='color:#c9dddf'>{st.get(key, 0):,}</b> {name}"
            for key, name in (("blueprints", "张蓝图"), ("users", "位成员"),
                              ("subscriptions", "份订阅"), ("uses", "次使用"))))
        self._set_status(f"共 {data['total']} 张    ·    第 {self.page} / {self.total_pages} 页")
        self.prev_btn.setEnabled(self.page > 1)
        self.next_btn.setEnabled(self.page < self.total_pages)

        items = data.get("items") or []
        if not items:
            if any((self.q, self.kind, self.category_top, self.version_family,
                    self.product, self.tag, self.without_tag)):
                self._empty("没有符合条件的蓝图", "换个关键词，或清除当前筛选条件。", "重置筛选", self.reset_filters)
            elif self.w.needs_setup:
                self._empty("欢迎使用 DSP 蓝图库", "创建首个管理员账号，开始收藏和分享蓝图。", "创建管理员", self.w.open_login)
            elif not self.w.user:
                self._empty("蓝图库还没有内容", "登录后可以发布或订阅蓝图。", login_label(self.w), self.w.open_login)
            else:
                self._empty("蓝图库还没有内容", "从游戏中导出文件或复制蓝图码，发布你的第一张蓝图。",
                            "发布蓝图", lambda: self.w.show_page("submit"))
            return
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 4, 8, 4)
        grid.setSpacing(14)
        grid.setAlignment(Qt.AlignTop)
        bar = getattr(self.w, "comparison", None)
        for i, bp in enumerate(items):
            compare = CompareButton(bar, bp, compact=True) if bar else None
            card = BlueprintCard(bp, compare_button=compare)
            card.clicked.connect(self.w.open_detail)
            grid.addWidget(card, i // 3, i % 3)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        set_scroll_content(self.scroll, host)
        if self._origin:
            self._origin.restore(self)
        else:
            self.scroll.verticalScrollBar().setValue(0)

    def _empty(self, title: str, description: str, action: str, callback, *, failed=False) -> None:
        host = QFrame()
        host.setObjectName("catalogNotice")
        host.setProperty("failed", failed)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(8)
        layout.addStretch()
        logo = QLabel()
        if failed:
            logo.setObjectName("catalogWarning")
            logo.setFixedSize(42, 42)
            logo.setAlignment(Qt.AlignCenter)
            logo.setText("!")
        else:
            icon = make_icon(104).pixmap(104, 104)
            icon.setDevicePixelRatio(2)
            logo.setPixmap(icon)
        layout.addWidget(logo, 0, Qt.AlignHCenter)
        layout.addSpacing(4)
        layout.addWidget(lbl(title, "h2"), 0, Qt.AlignHCenter)
        detail = lbl(description, "muted", wrap=True)
        detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        detail.setToolTip(literal_text(description))
        detail.setAlignment(Qt.AlignCenter)
        layout.addWidget(detail)
        layout.addSpacing(8)
        layout.addWidget(button(action, "primary", callback), 0, Qt.AlignHCenter)
        layout.addStretch()
        set_scroll_content(self.scroll, host)

    def _fill_facet_combos(self, facets: dict) -> None:
        for combo, key, label, value in (
                (self.cat_combo, "categories", "全部分类", self.category_top),
                (self.ver_combo, "versions", "全部版本", self.version_family)):
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(label, "")
                for item in facets.get(key) or []:
                    combo.addItem(f"{item['name']}（{item['count']}）", item["name"])
                combo.setCurrentIndex(max(0, combo.findData(value)))
        combo = self.equivalent_combo
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItem("全部当量", "")
            names = {"known": "已知当量", "unknown": "未知当量", "overflow": "超限待核对"}
            if self.kind == "dyson_sphere":
                for item in facets.get("dyson_equivalents") or []:
                    key = item["name"]
                    combo.addItem(f"{names.get(key, '当量 ' + key)}（{item['count']}）", key)
            combo.setCurrentIndex(max(0, combo.findData(self.dyson_equivalent)))
            combo.setToolTip(combo.currentText())

    def _fill_view_buttons(self, views: list[dict]) -> None:
        if views != self.views or not self.view_buttons:
            self.views = views
            for old in self.view_buttons.values():
                self.view_buttons_layout.removeWidget(old)
                old.hide()
                old.deleteLater()
            self.view_buttons.clear()
            for j, view in enumerate([None, *views]):
                name = (view or {}).get("name") or "全部标签"
                b = _TagButton(name, (view.get("criteria") or {}) if view else None)
                b.clicked.connect(lambda checked=False, vv=view: self.apply_view(vv))
                self.view_buttons_layout.addWidget(b, j // 9, j % 9)
                self.view_buttons[(view or {}).get("id")] = b
        if self.active_view_id not in self.view_buttons:
            self.active_view_id = None
            self.tag = self.without_tag = ""
        for ident, b in self.view_buttons.items():
            b.setChecked(ident == self.active_view_id)

    def apply_view(self, view: dict | None, *, refresh=True) -> None:
        """普通标签与当前条件叠加，组合预设只替换明确指定的字段。"""
        c = (view or {}).get("criteria") or {}
        self.active_view_id = (view or {}).get("id")
        self.tag = c.get("tag", "")
        self.without_tag = c.get("without_tag", "")
        if "q" in c:
            with QSignalBlocker(self.search):
                self.search.setText(c["q"])
        if c.get("kind") in self.kind_buttons:
            self.kind = c["kind"]
        self.kind_buttons[self.kind].setChecked(True)
        self.category_top = c.get("category_top", self.category_top)
        self.version_family = c.get("version_family", self.version_family)
        self.page = 1
        if refresh:
            self.refresh()

    def open_view_manager(self) -> None:
        if not permissions.is_admin(self.w.user):
            QMessageBox.information(self, "标签管理", "标签页（筛选预设）只有管理员能改。")
            return
        dlg = TagViewsDialog(self, self.w, self.views)
        if dlg.exec() == QDialog.Accepted:
            self.apply_view(None)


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
        set_scroll_content(self.scroll, host)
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

def _show_sync_result(parent, report: dict) -> None:
    """订阅操作和手动同步共用同一份反馈，区分缺失、冲突和 I/O 错误。"""
    summary = (f"共 {report['total']} 张订阅，新增 {len(report['installed'])} 张，"
               f"已有 {report['unchanged']} 张，移除 {len(report['removed'])} 张。")
    issues = [f"原件缺失 · {x['title']}" for x in report.get("missing_source", [])]
    issues += [x["error"] for x in report.get("errors", [])]
    kept = [f"{x['reason']}\n{x['path']}" for x in report.get("preserved", [])]
    if issues or kept:
        details = issues + kept
        msg = "\n".join(details[:5])
        if len(details) > 5:
            box = QMessageBox(parent)
            box.setWindowTitle("同步需要确认")
            box.setTextFormat(Qt.PlainText)
            box.setText(f"{summary}\n\n{msg}\n另有 {len(details) - 5} 项。")
            box.setDetailedText("\n\n".join(details))
            box.exec()
        else:
            QMessageBox.warning(parent, "同步需要确认", f"{summary}\n\n{msg}")
    else:
        QMessageBox.information(parent, "同步完成", summary)


def _sync_library(window, after=None):
    if _remote_origin(window) or not window.ensure_login():
        return
    api = window.api

    def done(report):
        _show_sync_result(window, report)
        (after or window.refresh_current)()

    run_operation(window, "同步订阅", "正在核对订阅文件，本机修改过的文件会保留。",
                  lambda _: api.post("/api/local/sync", {}, timeout=3600), done)


def _sync_warnings(parent, result, status):
    report = result.get("sync")
    if result.get("sync_error"):
        QMessageBox.warning(parent, status, "本机同步失败，请稍后重试。\n" + result["sync_error"])
    elif report and any(report.get(k) for k in ("errors", "missing_source", "preserved")):
        _show_sync_result(parent, report)
    else:
        return False
    return True


def _save_target_version(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise OSError("请选择普通文件，不能覆盖目录或链接。")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _save_blueprint_as(page, bp_id: int, bp: dict, caption: str) -> None:
    ext = KIND_EXT.get(bp.get("kind"), ".txt")
    stem = safe_file_name(f"{bp.get('author_name') or '佚名'} - {bp.get('title') or '蓝图'}")
    name = stem.encode("utf-8")[:255 - len(ext)].decode("utf-8", "ignore").rstrip(" .") + ext
    path, _ = QFileDialog.getSaveFileName(page, caption, name, f"蓝图文件 (*{ext});;所有文件 (*)")
    if not path:
        return
    target = Path(path)
    try:
        original = _save_target_version(target)
    except OSError as exc:
        QMessageBox.warning(page, "无法另存蓝图", str(exc))
        return
    api = page.w.api

    def save(_):
        data = api.get_raw(f"/api/blueprints/{bp_id}/download")
        if not data:
            raise ValueError("下载的蓝图为空，未保存。")
        if _save_target_version(target) != original:
            raise OSError("下载期间目标文件发生了变化，已保留现有文件。请重新选择保存位置。")
        replace_file(target, data, overwrite=original is not None)

    run_operation(page.w, "另存蓝图", "正在读取并保存蓝图原件。", save,
                  lambda _: page.w.statusBar().showMessage("已保存：" + path, 5000))


class DetailPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.bp_id: int | None = None
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._load_failed)
        self._origin = None
        self._egg_fx = False
        self._track_visit = False

        v = QVBoxLayout(self)
        v.setContentsMargins(28, 16, 28, 16)
        v.setSpacing(8)
        top = QHBoxLayout()
        self.back_button = link_button("← 返回蓝图广场", self.w.go_back)
        self.back_button.setToolTip("返回上一个页面（Alt+←）")
        top.addWidget(self.back_button)
        top.addStretch(1)
        self.favorite_button = button("☆ 收藏", "ghost", self._favorite, "只保存到当前账号，不扣积分")
        self.compare_button = CompareButton(window.comparison)
        top.addWidget(self.favorite_button)
        top.addWidget(self.compare_button)
        v.addLayout(top)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        v.addWidget(self.scroll, 1)

    def reset_account(self):
        self.request.invalidate()
        self._track_visit = False
        self._bp = {}
        self._reset_actions()
        set_scroll_content(self.scroll, QWidget())

    def _reset_actions(self):
        self.favorite_button.setText("☆ 收藏")
        self.favorite_button.setEnabled(False)
        self.compare_button.set_blueprint(None)

    def _favorite(self):
        if not self.w.user:
            self.w.open_login()
            return
        set_favorite(self.w, self._bp, self._saved)

    def _saved(self, result):
        saved = self._bp["favorited"] = result["favorited"]
        enabled = self._bp.get("favorites_enabled", True)
        self.favorite_button.setEnabled(saved or (enabled and self._bp.get("status") == "published"))
        self.favorite_button.setText("★ 已收藏" if saved else "☆ 收藏")
        tip = "只保存到当前账号，不扣积分" if enabled else "已暂停新增收藏，可在「我的收藏」中开启。"
        self.favorite_button.setToolTip("取消收藏" if saved else tip)

    def load(self, bp_id: int, origin=None) -> None:
        self.bp_id = int(bp_id)
        self._track_visit = origin is None
        loading = lbl("正在加载蓝图详情…", "muted")
        loading.setAlignment(Qt.AlignCenter)
        set_scroll_content(self.scroll, loading)
        self._read(origin)

    # ----- 小工具

    @staticmethod
    def _meta_box(k: str, v: str) -> QFrame:
        f = QFrame()
        f.setProperty("card", True)
        lay = QVBoxLayout(f)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        a = lbl(k)
        a.setWordWrap(True)
        a.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        a.setStyleSheet("font-size: 11px; color: #8194b3;")
        b = lbl(v)
        b.setStyleSheet("font-size: 13px; font-weight: 600;")
        b.setWordWrap(True)
        b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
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
        if btn is None or reduced_motion():
            return
        try:
            if not btn.isVisible():
                return
        except RuntimeError:
            return  # 定时器生效前已切换蓝图，旧评分按钮已被释放
        anim = QPropertyAnimation(btn, b"iconSize", btn)
        anim.setDuration(160)
        anim.setStartValue(btn.iconSize())
        anim.setKeyValueAt(0.5, QSize(24, 24))
        anim.setEndValue(QSize(30, 30))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start(QPropertyAnimation.DeleteWhenStopped)

    def refresh(self) -> None:
        if self.bp_id is not None:
            self._read(ReturnPoint.capture(self.w))

    def _read(self, origin):
        self._origin = origin
        self._reset_actions()
        self.scroll.setEnabled(False)
        api, bp_id = self.w.api, self.bp_id
        self.request.start(lambda: fetch_detail(api, bp_id))

    def _load_failed(self, message):
        self.scroll.setEnabled(True)
        error = QWidget()
        col = QVBoxLayout(error)
        col.addStretch()
        detail = lbl(message, "muted", wrap=True)
        detail.setTextFormat(Qt.PlainText)
        detail.setAlignment(Qt.AlignCenter)
        col.addWidget(detail)
        col.addWidget(button("重新加载", "primary", self.refresh), 0, Qt.AlignCenter)
        col.addStretch()
        set_scroll_content(self.scroll, error)

    def _render(self, result):
        self.scroll.setEnabled(True)
        bp, local = result
        remote = _remote_origin(self.w)
        if remote:
            local = None
        self._bp = bp
        self._saved({"favorited": bool(bp.get("favorited"))})
        self.compare_button.set_blueprint(bp)
        kind = bp.get("kind") or "factory"
        me = self.w.user or {}
        is_owner = permissions.can_edit_blueprint(me, bp)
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
        head.addWidget(link_button("举报与反馈", self._report))
        ml.addLayout(head)

        title = QLabel(bp.get("title") or "未命名蓝图")
        title.setStyleSheet("font-size: 25px; font-weight: 700;")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ml.addWidget(title)
        if is_owner:
            erow = QHBoxLayout()
            erow.addWidget(lbl("蓝图管理", "muted"))
            erow.addWidget(button("编辑蓝图", "ghost",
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
        bylab.setWordWrap(True)
        bylab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bylab.setStyleSheet("color:#8194b3;font-size:12px;")
        ml.addWidget(bylab)
        byrow = QHBoxLayout()
        if bp.get("author_id"):
            byrow.addWidget(link_button("查看作者主页",
                                        lambda i=int(bp["author_id"]): self.w.open_profile(i)))
        if bp.get("latest_version_id"):
            byrow.addWidget(link_button("作者上传了新版本 →",
                                        lambda i=int(bp["latest_version_id"]): self.w.open_detail(i)))
        byrow.addStretch(1)
        ml.addLayout(byrow)

        from .preview import PreviewButton
        ml.addWidget(PreviewButton(bp))

        desc = QLabel((bp.get("description") or "作者没写说明。").strip())
        desc.setWordWrap(True)
        desc.setTextFormat(Qt.PlainText)
        desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        desc.setStyleSheet("color:#b7c6dd;font-size:13px;")
        ml.addWidget(desc)

        entries: list[tuple[str, str]] = []
        category = (bp.get("category_path") or bp.get("category") or "未分类").replace("/", " › ")
        nonman = "非制造型蓝图" in (bp.get("tags_list") or [])
        if kind == "factory":
            entries = [
                ("建筑数", f"{bp.get('buildings', 0)} 座"),
                ("占地", bp.get("bounds") or "—"),
                ("分类", category),
                ("游戏版本", bp.get("game_version") or "—"),
                ("数据版本", f"v{bp.get('data_version', 0)}"),
                ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("指纹", (bp.get("fingerprint") or "")[:16] + "…"),
            ]
        elif kind == "dyson_sphere":
            value = bp.get("dyson_equivalent")
            source = bp.get("dyson_equivalent_source")
            text = "未知（超限待核对）" if source == "overflow" else "未知"
            if value is not None:
                text = str(value) + {"manual": "（手填）", "title": "（标题）"}.get(source, "")
            entries = [
                ("戴森球当量", text),
                ("类型", "戴森球蓝图"), ("分类", category),
                ("游戏版本", bp.get("game_version") or "—"),
                ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("指纹", (bp.get("fingerprint") or "")[:16] + "…"),
            ]
        else:
            entries = [
                ("类型", "机甲外观"), ("文件大小", fmt_bytes(bp.get("size_bytes"))),
                ("分类", category),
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
                tb = _TagButton(t, {})
                tb.setCheckable(False)
                tb.setToolTip(literal_text("按「" + t + "」筛选"))
                tb.clicked.connect(lambda checked=False, tt=t: self.w.show_tag(tt))
                tgrid.addWidget(tb, i // 4, i % 4)
            tl.addLayout(tgrid)
            ml.addLayout(tl)

        left.addWidget(main)

        how = QFrame()
        how.setProperty("card", True)
        hl = QVBoxLayout(how)
        hl.setContentsMargins(22, 16, 22, 16)
        hl.addWidget(lbl("怎么装进游戏", "h2"))
        help_text = REMOTE_HELP if remote else KIND_HELP
        help_lab = QLabel(help_text.get(kind, help_text["factory"]))
        help_lab.setWordWrap(True)
        help_lab.setStyleSheet("color:#a9bcd6;font-size:13px;")
        hl.addWidget(help_lab)
        left.addWidget(how)
        left.addStretch(1)

        # ---------------- 右边：操作、评分、本机

        right = QVBoxLayout()
        right.setSpacing(14)
        actions_card = QFrame()
        actions_card.setProperty("card", True)
        actions = QVBoxLayout(actions_card)
        actions.setContentsMargins(18, 16, 18, 16)
        actions.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(lbl("使用蓝图", "h2"))
        heading.addStretch(1)
        price = bp.get("price", 1)
        cost = "免费" if not price else f"{price} 积分（作者免费）"
        heading.addWidget(lbl(cost, "muted"))
        actions.addLayout(heading)
        subscribed = bp.get("subscribed")
        sub_txt = "✓ 已订阅（点击取消）" if subscribed else "订阅这张蓝图"
        subscribe = button(sub_txt, "ghost" if subscribed else "primary", self._toggle_subscribe)
        subscribe.setEnabled(bool(subscribed) or bp.get("status") != "hidden")
        actions.addWidget(subscribe)
        if bp.get("status") != "hidden" or permissions.is_admin(me):
            shortcuts = QHBoxLayout()
            shortcuts.addWidget(button("另存为…", "ghost", self._save_as))
            if kind != "mecha":
                shortcuts.addWidget(button("复制蓝图码", "ghost", self._copy_code))
            actions.addLayout(shortcuts)
            if kind == "dyson_sphere" and local and local.get("enabled"):
                actions.addWidget(button("在游戏里应用", "gold", self._apply_dyson))
        right.addWidget(actions_card)

        rate_card = QFrame()
        rate_card.setProperty("card", True)
        rc = QVBoxLayout(rate_card)
        rc.setContentsMargins(18, 16, 18, 16)
        rc.setSpacing(6)
        stars_row = QHBoxLayout()
        stars_row.setSpacing(0)
        my = int(bp.get("my_rating") or 0)
        my_rated = bool(bp.get("my_rated"))
        rating_header = QHBoxLayout()
        rating_header.addWidget(lbl("给它打个分", "h2"))
        rating_header.addStretch(1)
        if my_rated:
            rating_header.addWidget(link_button("取消评分", self._clear_rating))
        rc.addLayout(rating_header)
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
        stars_row.addStretch(1)
        rc.addLayout(stars_row)
        if my_rated:
            note = f"已评 {my} 星。再次点击可修改评分。"
        elif me.get("id"):
            note = "选择星星评分，左侧表情代表 0 星。"
        else:
            note = "登录后即可评分。"
        rc.addWidget(lbl(note, "muted", wrap=True))
        avg = f"{float(bp.get('avg_rating')):.2f}" if bp.get("rating_count") else "—"
        rc.addWidget(lbl(f"平均 {avg} · {bp.get('rating_count', 0)} 人评 · 贝叶斯 {float(bp.get('bayes_rating') or 0):.2f}", "muted"))
        rc.addWidget(lbl("评分人数较少时，贝叶斯分会向 3 分靠拢。", "muted", wrap=True))
        right.addWidget(rate_card)

        loc_card = QFrame()
        loc_card.setProperty("card", True)
        lc = QVBoxLayout(loc_card)
        lc.setContentsMargins(18, 16, 18, 16)
        lc.setSpacing(6)
        lc.addWidget(lbl("远程订阅" if remote else "本机同步", "h2"))
        if remote:
            lc.addWidget(lbl("订阅保存在服务器。请手动另存蓝图或复制蓝图码，订阅不会写入游戏目录。", "muted", wrap=True))
        elif local and local.get("enabled"):
            folder = target_path(bp, local["location"]["blueprint_dir"]).parent
            path = QLineEdit(str(folder))
            path.setReadOnly(True)
            path.setAccessibleName("订阅目标目录")
            path.setToolTip(literal_text(str(folder)))
            path.setCursorPosition(0)
            path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            lc.addWidget(path)
            report = local.get("last_sync") or {}
            if any(x["id"] == bp["id"] for x in report.get("missing_source", [])):
                lc.addWidget(lbl("上次同步时未找到原件，请检查蓝图库。", "err", wrap=True))
            elif any(x["id"] == bp["id"] for x in report.get("errors", [])):
                lc.addWidget(lbl("上次同步出错，请检查目录后重试。", "err", wrap=True))
            elif any(x["id"] == bp["id"] for x in report.get("preserved", [])):
                lc.addWidget(lbl("上次同步已保留本机文件。", "muted"))
            elif subscribed and any(bp.get("fingerprint") == x.get("fingerprint")
                                    for x in local.get("items") or []):
                lc.addWidget(lbl(f"上次同步  {fmt_time(local.get('last_sync_at'))}", "ok"))
            else:
                lc.addWidget(lbl("订阅后同步到此目录。", "muted"))
            row = QHBoxLayout()
            row.addWidget(button("立即同步订阅", "ghost", lambda: _sync_library(self.w)))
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
        left.setContentsMargins(0, 0, 0, 0)
        right.setContentsMargins(0, 0, 0, 0)
        rightw.setFixedWidth(310)

        root.addWidget(leftw, 1)
        root.addWidget(rightw)

        set_scroll_content(self.scroll, host)
        if self._origin:
            self._origin.restore(self)
        # 只记录本次实际打开的详情。刷新、返回、预取和对比不触发写入。
        if self._track_visit:
            self._track_visit = False
            if self.w.user and bp.get("history_enabled") and bp.get("status") == "published":
                self.w.personal_page.record_visit(bp["id"])
        if self._egg_fx:
            self._egg_fx = False
            QTimer.singleShot(160, self._egg_animation)

    # ----- buttons

    def _set_unit_pref(self, pref: str) -> None:
        self.w.set_unit_pref(pref)
        self.refresh()

    def _toggle_subscribe(self) -> None:
        # 登录或跨窗口更新后，服务端状态可能已经改变。按用户点下的按钮执行。
        subscribe = not self._bp.get("subscribed")
        if not self.w.ensure_login():
            return
        api, bp_id = self.w.api, self.bp_id
        progress = "正在更新远程订阅。" if _remote_origin(self.w) else "正在更新订阅并核对本机文件。"
        run_operation(self.w, "更新订阅", progress,
                      lambda _: api.post(f"/api/blueprints/{bp_id}/subscribe", {"on": subscribe}, timeout=3600),
                      self._subscription_complete)

    def _subscription_complete(self, result):
        subscribed = result["blueprint"].get("subscribed")
        status = "已订阅" if subscribed else "已取消订阅"
        report = result.get("sync")
        if not _remote_origin(self.w) and not _sync_warnings(self, result, status) and report:
            if subscribed:
                status += "，已同步到本机"
            elif any(int(x["id"]) == self.bp_id for x in report["removed"]):
                status += "，已移除本机订阅文件"
        self.w.statusBar().showMessage(status, 5000)
        self.refresh()

    def _save_as(self) -> None:
        _save_blueprint_as(self, self.bp_id, self._bp, "另存蓝图文件")

    def _copy_code(self) -> None:
        api, bp_id = self.w.api, self.bp_id

        def copy(data):
            QGuiApplication.clipboard().setText(data.decode("utf-8", "replace"))
            self.w.statusBar().showMessage("蓝图码已复制，进游戏 Ctrl+V", 5000)

        run_operation(self.w, "复制蓝图码", "正在读取蓝图原件。",
                      lambda _: api.get_raw(f"/api/blueprints/{bp_id}/download"), copy)

    def _apply_dyson(self) -> None:
        """在游戏里一键应用：首次提示装 BepInEx 插件；然后写请求、等插件回话。"""
        if _remote_origin(self.w):
            return
        try:
            bp = self.w.api.blueprint(self.bp_id)
            local = self.w.api.get("/api/local/status")
        except ApiError as exc:
            QMessageBox.warning(self, "出错了", exc.message)
            return
        loc = local.get("location") or {}
        game_dir = loc.get("game_dir") or loc.get("game_detected") or ""
        if not game_dir:
            QMessageBox.warning(self, "找不到游戏目录", "请到「设置 → 手动设置目录」填写游戏目录并保存。")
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
        t = lbl(f"已把《{title}》发给游戏…")
        t.setWordWrap(True)
        v.addWidget(t)

        self.msg = lbl("等游戏接单…")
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

def _form_panel(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 18)
    layout.setSpacing(10)
    layout.addWidget(lbl(title, "h2"))
    return frame, layout


class _FactoryFields(QWidget):
    """投稿、重新上传和修改共用一套标签及配方校验。"""

    def __init__(self, window, bp: dict):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        tags, tags_layout = _form_panel("蓝图标签")
        self.picker = TagPicker(window, bp.get("tags_list") or [])
        tags_layout.addWidget(self.picker)
        tags_layout.addWidget(lbl("可选多个标签，方便其他玩家筛选。", "muted"))
        column.addWidget(tags)
        recipe, recipe_layout = _form_panel("生产配方")
        self.production = ProductionEditor(ProductChoiceButton, window)
        if bp:
            self.production.load_data(bp)
        recipe_layout.addWidget(self.production)
        column.addWidget(recipe)
        column.addStretch(1)
        self.production.non_manufacturing_changed.connect(
            lambda checked: self.picker.set_checked("非制造型蓝图", checked))
        self.picker.toggled.connect(self._sync_nonman)

    def _sync_nonman(self, name: str, checked: bool) -> None:
        if name == "非制造型蓝图":
            self.production.set_non_manufacturing(checked)

    def _tags(self) -> list[str]:
        tags = self.picker.selected_names()
        if self.production.is_non_manufacturing() and "非制造型蓝图" not in tags:
            tags.append("非制造型蓝图")
        return tags

    def draft_data(self) -> dict:
        return {"tags_list": self._tags(), **self.production.draft_data()}

    def collect(self) -> dict:
        return {"tags": ", ".join(self._tags()), **self.production.collect()}


class SubmitPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self._new_version = None
        self._version_of = None
        self._draft = None
        self._pending: dict[Path, dict] = {}
        self._footer: QWidget | None = None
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

    def flush_draft(self) -> bool:
        """切页、登出、关闭窗口前立即保存，走原表单绑定的账号。"""
        return self._draft.flush() if self._draft else True

    def reset_account(self) -> None:
        # 写入失败的内容仍留在 _pending，按原账号及原投稿路径重试。
        self.flush_draft()
        self._draft = self._new_version = self._version_of = None
        self._set(QWidget())

    def flush_pending(self) -> bool:
        """重试当前表单和其他尚未写入磁盘的草稿。"""
        from .drafts import retry_pending

        saved = self.flush_draft()
        return retry_pending(self._pending, self._draft.path if self._draft else None) and saved

    def _set(self, widget: QWidget, footer: QWidget | None = None) -> None:
        for old in (self._content, self._footer):
            if old is not None:
                old.hide()
                old.setParent(None)
                old.deleteLater()
        self._content, self._footer = widget, footer
        self.area.addWidget(widget, 1)
        if footer is not None:
            self.area.addWidget(footer)

    def refresh(self) -> None:
        self.flush_draft()
        self._draft = None
        u = self.w.user
        if not u:
            self._new_version = self._version_of = None
            self._show_login()
        elif not (u.get("can_upload") or u.get("role") == "admin"):
            self._new_version = self._version_of = None
            self._show_claim()
        else:
            self._show_form()

    # ----- 状态一：没登录

    def _show_login(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(lbl("发布蓝图", "h1"))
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
        row.addWidget(button(login_label(self.w), "primary", lambda: self.w.open_login()))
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
        v.addWidget(lbl("发布蓝图", "h1"))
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
        from ..kinds import DEFAULT_CATEGORIES, selectable_category
        from .drafts import SubmissionDraft, version_receipt

        # 只把新版关联带进本次表单，离开后从侧栏发新稿不会关联到旧图。
        report, source = self._new_version, self._version_of or {}
        self._new_version = self._version_of = None
        updating = bool(report or source)
        original_kind = (report or {}).get("blueprint_kind") or source.get("kind") or "factory"
        draft = SubmissionDraft(self.w, source, report, self._pending)
        restored = draft.load(original_kind if updating else "")
        user_id = self.w.user.get("id")
        target = f"reports/{report['id']}" if report else f"blueprints/{source['id']}" if source else ""
        pending_link = restored.get("pending_link")
        # 重启后仍按开始编辑时的版本核对，旧草稿缺少此信息时只允许关联空记录。
        prior_version = (restored.get("expected_new_blueprint_id") if restored
                         else (report or {}).get("new_blueprint_id"))

        def switch_to_new() -> None:
            if not draft.flush():
                QMessageBox.warning(self, "草稿未保存", "写入失败，已保留当前表单。请检查磁盘后重试。")
                return
            self.refresh()

        def reload_form() -> None:
            self._new_version, self._version_of = report, source
            self.refresh()

        def reset_form() -> None:
            prompt = ("放弃待关联记录？已经上传的新版仍会保留在蓝图库中。" if pending_link
                      else "清空本次填写的内容？此操作无法撤销。")
            if draft.read_error:
                prompt = "永久删除无法读取的草稿文件？此操作无法撤销。"
            if QMessageBox.question(self, "清空草稿", prompt,
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                draft.discard()
            except OSError as exc:
                QMessageBox.warning(self, "草稿无法清空", str(exc))
                return
            reload_form()

        host = QWidget()
        content = QVBoxLayout(host)
        content.setSizeConstraint(QLayout.SetMinimumSize)
        content.setContentsMargins(0, 0, 6, 4)
        content.setSpacing(14)
        heading = QHBoxLayout()
        heading.addWidget(lbl("上传新版本" if updating else "发布蓝图", "h1"))
        if updating:
            heading.addWidget(lbl(f"反馈 #{report['id']}" if report else f"蓝图 #{source['id']}", "stat"))
        heading.addStretch(1)
        heading.addWidget(draft.status)
        heading.addSpacing(12)
        heading.addWidget(link_button("清空草稿", reset_form))
        if updating:
            heading.addSpacing(12)
            heading.addWidget(link_button("切回独立投稿", switch_to_new))
        content.addLayout(heading)
        if origin := _remote_origin(self.w):
            content.addWidget(lbl(f"投稿目标  {origin}。草稿仅保存在这台电脑。", "muted", wrap=True))
        if draft.read_error:
            # 不初始化空白表单，否则下一次自动保存会覆盖暂时无法读取的原稿。
            detail = lbl(f"原草稿已保留。请检查文件和读取权限后重试。\n{draft.read_error}", "muted", wrap=True)
            detail.setTextFormat(Qt.PlainText)
            content.addWidget(detail)
            content.addWidget(button("重试读取", "primary", reload_form), 0, Qt.AlignLeft)
            content.addStretch(1)
            self._set(host)
            return

        columns = QHBoxLayout()
        columns.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(14)
        file_card, files = _form_panel("蓝图文件")
        file_row = QHBoxLayout()
        kind_combo = QComboBox()
        kind_combo.setAccessibleName("蓝图类型")
        for text, data in KIND_OPTIONS:
            kind_combo.addItem(text, data)
        kind_combo.setCurrentIndex(max(0, kind_combo.findData(restored.get("kind", original_kind))))
        kind_combo.setEnabled(not updating)
        file_row.addWidget(kind_combo, 1)
        file_btn = button("选择文件…", "ghost")
        file_row.addWidget(file_btn)
        files.addLayout(file_row)
        drop = FileDropLabel()
        drop.setTextFormat(Qt.PlainText)
        drop.setMinimumHeight(72)
        files.addWidget(drop)
        code_label = lbl("或粘贴蓝图码", "muted")
        files.addWidget(code_label)
        text_edit = QPlainTextEdit()
        text_edit.setAccessibleName("蓝图码")
        text_edit.setFixedHeight(110)
        text_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        files.addWidget(text_edit)
        left.addWidget(file_card)

        meta_card, meta = _form_panel("基本信息")
        meta.addWidget(lbl("标题", "muted"))
        title_edit = QLineEdit()
        title_edit.setAccessibleName("标题")
        title_edit.setPlaceholderText("留空时使用蓝图名称或文件名")
        if kind_combo.currentData() != "dyson_sphere":
            title_edit.setMaxLength(100)
        title_edit.setText(restored.get("title", (report or {}).get("blueprint_title") or source.get("title") or ""))
        meta.addWidget(title_edit)
        meta.addWidget(lbl("蓝图分类（必选）", "muted"))
        category = QComboBox()
        category.setObjectName("submitCategory")
        category.setAccessibleName("蓝图分类")
        category.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        category.addItem("请选择蓝图分类", "")
        saved_category = restored.get("category_path", "")
        try:
            response = self.w.api.get("/api/submission-categories")
            choices = response.get("categories") if isinstance(response, dict) else None
        except ApiError:
            choices = None
        if not isinstance(choices, list):
            choices = DEFAULT_CATEGORIES
            if selectable_category(saved_category) and saved_category not in choices:
                # 暂时离线仍可继续编辑，实际发布由服务端重新检查。
                choices = (*choices, saved_category)
            meta.addWidget(lbl("暂时无法获取分类目录，发布时将重新校验所选分类。", "muted", wrap=True))
        for path in choices:
            if selectable_category(path):
                category.addItem(path.replace("/", " › "), path)
        meta.addWidget(category)
        meta.addWidget(lbl("请严格考虑蓝图分类，任何人都有权对蓝图分类是否错误提出异议（分类错误可能导致蓝图进入裁决庭）。",
                           "muted", wrap=True))
        equivalent_label = lbl("戴森球当量（可选）", "muted")
        equivalent = EquivalentEdit(title_edit)
        equivalent.setText(restored.get("dyson_equivalent_input", ""))
        equivalent_help = lbl("手填优先。留空时从标题末尾的 --数字 识别，否则显示未知。", "muted", wrap=True)
        for field in (equivalent_label, equivalent, equivalent_help):
            meta.addWidget(field)
        meta.addWidget(lbl("说明", "muted"))
        desc_edit = QPlainTextEdit()
        desc_edit.setAccessibleName("说明")
        desc_edit.setPlaceholderText("介绍用途、摆放条件和注意事项…")
        desc_edit.setFixedHeight(96)
        description = f"反馈 #{report['id']} 的新版本。" if report else source.get("description") or ""
        desc_edit.setPlainText(restored.get("description", description))
        meta.addWidget(desc_edit)
        left.addWidget(meta_card)
        left.addStretch(1)
        columns.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(14)
        factory = _FactoryFields(self.w, restored or source)
        right.addWidget(factory)
        right.addStretch(1)
        columns.addLayout(right, 1)
        content.addLayout(columns)
        content.addStretch(1)

        footer = QFrame()
        footer.setProperty("card", True)
        bottom = QHBoxLayout(footer)
        bottom.setContentsMargins(18, 12, 18, 12)
        bottom.setSpacing(12)
        bottom.addWidget(lbl("使用积分", "h3"))
        price_spin = QSpinBox()
        price_spin.setAccessibleName("使用积分")
        maxp = int(self.w.user.get("max_price", 1))
        price_spin.setRange(0, maxp)
        price_spin.setMinimumWidth(88)
        price_spin.setValue(int((restored or source).get("price", 1)))
        bottom.addWidget(price_spin)
        price_note = lbl(f"0 为免费，最高可设 {maxp} 积分", "muted")
        bottom.addWidget(price_note)
        bottom.addStretch(1)
        submit_btn = button("发布新版本" if updating else "发布蓝图", "primary")
        submit_btn.setMinimumWidth(128)
        bottom.addWidget(submit_btn)

        state = {"file_name": "", "content_base64": "", "file_size": 0}
        if report:
            state["expected_new_blueprint_id"] = prior_version

        def capture() -> dict:
            return {"kind": kind_combo.currentData(), "title": title_edit.text(),
                    "category_path": category.currentData(),
                    "dyson_equivalent_input": equivalent.text(),
                    "description": desc_edit.toPlainText(), "price": price_spin.value(),
                    "text": text_edit.toPlainText(), "pending_link": pending_link,
                    **state, **factory.draft_data()}

        def clear_file() -> None:
            state.update(file_name="", content_base64="", file_size=0)
            equivalent.set_fallback("")
            drop.setToolTip("")
            drop.setText("拖入机甲文件（.mecha）" if kind_combo.currentData() == "mecha"
                         else "拖入蓝图文件（.txt 或 .mecha），自动识别类型")

        def set_file(name: str, content_base64: str, size: int) -> None:
            state.update(file_name=name, content_base64=content_base64, file_size=size)
            equivalent.set_fallback(Path(name).stem)
            drop.setToolTip(literal_text(name))
            name = drop.fontMetrics().elidedText(name, Qt.ElideMiddle, max(220, drop.width() - 120))
            drop.setText(f"已选择  {name}  ·  {fmt_bytes(size)}")

        def apply_kind() -> None:
            kind = kind_combo.currentData()
            category.setCurrentIndex(0)
            for field in (equivalent_label, equivalent, equivalent_help):
                field.setVisible(kind == "dyson_sphere")
            # 戴森球标题由服务端验长，输入框截断会把尾部数字识别成另一个值。
            if kind == "dyson_sphere":
                title_edit.setMaxLength(32767)
            elif not title_edit.text():
                title_edit.setMaxLength(100)
            factory.setVisible(kind == "factory")
            if kind == "factory":
                left.insertWidget(1, meta_card)
            else:
                right.insertWidget(0, meta_card)
            for widget in (code_label, text_edit):
                widget.setVisible(kind != "mecha")
            prefix = DYSON_PREFIX if kind == "dyson_sphere" else PREFIX
            text_edit.setPlaceholderText(f"从游戏复制以 {prefix} 开头的完整蓝图码")
            clear_file()

        def load_file(path: str) -> None:
            p = Path(path)
            try:
                if p.stat().st_size > MAX_TEXT_BYTES:
                    raise ValueError("文件超过 16 MB，请检查所选文件。")
                raw = p.read_bytes()
                if p.suffix.lower() == ".mecha":
                    kind, code = "mecha", ""
                else:
                    code = raw.decode("utf-8-sig").strip()
                    if not code.startswith((PREFIX, DYSON_PREFIX)):
                        raise ValueError("请选择游戏导出的蓝图文件。")
                    kind = "dyson_sphere" if code.startswith(DYSON_PREFIX) else "factory"
                if updating and kind != original_kind:
                    raise ValueError("新版本的蓝图类型必须和原蓝图一致。")
            except UnicodeDecodeError:
                QMessageBox.warning(self, "读取失败", "蓝图文本请使用 UTF-8 编码。")
                return
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "读取失败", str(exc))
                return
            kind_combo.setCurrentIndex(kind_combo.findData(kind))
            with QSignalBlocker(text_edit):
                text_edit.setPlainText(code)
            set_file(p.name, base64.b64encode(raw).decode("ascii") if kind == "mecha" else "", len(raw))
            draft.changed()

        def pick_file() -> None:
            path, _ = QFileDialog.getOpenFileName(self, "选择蓝图文件", "",
                                                  "蓝图文件 (*.txt *.mecha);;所有文件 (*)")
            if path:
                load_file(path)

        def show_pending_link() -> None:
            # 已上传的蓝图内容固定，避免把后续编辑误认为已经提交。
            for field in (file_card, meta_card, factory, price_spin):
                field.setEnabled(False)
            price_note.setText(f"新版 #{pending_link['id']} 已上传，尚待关联")
            submit_btn.setText("重试关联")

        def finish_upload(bp: dict) -> None:
            if updating:
                payload = {"new_blueprint_id": int(bp["id"])}
                if report:
                    payload["expected_new_blueprint_id"] = prior_version
                try:
                    self.w.api.post(f"/api/{target}/new-version", payload)
                except ApiError as exc:
                    show_pending_link()
                    hint = ("请返回原反馈核对当前版本。" if report and exc.status == 409
                            else "点「重试关联」即可继续。")
                    QMessageBox.warning(self, "新版本已上传，关联失败", f"{exc.message}\n{hint}")
                    return
            try:
                draft.discard()
            except OSError as exc:
                QMessageBox.warning(self, "发布成功，未能删除本机草稿", str(exc))
            if updating:
                message = "举报者会收到新版本提示。" if report else "旧蓝图有了「查看新版本」的入口。"
                QMessageBox.information(self, "新版本上传好了", message)
            else:
                QMessageBox.information(self, "发布成功", literal_text(f"《{bp.get('title', '')}》已经进蓝图库了。"))
            self.w.open_detail(int(bp["id"]))

        def do_submit() -> None:
            nonlocal pending_link
            if (self.w.user or {}).get("id") != user_id:
                QMessageBox.warning(self, "账号已变更", "请重新进入投稿页面。")
                return
            draft.flush()
            if pending_link:
                try:
                    bp = self.w.api.blueprint(pending_link["id"])
                    if version_receipt(bp, user_id, target, original_kind) != pending_link:
                        raise ValueError("新版与本次上传记录不一致，未执行关联。")
                except (ApiError, ValueError) as exc:
                    QMessageBox.warning(self, "无法关联新版", str(exc))
                    return
                finish_upload(bp)
                return
            path = category.currentData()
            if not path:
                QMessageBox.information(self, "缺少分类", "请先选择蓝图分类。")
                scroll.ensureWidgetVisible(category)
                category.setFocus()
                return
            kind = kind_combo.currentData()
            body = {
                "category": path.partition("/")[0], "category_path": path,
                "kind": kind, "file_name": state["file_name"],
                "title": title_edit.text().strip(),
                "price": price_spin.value(),
                "description": desc_edit.toPlainText().strip(),
            }
            if kind == "mecha":
                if not state["content_base64"]:
                    QMessageBox.information(self, "还差文件", "请先选择一个 .mecha 文件。")
                    return
                body["content_base64"] = state["content_base64"]
            else:
                body["text"] = text_edit.toPlainText().strip()
                if not body["text"]:
                    QMessageBox.information(self, "缺少蓝图", "请选择文件或粘贴蓝图码。")
                    text_edit.setFocus()
                    return
            if kind == "factory":
                try:
                    body.update(factory.collect())
                except ValueError as exc:
                    QMessageBox.information(self, "请检查生产配方", str(exc))
                    return
            elif kind == "dyson_sphere":
                if not equivalent.valid():
                    return
                body.update(equivalent.changes())
            try:
                r = self.w.api.post("/api/blueprints", body)
                bpx = r["blueprint"]
            except ApiError as exc:
                if exc.status == 409 and exc.data.get("blueprint_id"):
                    yes = QMessageBox.question(
                        self, "这张蓝图已经有了",
                        literal_text(exc.message + "\n\n要不要打开已有的那张？"),
                        QMessageBox.Yes | QMessageBox.No)
                    if yes == QMessageBox.Yes:
                        self.w.open_detail(int(exc.data["blueprint_id"]))
                else:
                    QMessageBox.warning(self, "投稿没成", exc.message)
                return

            if updating:
                try:
                    pending_link = version_receipt(bpx, user_id, target, original_kind)
                except ValueError as exc:
                    QMessageBox.warning(self, "新版本已上传，无法关联", str(exc))
                    return
                # 上传和关联是两个请求。先记住这次成功结果，重启后也能只重试第二步。
                draft.flush()
            finish_upload(bpx)

        kind_combo.currentIndexChanged.connect(apply_kind)
        text_edit.textChanged.connect(clear_file)
        file_btn.clicked.connect(pick_file)
        drop.fileDropped.connect(load_file)
        submit_btn.clicked.connect(do_submit)
        apply_kind()
        if restored:
            category.setCurrentIndex(max(0, category.findData(saved_category)))
            text_edit.setPlainText(restored["text"])
            if restored["file_name"]:
                set_file(restored["file_name"], restored["content_base64"], restored["file_size"])
        if pending_link:
            show_pending_link()
        draft.watch(capture)
        for signal in (kind_combo.currentIndexChanged, category.currentIndexChanged,
                       title_edit.textChanged, desc_edit.textChanged,
                       equivalent.textChanged,
                       price_spin.valueChanged, text_edit.textChanged, factory.picker.toggled,
                       factory.production.changed):
            signal.connect(draft.changed)
        self._draft = draft
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        self._set(scroll, footer)



# --------------------------------------------------------------------------- #
# 我的（游客入口 / 订阅与反馈 / 蓝图编辑）
# --------------------------------------------------------------------------- #

class MePage(QWidget):
    """未登录的「我的」入口。登录后由 MainWindow 直接进入个人主页。"""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window

    def refresh(self) -> None:
        if self.layout() is not None:
            return
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 18)
        v.setSpacing(8)
        v.addWidget(lbl("我的", "h1"))
        v.addStretch(1)
        v.addWidget(lbl("先登录", "h2"), 0, Qt.AlignCenter)
        v.addWidget(lbl("登录后可查看自己的投稿、订阅和反馈。", "muted"), 0, Qt.AlignCenter)
        v.addWidget(button(login_label(self.w), "primary", self.w.open_login), 0, Qt.AlignCenter)
        v.addStretch(1)

    # ----- 我的订阅

    def _subs_tab(self, subs: list[dict]) -> QWidget:
        if not subs:
            w = QWidget()
            v = QVBoxLayout(w)
            t = lbl("还没有订阅的蓝图。", "muted")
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

    # ----- 蓝图详情的编辑操作

    def _edit_my_bp(self, bp: dict, after=None) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("修改我的蓝图")
        dlg.resize(620, 650)
        dlg.setMinimumWidth(500)
        outer = QVBoxLayout(dlg)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        fields = QVBoxLayout(host)
        fields.setSizeConstraint(QLayout.SetMinimumSize)
        fields.setContentsMargins(4, 4, 12, 4)
        form = QFormLayout()
        title = QLineEdit(bp.get("title") or "")
        equivalent = EquivalentEdit(title, bp) if bp.get("kind") == "dyson_sphere" else None
        if equivalent is None:
            title.setMaxLength(200)
        desc = QPlainTextEdit(bp.get("description") or "")
        desc.setFixedHeight(90)
        price = QSpinBox()
        price.setRange(0, int(self.w.user.get("max_price", 1)))
        price.setValue(int(bp.get("price") or 0))
        form.addRow("标题", title)
        if equivalent is not None:
            form.addRow("戴森球当量（可选）", equivalent)
        form.addRow("说明", desc)
        form.addRow("使用积分", price)
        fields.addLayout(form)
        factory = None
        if (bp.get("kind") or "factory") == "factory":
            factory = _FactoryFields(self.w, bp)
            fields.addWidget(factory)
        fields.addStretch(1)
        scroll.setWidget(host)
        outer.addWidget(scroll)

        def save_changes() -> None:
            payload = {"title": title.text().strip(), "price": price.value(),
                       "description": desc.toPlainText().strip()}
            if equivalent is not None:
                if not equivalent.valid():
                    return
                payload.update(equivalent.changes())
            try:
                if factory:
                    payload.update(factory.collect())
                self.w.api.post(f"/api/my/blueprints/{bp['id']}/edit", payload)
            except ValueError as exc:
                QMessageBox.information(dlg, "请检查生产配方", str(exc))
                return
            except ApiError as exc:
                QMessageBox.warning(dlg, "保存失败", exc.message)
                return
            dlg.accept()

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(button("取消", "ghost", dlg.reject))
        buttons.addWidget(button("保存", "primary", save_changes))
        outer.addLayout(buttons)
        if dlg.exec() == QDialog.Accepted:
            self.w.statusBar().showMessage("蓝图信息已保存", 3000)
            (after or self.w.refresh_current)()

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
            (after or self.w.refresh_current)()
        except ApiError as exc:
            QMessageBox.warning(self, "预览图换不了", exc.message)

    # ----- 举报与反馈

    STATUS_LABEL = {
        "open": "待处理", "new_version": "已有新版", "arbitration": "评审中",
        "resolved": "已处理", "dismissed": "已驳回", "arbitration_void": "裁决流局",
    }

    def _feedback_tab(self, fb: dict) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 8, 8, 8)
        column.setSpacing(10)
        for key, title in (("authored", "收到的举报与反馈"), ("reported", "我提交的举报与反馈")):
            reports = fb.get(key) or []
            column.addWidget(lbl(f"{title}  ·  {len(reports)}", "h2"))
            if not reports:
                column.addWidget(lbl("暂时没有记录。", "muted"))
            for report in reports:
                column.addWidget(self._feedback_card(report, key == "authored"))
        column.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _feedback_card(self, report: dict, received: bool) -> QWidget:
        case_id = report.get("arbitration_id")
        status = report.get("status") or ("arbitration" if case_id else "open")
        card = QFrame()
        card.setProperty("card", True)
        body = QVBoxLayout(card)
        body.setContentsMargins(16, 12, 16, 12)
        body.setSpacing(6)
        head = QHBoxLayout()
        title = f"《{report.get('blueprint_title') or '蓝图'}》"
        original = link_button(title.replace("&", "&&"), lambda: self.w.open_detail(int(report["blueprint_id"])))
        original.setToolTip(literal_text(title))
        original.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(original, 1)
        head.addWidget(lbl(self.STATUS_LABEL.get(status, "已记录"), "stat"))
        body.addLayout(head)
        meta = f"反馈 #{report['id']}  ·  {fmt_time(report.get('created_at'))}"
        if received:
            level = self.w.level_name_of({"level": report.get("reporter_level")})
            meta += f"  ·  举报人 {report.get('reporter_name') or '—'}（{level}）"
        body.addWidget(lbl(meta, "muted", wrap=True))
        for key, role in (("reason", "h3"), ("detail", "muted")):
            if report.get(key):
                text = lbl(report[key], role, wrap=True)
                policy = text.sizePolicy()
                policy.setHorizontalPolicy(QSizePolicy.Ignored)
                text.setSizePolicy(policy)
                body.addWidget(text)
        actions = QHBoxLayout()
        if report.get("new_blueprint_id"):
            actions.addWidget(link_button("查看新版本", lambda: self.w.open_detail(int(report["new_blueprint_id"]))))
            if not received and not case_id:
                body.addWidget(lbl("请核对修复情况。新版仍有问题时，可在新版详情继续反馈。", "muted", wrap=True))
        if case_id:
            actions.addWidget(link_button("查看裁决", lambda: self.w.arbitration_page.open_case(int(case_id))))
        elif received and status in ("open", "new_version") and permissions.level_of(self.w.user) != 6:
            if self.w.user.get("can_upload") or permissions.is_admin(self.w.user):
                actions.addWidget(button("上传新版本", "primary", lambda: self.w.submit_page.start_new_version(report)))
            actions.addWidget(button("申请裁决", "ghost", lambda: self._open_arbitration(report)))
        if actions.count():
            actions.addStretch(1)
            body.addLayout(actions)
        return card

    def _open_arbitration(self, report: dict) -> None:
        text = ""
        while True:
            text, ok = QInputDialog.getMultiLineText(
                self, f"申请裁决 · 反馈 #{report['id']}",
                "提交后公开举报和申诉，进入 48 小时评审，不能再为本条反馈关联新版。\n"
                "请说明分歧或复现条件，最多 2000 字。", text)
            if not ok:
                return
            if len(text.strip()) <= 2000:
                break
            QMessageBox.warning(self, "申诉过长", "申诉内容不能超过 2000 字。")
        try:
            result = self.w.api.post(f"/api/reports/{report['id']}/arbitration", {"appeal_text": text.strip()})
        except ApiError as exc:
            QMessageBox.warning(self, "申请裁决失败", literal_text(exc.message))
            return
        self.w.arbitration_page.open_case(int(result["case"]["id"]))


class ProfilePage(QWidget):
    """个人主页：头像、称号、B站、统计、TA 的蓝图。"""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.uid: int | None = None
        self.request = LatestRequest(self)
        self.request.loaded.connect(self._render)
        self.request.failed.connect(self._load_failed)
        self._tabs = None
        self._origin = None
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 16, 28, 16)
        self.area.setSpacing(8)
        top = QHBoxLayout()
        self.back_button = link_button("← 返回蓝图广场", self.w.go_back)
        self.back_button.setToolTip("返回上一个页面（Alt+←）")
        top.addWidget(self.back_button)
        top.addStretch(1)
        self.area.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.area.addWidget(self.scroll, 1)
        self.reset_account()

    def load(self, uid: int, origin=None) -> None:
        self.uid = int(uid)
        self.refresh(origin)

    def refresh(self, origin=None) -> None:
        if self.uid is None:
            return
        self._tabs = None
        if self.w.user and self.w.user.get("id") == self.uid:
            tabs = self._tabs = QTabWidget()
            tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
            for name in ("我的主页", "投稿管理", "举报与反馈", "我的订阅"):
                tabs.addTab(self._placeholder("正在加载…"), name)
            tabs.setCurrentIndex(self.active_tab)
            tabs.currentChanged.connect(self._read_tab)
            set_scroll_content(self.scroll, tabs)
            self._read_tab(tabs.currentIndex(), origin)
        else:
            set_scroll_content(self.scroll, self._placeholder("正在加载作者主页…"))
            self._read_tab(ProfileTab.OVERVIEW, origin)

    def _read_tab(self, tab, origin=None):
        if self._tabs is not None:
            self.active_tab = tab
            self._tabs.currentWidget().setEnabled(False)
        self._origin = origin
        params = {
            "page": self.uploads_page, "page_size": 30,
            "q": self.uploads_q, "kind": self.uploads_kind, "sort": self.uploads_sort,
            "category_path": self.uploads_category, "version_family": self.uploads_version,
            "product": self.uploads_product, "tag_view": self.uploads_tag_view,
        }
        api, uid = self.w.api, self.uid
        self.request.start(lambda: fetch_profile(api, uid, tab, params))

    def _load_failed(self, message):
        widget = self._placeholder(message)
        widget.layout().insertWidget(1, button("重新加载", "ghost", self.refresh), 0, Qt.AlignLeft)
        self._show_content(widget)

    def _render(self, data):
        tab = self.active_tab if self._tabs is not None else ProfileTab.OVERVIEW
        if tab == ProfileTab.UPLOADS:
            content = self._self_uploads_tab(*data)
        elif tab == ProfileTab.FEEDBACK:
            content = self.w.me_page._feedback_tab(data)
        elif tab == ProfileTab.SUBSCRIPTIONS:
            content = self.w.me_page._subs_tab(data)
        else:
            content = self._overview(data)
        self._show_content(content)

    def _show_content(self, content):
        tabs = self._tabs
        if tabs is None:
            set_scroll_content(self.scroll, content)
        else:
            index = tabs.currentIndex()
            old, name = tabs.currentWidget(), tabs.tabText(index)
            with QSignalBlocker(tabs):
                tabs.removeTab(index)
                tabs.insertTab(index, content, name)
                tabs.setCurrentIndex(index)
            old.deleteLater()
        if self._origin:
            origin, self._origin = self._origin, None
            restore_after_layout(self, origin, content)

    def _overview(self, r):
        from .cosmetics import profile_name, title_badge
        from .profile_widgets import connection_tile, profile_stat

        u = r.get("user") or {}
        st = r.get("stats") or {}
        is_self = bool(self.w.user and self.w.user.get("id") == self.uid == u.get("id"))
        buid = bilibili_uid(u.get("bilibili_uid"))
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 8 if is_self else 0, 8, 8)
        v.setSpacing(12)
        head = QFrame()
        head.setObjectName("profileHeader")
        head.setStyleSheet("""
            QFrame#profileHeader { border: 1px solid #244550; border-radius: 14px;
                background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #10313a,stop:0.72 #0b2029); }
        """)
        hl = QGridLayout(head)
        hl.setContentsMargins(18, 16, 18, 16)
        hl.setColumnStretch(1, 1)
        hl.setHorizontalSpacing(16)
        hl.setVerticalSpacing(4)
        av = QLabel()
        avatar = make_avatar_pixmap(u, 144)
        avatar.setDevicePixelRatio(2)
        av.setPixmap(avatar)
        av.setFixedSize(80, 80)
        av.setAlignment(Qt.AlignCenter)
        hl.addWidget(av, 0, 0, 2 if buid else 1, 1, Qt.AlignVCenter)
        info = QVBoxLayout()
        info.setSpacing(4)
        info.setAlignment(Qt.AlignVCenter)
        nh = QHBoxLayout()
        nh.setSpacing(10)
        nh.addWidget(profile_name(u))
        if u.get("sponsor_active"):
            badge = lbl("✦ 星冕赞助者")
            badge.setStyleSheet("background: #362e1b; color: #f4d899; font-size: 11px;"
                                "font-weight: 600; padding: 3px 7px; border-radius: 5px;")
            nh.addWidget(badge, 0, Qt.AlignVCenter)
        title = title_badge(u)
        if title:
            nh.addWidget(title)
        nh.addStretch(1)
        if not is_self:
            following = bool(r.get("is_following"))
            nh.addWidget(button("已关注" if following else "＋ 关注",
                                "ghost" if following else "primary",
                                lambda: self._toggle_follow(following)))
        info.addLayout(nh)
        badges = [self.w.level_name_of(u), u.get("author_level_name") or f"Lv.{u.get('author_level') or 1}"]
        if u.get("username"):
            badges.append("@" + u["username"])
        meta = ElidedLabel("   ·   ".join(badges))
        meta.setProperty("role", "muted")
        info.addWidget(meta)
        if u.get("bio"):
            bio = ElidedLabel(u["bio"])
            bio.setToolTip(literal_text(u["bio"]))
            bio.setStyleSheet("color: #c2d7dd;")
            info.addWidget(bio)
        hl.addLayout(info, 0, 1)
        if buid:
            url = "https://space.bilibili.com/" + buid
            br = QHBoxLayout()
            br.setSpacing(16)
            br.addWidget(link_button(f"B站主页：space.bilibili.com/{buid} ↗",
                                     lambda: self._open_bili(url)))
            br.addWidget(link_button("复制链接", lambda: self._copy_bili(url)))
            br.addStretch(1)
            hl.addLayout(br, 1, 1, 1, 2)

        connections = QHBoxLayout()
        connections.setSpacing(8)
        for key, title, name in (("following", "关注", "profileFollowing"),
                                 ("followers", "粉丝", "profileFollowers")):
            action = (lambda k=key: self.w.open_connections(k)) if is_self else None
            connections.addWidget(connection_tile(title, st.get(key) or 0, name, action), 1)
        hl.addLayout(connections, 0, 2, Qt.AlignVCenter)
        v.addWidget(head)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        bps = r.get("blueprints") or []
        total = st.get("blueprints") or r.get("blueprint_total") or len(bps)
        stats.addWidget(profile_stat("蓝图", total), 1)
        stats.addWidget(profile_stat("总使用", st.get("uses") or 0), 1)
        stats.addWidget(profile_stat("评分", st.get("avg_rating"), rating_count=st.get("rating_count") or 0), 1)
        if is_self and u.get("points") is not None:
            stats.addWidget(profile_stat("积分", u["points"]), 1)
        stats.addWidget(profile_stat("作者经验", u.get("author_exp") or 0), 1)
        v.addLayout(stats)
        heading = QHBoxLayout()
        heading.addWidget(lbl("我的蓝图" if is_self else "TA 的蓝图", "h2"))
        heading.addStretch()
        if bps and total > len(bps):
            heading.addWidget(lbl(f"展示 {len(bps)} 张", "muted"))
        v.addLayout(heading)
        if not bps:
            empty = QFrame()
            empty.setObjectName("profileEmpty")
            empty.setStyleSheet("QFrame#profileEmpty { background: #091c24; border: 1px dashed #26434f;"
                                "border-radius: 14px; }")
            layout = QVBoxLayout(empty)
            layout.setContentsMargins(16, 32, 16, 32)
            layout.setSpacing(12)
            icon = QLabel()
            icon.setPixmap(QIcon(str(asset_path("icons/planetary-icon-80.png"))).pixmap(46, 46))
            layout.addWidget(icon, 0, Qt.AlignHCenter)
            message = "你还没有发布蓝图。" if is_self else "TA 还没有发布蓝图。"
            layout.addWidget(lbl(message, "muted"), 0, Qt.AlignHCenter)
            v.addWidget(empty)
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
        return host

    def _toggle_follow(self, following: bool) -> None:
        if not self.w.ensure_login():
            return
        try:
            self.w.api.post(f"/api/users/{self.uid}/follow", {"on": not following})
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "关注失败", exc.message)

    def _open_bili(self, url: str) -> None:
        if not open_external_url(url):
            QMessageBox.information(self, "链接没打开", "手动复制到浏览器：\n" + url)

    def _copy_bili(self, url: str) -> None:
        QApplication.clipboard().setText(url)
        self.w.statusBar().showMessage("已复制 B 站链接：" + url, 4000)

    def _self_uploads_tab(self, views, facets, data) -> QWidget:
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
        self.active_tab = ProfileTab.UPLOADS
        self.refresh()

    def reset_account(self) -> None:
        self.request.invalidate()
        self._tabs = None
        set_scroll_content(self.scroll, QWidget())
        self.active_tab = ProfileTab.OVERVIEW
        self._origin = None
        self._uploads_total = 0
        self.uploads_q = ""
        self.uploads_kind = ""
        self.uploads_sort = "composite"
        self.uploads_category = ""
        self.uploads_version = ""
        self.uploads_product = ""
        self.uploads_tag_view = ""
        self.uploads_page = 1

    def _reset_uploads_filters(self) -> None:
        self.reset_account()
        self.active_tab = ProfileTab.UPLOADS
        self.refresh()

    def _self_uploads_go(self, delta: int) -> None:
        pages = max(1, (self._uploads_total + 29) // 30)
        self.uploads_page = max(1, min(pages, self.uploads_page + delta))
        self.active_tab = ProfileTab.UPLOADS
        self.refresh()

    @staticmethod
    def _placeholder(text: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        message = lbl(text, "muted", wrap=True)
        message.setTextFormat(Qt.PlainText)
        v.addWidget(message)
        v.addStretch(1)
        return w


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
        v.addWidget(lbl("只展示选择公开的赞助者，按赞助时间先后排列。", "muted", wrap=True))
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
        set_scroll_content(self.scroll, host)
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
        self.listv.addWidget(lbl(f"公开名单 · {data.get('total', len(rows))} 人", "h3"))
        if not rows:
            self.listv.addWidget(lbl("公开名单中没有匹配项。" if q else "暂无公开的星冕赞助者。", "muted"))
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

    def refresh(self, *, selection=None) -> None:
        from .shop import Wardrobe

        u = self.w.user
        if not u:
            w = QWidget()
            v = QVBoxLayout(w)
            v.addWidget(lbl("积分商城", "h1"))
            v.addWidget(lbl("登录后可以签到、拿积分换装扮，也可以查看星冕赞助者名单。", "muted"))
            row = QHBoxLayout()
            row.addWidget(button(login_label(self.w), "primary", self.w.open_login))
            row.addWidget(button("赞助者名单 →", "ghost", self._open_sponsors))
            row.addStretch(1)
            v.addLayout(row)
            v.addStretch(1)
            self._set(w)
            return
        try:
            shop = self.w.api.get("/api/shop")
            wallet = shop.get("wallet") or self.w.api.get("/api/me/wallet")
        except ApiError as exc:
            QMessageBox.warning(self, "加载失败", exc.message)
            return

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 8)
        v.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(lbl("积分商城", "h1"))
        heading.addSpacing(12)
        heading.addWidget(lbl(f"当前积分 {wallet.get('points', 0)}", "h2"))
        level = ElidedLabel(f"作者等级 {wallet.get('author_level_name', '')}"
                            f" · 最高定价 {wallet.get('max_price', 1)} 积分")
        level.setProperty("role", "muted")
        heading.addWidget(level, 1)
        if wallet.get("checked_in_today"):
            heading.addWidget(lbl("今日已签到", "stat"))
        else:
            heading.addWidget(lbl(f"每日 +{economy.CHECKIN_BASE} 积分", "muted"))
            heading.addWidget(button("今天签到", "gold", self._checkin))
        v.addLayout(heading)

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

        v.addWidget(Wardrobe(u, shop.get("items") or [], wallet.get("points", 0),
                             scroll, self._buy, self._equip, selection))

        # 赞助（不是会员；没有功能特权）
        sp = QFrame()
        sp.setProperty("card", True)
        spl = QVBoxLayout(sp)
        spl.setContentsMargins(18, 12, 18, 12)
        spl.setSpacing(6)
        spl.addWidget(lbl("赞助", "h2"))
        spl.addWidget(lbl("赞助是自愿支持，不提供会员特权。", "muted", wrap=True))
        if wallet.get("sponsor_active") and permissions.level_of(u) != 6:
            if type(wallet.get("sponsor_listed")) is bool:
                listed = QCheckBox("在星冕赞助者名单公开我的昵称和账号")
                listed.setObjectName("sponsorListed")
                listed.setChecked(wallet["sponsor_listed"])
                listed.clicked.connect(lambda on: self._set_sponsor_listing(listed, u["id"], on))
                spl.addWidget(listed)
                spl.addWidget(lbl("取消勾选后，名单和名单搜索都不再显示你。赞助权益保留，"
                                  "个人主页、蓝图和裁决庭仍显示赞助标记。", "muted", wrap=True))
            else:
                spl.addWidget(lbl("当前服务未提供名单显示设置。", "muted"))
        banner = QLabel()
        pm = QPixmap(str(asset_path("defaults/sponsor_placeholder.png")))
        if not pm.isNull():
            banner.setPixmap(pm.scaled(720, 175, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        banner.setAlignment(Qt.AlignCenter)
        spl.addWidget(banner)
        srow = QHBoxLayout()
        srow.addWidget(button("查看赞助者名单 →", "ghost", self._open_sponsors))
        srow.addWidget(button("赞助入口（筹备中）", "primary", self._open_sponsor_entry))
        srow.addStretch(1)
        spl.addLayout(srow)
        v.addWidget(sp)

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

    def _set_sponsor_listing(self, checkbox: QCheckBox, uid: int, listed: bool) -> None:
        if (self.w.user or {}).get("id") != uid:
            checkbox.setChecked(not listed)
            return
        try:
            result = self.w.api.post("/api/me/sponsor-listing", {"listed": listed, "expected_user_id": uid})
            if not isinstance(result, dict) or result.get("listed") is not listed:
                raise ApiError("服务未确认名单设置。")
        except ApiError as exc:
            checkbox.setChecked(not listed)
            QMessageBox.warning(self, "未能确认名单设置", literal_text(exc.message + "\n请重新打开积分商城核对。"))
            return
        self.w.statusBar().showMessage("已在赞助者名单公开" if listed else "已从赞助者名单隐藏", 4000)

    def _open_sponsor_entry(self) -> None:
        QMessageBox.information(self, "赞助入口筹备中", "赞助通道暂时还没开，先不收款。\n"
                                                        "开了会在这里和更新公告里说。")

    def _buy(self, item: dict) -> None:
        if QMessageBox.question(self, "购买装扮", literal_text(
                f"花费 {item['price']} 积分收藏「{item['name']}」？购买后可随时装备或卸下。"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            code = item["code"]
            r = self.w.api.post("/api/shop/buy", {"code": code})
            self.w.set_user(r["user"])
            self.refresh(selection=code)
            self.w.statusBar().showMessage(f"已收藏「{item['name']}」，现在可以装备了。", 4000)
        except ApiError as exc:
            QMessageBox.warning(self, "买不了", exc.message)

    def _equip(self, *, code=None, kind=None) -> None:
        try:
            r = self.w.api.post("/api/shop/equip", {"code": code} if code else {"kind": kind})
            self.w.set_user(r["user"])
            self.refresh()
        except ApiError as exc:
            QMessageBox.warning(self, "装扮更新失败", exc.message)


# --------------------------------------------------------------------------- #
# 裁决庭
# --------------------------------------------------------------------------- #

class ArbitrationPage(QWidget):
    """一次只展开一案。从反馈进来时直接定位到对应的裁决。"""

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self.cases = {}
        self.case_id = None
        self._drafts = {}
        self._account = None
        self._target = None
        column = QVBoxLayout(self)
        column.setContentsMargins(28, 18, 28, 14)
        column.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(lbl("裁决庭", "h1"))
        self.count = lbl("", "muted")
        head.addWidget(self.count)
        head.addStretch(1)
        head.addWidget(link_button("评审规则", self._rules))
        head.addWidget(button("刷新", "ghost", self.refresh))
        column.addLayout(head)

        controls = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.setAccessibleName("裁决状态")
        self.filter.addItems(["全部案件", "评审中", "已结案", "与我相关"])
        self.filter.currentIndexChanged.connect(self._filter)
        controls.addWidget(self.filter)
        self.selector = QComboBox()
        self.selector.setAccessibleName("选择裁决案件")
        self.selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.selector.setMinimumContentsLength(12)
        self.selector.currentIndexChanged.connect(self._select)
        controls.addWidget(self.selector, 1)
        self.prev = button("上一案", "ghost", lambda: self.selector.setCurrentIndex(self.selector.currentIndex() - 1))
        self.next = button("下一案", "ghost", lambda: self.selector.setCurrentIndex(self.selector.currentIndex() + 1))
        controls.addWidget(self.prev)
        controls.addWidget(self.next)
        column.addLayout(controls)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        column.addWidget(self.scroll, 1)

    def _rules(self) -> None:
        QMessageBox.information(
            self, "评审规则",
            "请依据被举报原版判断，新版用于对照。作者和举报人可参与讨论，不能为本案投票。\n\n"
            "评审持续 48 小时。每人一票，截止前可改。风纪委员每人计 10 票，其他评审每人计 1 票。\n\n"
            "至少 11 人投票才比较双方加权票数，人数不足或平票则流局。管理员可按已有票数提前结案。\n\n"
            "讨论和投票理由公开展示，讨论不计票。结案后仅供查阅。")

    def reset_account(self) -> None:
        self._drafts.clear()
        self._account = self._target = self.case_id = None
        self.cases.clear()
        with QSignalBlocker(self.filter):
            self.filter.setCurrentIndex(0)
        self.count.clear()
        with QSignalBlocker(self.selector):
            self.selector.clear()
        set_scroll_content(self.scroll, QWidget())

    def open_case(self, case_id: int) -> None:
        self._target = case_id
        with QSignalBlocker(self.filter):
            self.filter.setCurrentIndex(0)
        self.w.show_page("arbitration")

    def refresh(self) -> None:
        uid = (self.w.user or {}).get("id")
        if self._account != uid:
            target = self._target
            self.reset_account()
            self._account = uid
            self._target = target
        if _remote_origin(self.w) and not self.w.user:
            self.reset_account()
            for control in (self.filter, self.selector, self.prev, self.next):
                control.setEnabled(False)
            self._message("请登录远程蓝图库后再查看裁决案件。", login=True)
            return
        try:
            cases = self.w.api.get("/api/arbitration").get("cases", [])
        except ApiError as exc:
            self.cases.clear()
            self.count.clear()
            self.filter.setEnabled(False)
            with QSignalBlocker(self.selector):
                self.selector.clear()
            for control in (self.selector, self.prev, self.next):
                control.setEnabled(False)
            self._message(f"暂时无法读取裁决：{exc.message}", retry=True)
            return
        self.filter.setEnabled(True)
        self.cases = {c["id"]: c for c in cases}
        active = sum(c.get("status") == "voting" for c in cases)
        self.count.setText(f"{active} 案评审中   ·   {len(cases) - active} 案已结案")
        self._filter()

    def _filter(self) -> None:
        mode = self.filter.currentIndex()
        target, self._target = self._target, None
        uid = (self.w.user or {}).get("id")
        with QSignalBlocker(self.selector):
            self.selector.clear()
            for case in self.cases.values():
                active = case.get("status") == "voting"
                if (mode == 1 and not active) or (mode == 2 and active):
                    continue
                if mode == 3 and not (uid and (uid in (case.get("author_id"), case.get("reporter_id"))
                                              or any(v.get("user_id") == uid for v in (case.get("votes") or [])))):
                    continue
                name = case.get("blueprint_title") or case.get("title") or "未命名蓝图"
                self.selector.addItem(f"#{case['id']}   ·   {name}", case["id"])
            index = self.selector.findData(target or self.case_id or -1)
            if index < 0 and target is None and self.selector.count():
                index = 0
            self.selector.setCurrentIndex(index)
        if target is not None and index < 0:
            self.case_id = None
            self.prev.setEnabled(False)
            self.next.setEnabled(False)
            self.selector.setEnabled(bool(self.selector.count()))
            self._message(f"未找到裁决 #{target}，请核对反馈记录或选择其他案件。")
            return
        self._select()

    def _select(self) -> None:
        from .arbitration import CasePanel

        index = self.selector.currentIndex()
        self.prev.setEnabled(index > 0)
        self.next.setEnabled(0 <= index < self.selector.count() - 1)
        self.selector.setEnabled(index >= 0)
        selected = self.selector.currentData()
        if selected is None:
            self._message("当前筛选下没有案件。" if self.cases else
                          "还没有裁决。作者可从「个人主页 → 举报与反馈」对收到的举报申请裁决。")
            return
        pos = self.scroll.verticalScrollBar().value() if selected == self.case_id else 0
        self.case_id = selected
        case = self.cases[selected]
        if case.get("status") != "voting":
            self._drafts.pop(selected, None)
        draft = self._drafts.setdefault(selected, {})
        panel = CasePanel(self.w, case, draft, self._save_bp, self._changed)
        set_scroll_content(self.scroll, panel)
        self.scroll.verticalScrollBar().setValue(pos)

    def _changed(self, settled=False) -> None:
        if settled:
            with QSignalBlocker(self.filter):
                self.filter.setCurrentIndex(0)
        self.refresh()

    def _save_bp(self, bp_id: int) -> None:
        try:
            bp = self.w.api.blueprint(bp_id)
        except ApiError as exc:
            QMessageBox.warning(self, "下载失败", literal_text(exc.message))
            return
        _save_blueprint_as(self, bp_id, bp, "保存裁决蓝图")

    def _message(self, text: str, retry=False, *, login=False) -> None:
        host = QWidget()
        column = QVBoxLayout(host)
        column.addStretch()
        message = lbl(text, "muted", wrap=True)
        message.setAlignment(Qt.AlignCenter)
        column.addWidget(message)
        if login:
            column.addWidget(button(login_label(self.w), "primary", self.w.open_login), 0, Qt.AlignCenter)
        elif retry:
            column.addWidget(button("重新加载", "ghost", self.refresh), 0, Qt.AlignCenter)
        column.addStretch()
        set_scroll_content(self.scroll, host)


# --------------------------------------------------------------------------- #
# 设置
# --------------------------------------------------------------------------- #

class SettingsPage(QWidget):
    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self._local: QVBoxLayout | None = None
        self._paths_changed = False
        self.area = QVBoxLayout(self)
        self.area.setContentsMargins(28, 22, 28, 18)
        self.area.setSpacing(8)

    def clear_passwords(self):
        for field in self.findChildren(QLineEdit):
            if field.echoMode() == QLineEdit.Password:
                field.setText("")  # 同时清空撤销记录。

    def resume(self, point):
        # 从主页逐级返回时保留同一账号尚未提交的输入。账号切换会清空返回路径。
        if not self._paths_changed:
            self._refresh_local()
        restore_after_layout(self, point, self._content)

    def _set(self, widget: QWidget) -> None:
        self._local = None
        self._paths_changed = False
        if self._content is not None:
            self.area.removeWidget(self._content)
            self._content.hide()
            self._content.setParent(None)
            self._content.deleteLater()
        self._content = widget
        self.area.addWidget(widget, 1)

    @staticmethod
    def _section(column: QVBoxLayout, title: str) -> QVBoxLayout:
        card = QFrame()
        card.setProperty("card", True)
        body = QVBoxLayout(card)
        body.setContentsMargins(18, 14, 18, 14)
        body.setSpacing(8)
        body.addWidget(lbl(title, "h2"))
        column.addWidget(card)
        return body

    @staticmethod
    def _path(column: QVBoxLayout, name: str, text: str) -> None:
        # 超长的连续路径可横向选择和复制，避免撑宽整个设置页。
        row = QHBoxLayout()
        row.addWidget(lbl(name, "muted"))
        path = QLineEdit(text)
        path.setReadOnly(True)
        path.setAccessibleName(name)
        path.setToolTip(literal_text(text))
        path.setCursorPosition(0)
        row.addWidget(path, 1)
        column.addLayout(row)

    def refresh(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._set(scroll)
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 8, 8)
        v.setSpacing(10)
        v.addWidget(lbl("设置", "h1"))

        self._account_controls(v)

        if origin := _remote_origin(self.w):
            data = self._section(v, "远程蓝图库")
            self._path(data, "服务器地址", origin)
            data.addWidget(lbl("账号、订阅、收藏和已开启的浏览记录保存在服务器。投稿草稿和单位偏好保存在这台电脑。"
                               "远程模式不自动同步游戏目录，也不提供本机迁移和插件安装。", "muted", wrap=True))
        elif getattr(self.w.backend, "local_enabled", True):
            data = self._section(v, "本机数据")
            self._path(data, "蓝图库目录", str(self.w.data_dir))
            data.addWidget(lbl("当前蓝图库包含 SQLite 数据库和 uploads 原件目录。", "muted", wrap=True))
            data.addWidget(button("打开数据目录", "ghost", self._open_data_dir), 0, Qt.AlignLeft)
            v.addWidget(LibraryPanel(self.w))
            self._local = QVBoxLayout()
            v.addLayout(self._local)
            self._refresh_local()
        else:
            v.addWidget(lbl("当前服务未开启本机功能。", "muted"))

        about = self._section(v, "关于")
        about.addWidget(lbl(f"DSP 蓝图库 v{__version__} · 戴森球计划蓝图管理平台 · 桌面版", "muted"))
        about.addWidget(lbl("数据目录、迁移撤销和插件说明见项目的 docs 文件夹。", "muted"))
        v.addStretch(1)
        scroll.setWidget(host)

    @staticmethod
    def _profile_values(user: dict) -> tuple[str, str, str]:
        return (user.get("display_name") or user.get("username") or "",
                user.get("bio") or "", user.get("bilibili_uid") or "")

    def _account_controls(self, column: QVBoxLayout) -> None:
        u = self.w.user
        al = self._section(column, "账号")
        if not u:
            al.addWidget(lbl("登录后可修改个人资料和密码。", "muted"))
            al.addWidget(button(login_label(self.w), "primary", self.w.open_login), 0, Qt.AlignLeft)
            return
        user_row = QHBoxLayout()
        user_row.addWidget(lbl(f"@{u.get('username', '')} · {self.w.level_name_of(u)}", "muted"))
        user_row.addStretch(1)
        user_row.addWidget(link_button("我的个人主页 →", lambda: self.w.open_profile(int(u["id"]))))
        al.addLayout(user_row)
        if permissions.level_of(u) == 6:
            al.addWidget(lbl("游客账号仅可浏览。", "muted"))
            return

        disp, bio, buid = (QLineEdit(value) for value in self._profile_values(u))
        photo = QLabel()
        photo.setAccessibleName("当前头像")
        photo.setPixmap(make_avatar_pixmap(u, 64))
        photo.setFixedSize(64, 64)

        def save_avatar(value):
            if (self.w.user or {}).get("id") == u["id"]:
                self._save_avatar(value, photo, (disp, bio, buid))

        avatars = QHBoxLayout()
        avatars.addWidget(photo)
        avatars.addWidget(button("上传头像…", "ghost", lambda: self._pick_avatar(save_avatar)))
        for number in (1, 2, 3):
            avatars.addWidget(button(f"默认头像 {number}", "ghost", lambda n=number: save_avatar(f"default:{n}")))
        avatars.addStretch(1)
        al.addLayout(avatars)

        form = QGridLayout()
        disp.setAccessibleName("昵称")
        if len(disp.text()) > MAX_NICKNAME:
            disp.setToolTip(f"原昵称可保留，改名时请使用 1～{MAX_NICKNAME} 个字符。")
        buid.setAccessibleName("B站 UID")
        buid.setPlaceholderText("1～15 位正整数")
        bio.setAccessibleName("签名")
        bio.setPlaceholderText("签名会展示在你的个人主页")
        bio.setCursorPosition(0)
        form.addWidget(lbl(f"昵称（最多 {MAX_NICKNAME} 字）", "muted"), 0, 0)
        form.addWidget(disp, 0, 1)
        form.addWidget(lbl("B站 UID", "muted"), 0, 2)
        form.addWidget(buid, 0, 3, 1, 2)
        form.addWidget(lbl("签名", "muted"), 1, 0)
        form.addWidget(bio, 1, 1, 1, 3)
        form.addWidget(button("保存资料", "ghost", lambda: self._save_profile(disp, bio, buid)), 1, 4)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        al.addLayout(form)
        al.addWidget(lbl("填写 UID 后，个人主页会显示 B 站主页链接。留空可清除链接。", "muted", wrap=True))
        al.addWidget(hline())

        row = QHBoxLayout()
        oldp, newp, newp2 = QLineEdit(), QLineEdit(), QLineEdit()
        for field, name in ((oldp, "原密码"), (newp, "新密码"), (newp2, "确认新密码")):
            field.setEchoMode(QLineEdit.Password)
            field.setAccessibleName(name)
            field.setPlaceholderText(name)
            row.addWidget(field, 1)
        newp.setPlaceholderText("新密码（至少 6 位）")
        row.addWidget(button("修改密码", "ghost", lambda: self._change_password(oldp, newp, newp2)))
        al.addLayout(row)
        session_note = ("关闭程序后，下次连接远程库需要重新登录。" if _remote_origin(self.w)
                        else "本机勾选「记住登录状态」后最多保留 30 天，切换账号请先退出登录。")
        al.addWidget(lbl("修改密码会让其他设备退出登录。" + session_note, "muted", wrap=True))

    def _refresh_local(self) -> None:
        if self._local is None:
            return
        # 仅替换本机分区，保留账号输入和页面滚动位置。
        self._paths_changed = False
        while self._local.count():
            card = self._local.takeAt(0).widget()
            card.hide()
            card.setParent(None)
            card.deleteLater()
        info = self._section(self._local, "本机 · 蓝图目录")
        if permissions.level_of(self.w.user) == 6:
            info.addWidget(lbl("请使用非游客账号登录，再设置游戏目录、同步订阅或迁移游戏数据。", "muted", wrap=True))
            return
        try:
            local = self.w.api.get("/api/local/status")
        except ApiError as exc:
            if exc.status != 404:
                error = lbl(f"无法读取本机状态：{exc.message}", "err", wrap=True)
                error.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                error.setToolTip(literal_text(exc.message))
                info.addWidget(error)
                info.addWidget(button("重试", "ghost", self._refresh_local), 0, Qt.AlignLeft)
                return
            local = None
        if (not isinstance(local, dict) or not local.get("enabled", True)
                or not isinstance(local.get("location"), dict) or not local["location"]):
            info.addWidget(lbl("当前服务未开启本机功能。", "muted"))
            return

        loc = local["location"]
        game = loc.get("game_dir") or loc.get("game_detected") or ""
        game_setting = local.get("game_dir_setting") or ""
        manual = local.get("manual_blueprint_dir") or ""
        source = {"path.txt": r"Configs\path.txt 指定", "default": "默认文档目录",
                  "manual": "手动指定"}.get(loc.get("source"), "当前目录")
        state = "目录存在" if loc.get("exists") else "目录尚未创建"
        info.addWidget(lbl(f"{source} · {state}", "ok" if loc.get("exists") else "muted"))
        if not manual or loc.get("blueprint_dir") != manual:
            self._path(info, "当前蓝图目录", loc.get("blueprint_dir") or "—")
        if game and game_setting != game:
            self._path(info, "检测到的游戏目录", game)
        if loc.get("override_raw"):
            self._path(info, "path.txt", loc["override_raw"])
        plugin = "未检测到游戏目录，请在下方手动填写"
        if game:
            plugin = ("已装" if dysonmod.is_plugin_installed(game) else
                      "未装（可在戴森球蓝图详情页点「在游戏里应用」安装）")
        info.addWidget(lbl("戴森球一键应用插件：" + plugin, "muted", wrap=True))
        if local.get("game_running"):
            info.addWidget(lbl("游戏正在运行，请关闭游戏后再迁移或撤销。", "err"))
        sync = self._sync_controls(info, local)

        settings = self._section(self._local, "手动设置目录")
        settings.addWidget(lbl("留空时自动查找。手动指定的蓝图目录优先于游戏配置。", "muted", wrap=True))
        settings.addWidget(lbl("游戏目录", "muted"))
        game_edit = QLineEdit(game_setting)
        game_edit.setAccessibleName("游戏目录")
        game_edit.setPlaceholderText(r"例如 G:\SteamLibrary\steamapps\common\Dyson Sphere Program")
        settings.addWidget(game_edit)
        settings.addWidget(lbl("手动指定蓝图目录", "muted"))
        bp_edit = QLineEdit(manual)
        bp_edit.setAccessibleName("手动指定蓝图目录")
        bp_edit.setPlaceholderText(r"例如 H:\DSP BP\Dyson Sphere Program\Blueprint")
        settings.addWidget(bp_edit)
        row = QHBoxLayout()
        row.addWidget(button("保存设置", "ghost", lambda: self._save_local(game_edit, bp_edit)))
        def reset_paths():
            game_edit.setText(game_setting)
            bp_edit.setText(manual)

        reset = link_button("还原输入", reset_paths)
        hint = lbl("目录已修改，请先保存或还原，再同步、迁移或撤销。", "err", wrap=True)
        row.addWidget(reset)
        row.addWidget(hint)
        row.addStretch(1)
        settings.addLayout(row)
        writes = [sync, *self._migration_controls(local)]

        def check_paths():
            self._paths_changed = game_edit.text() != game_setting or bp_edit.text() != manual
            reset.setVisible(self._paths_changed)
            hint.setVisible(self._paths_changed)
            for action in writes:
                action.setEnabled(not self._paths_changed)

        game_edit.textChanged.connect(check_paths)
        bp_edit.textChanged.connect(check_paths)
        check_paths()

    def _sync_controls(self, info: QVBoxLayout, local: dict) -> QPushButton:
        report = local.get("last_sync")
        try:
            last = fmt_time(local.get("last_sync_at")) if local.get("last_sync_at") else "还没同步过"
            summary = f"上次同步  {last}"
            issues = 0
            if report:
                issues = sum(len(report.get(k) or []) for k in ("missing_source", "errors"))
                preserved = len(report.get("preserved") or [])
                summary += (f"    ·    新增 {len(report['installed'])}    已有 {report['unchanged']}"
                            f"    移除 {len(report['removed'])}    保留 {preserved}    异常 {issues}")
            info.addWidget(lbl(summary, "err" if issues else "muted", wrap=True))
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
            report = None
            info.addWidget(lbl("上次同步记录不完整，无法显示。", "err"))
        row = QHBoxLayout()
        row.setSpacing(14)
        sync = button("立即同步订阅", "primary", lambda: _sync_library(self.w, self._refresh_local))
        row.addWidget(sync)
        if report:
            row.addWidget(link_button("查看上次同步结果", lambda: self._saved_report(report)))
        row.addStretch(1)
        info.addLayout(row)
        return sync

    def _saved_report(self, report: dict) -> None:
        try:
            _show_sync_result(self.w, report)
        except (KeyError, TypeError):
            QMessageBox.warning(self, "无法查看", "上次同步记录不完整，无法显示。")

    def _migration_controls(self, local: dict) -> list[QPushButton]:
        ml = self._section(self._local, "迁移游戏数据")
        ml.addWidget(lbl("先关闭游戏，确认手动蓝图目录与游戏使用的目录一致，再选一个新建的空文件夹。\n"
                         "蓝图、存档、机甲外观等会复制到新位置，游戏将改用新位置。旧文件保留，请妥善保管配置备份。",
                         "muted", wrap=True))
        row = QHBoxLayout()
        loc = local["location"]
        migrate = button("选择空文件夹并迁移…", "gold", lambda: self._pick_migrate(loc))
        row.addWidget(migrate)
        ml.addLayout(row)
        actions = [migrate]
        undo = local.get("undo_migration")
        if not undo:
            ml.addWidget(lbl("现在没有可撤销的迁移。", "muted"))
        elif not isinstance(undo, dict) or not all(isinstance(undo.get(k), str) and undo[k]
                                                   for k in ("old_docs_root", "new_docs_root")):
            ml.addWidget(lbl("上次迁移记录不完整，无法撤销。", "err"))
        else:
            restore = button("撤销上次迁移", "ghost", lambda: self._undo_migration(undo["old_docs_root"]))
            actions.append(restore)
            row.addWidget(restore)
            self._path(ml, "原数据目录", undo["old_docs_root"])
            if undo["new_docs_root"] != loc.get("override_raw"):
                self._path(ml, "迁移后目录", undo["new_docs_root"])
            ml.addWidget(lbl("撤销会恢复旧配置，新目录里的存档不会自动搬回。", "muted", wrap=True))
        row.addStretch(1)
        return actions

    def _save_local(self, game_edit: QLineEdit, bp_edit: QLineEdit) -> None:
        try:
            self.w.api.post("/api/local/settings", {
                "game_dir": game_edit.text().strip(),
                "manual_blueprint_dir": bp_edit.text().strip(),
            })
            self.w.statusBar().showMessage("本机设置已保存", 4000)
            self._refresh_local()
        except ApiError as exc:
            QMessageBox.warning(self, "保存失败", literal_text(exc.message))

    def _pick_migrate(self, loc: dict) -> None:
        docs = loc.get("docs_root")
        start = str(Path(docs).parent) if docs else ""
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
            QMessageBox.warning(self, "读不了这个文件夹", literal_text(str(exc)))
            return
        self._migrate(new_root)

    def _undo_migration(self, old: str) -> None:
        ok = QMessageBox.question(
            self, "撤销上次迁移",
            literal_text(f"会让游戏回到原来的数据位置：\n{old}\n\n"
                         "请先关闭游戏。新位置的文件会保留，迁移后新增的存档不会自动搬回。确认撤销？"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        api = self.w.api

        def done(rep):
            QMessageBox.information(
                self.w, "已撤销迁移",
                literal_text(f"已恢复原数据目录\n{rep.get('restored_docs_root', '')}\n\n"
                             f"蓝图目录\n{rep.get('restored_blueprint_dir', '')}"))
            _sync_warnings(self.w, rep, "已撤销迁移")
            self._refresh_local()

        run_operation(self.w, "撤销迁移", "正在恢复原目录和订阅记录。",
                      lambda _: api.post("/api/local/migrate/undo", {}, timeout=3600), done)

    def _migrate(self, new_root: str) -> None:
        ok = QMessageBox.question(
            self, "确认迁移",
            literal_text(f"程序会把你的蓝图、存档、机甲外观等数据复制到：\n{new_root}\n\n"
                         "然后把游戏指向新位置。旧位置的文件不删。游戏要先关掉。继续？"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ok != QMessageBox.Yes:
            return
        api = self.w.api

        def done(rep):
            QMessageBox.information(
                self.w, "迁移完成",
                literal_text(f"复制了 {rep.get('files', 0)} 个文件（{fmt_bytes(rep.get('bytes'))}）。\n"
                             f"新蓝图目录\n{rep.get('new_blueprint_dir', '')}\n\n"
                             f"旧目录已保留\n{rep.get('old_blueprint_dir', '')}\n\n"
                             f"path.txt 备份  {rep.get('path_backup') or '原先未设置'}"))
            _sync_warnings(self.w, rep, "迁移完成")
            self._refresh_local()

        run_operation(self.w, "迁移游戏数据", "正在复制并核对游戏数据，请保持游戏关闭。",
                      lambda _: api.post("/api/local/migrate", {"new_docs_root": new_root}, timeout=3600), done)

    def _open_data_dir(self) -> None:
        path = str(self.w.data_dir)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.information(self, "无法打开数据目录", literal_text(f"可在文件管理器中打开以下路径：\n{path}"))

    def _save_profile(self, edit: QLineEdit, bio: QLineEdit | None = None,
                      buid: QLineEdit | None = None) -> None:
        current, old_bio, old_uid = self._profile_values(self.w.user or {})
        try:
            name = nickname(edit.text(), current=current)
            body = {"display_name": name} if name != current else {}
            for key, field, old in (("bio", bio, old_bio), ("bilibili_uid", buid, old_uid)):
                if field is not None and field.text() != old and field.text().strip() != old:
                    body[key] = field.text().strip()
            if not body:
                self.w.statusBar().showMessage("个人资料没有变化", 3000)
                return
            r = self.w.api.post("/api/account/profile", body)
        except NicknameError as exc:
            QMessageBox.warning(self, "昵称不符合要求", str(exc))
            edit.setFocus()
            return
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)
            return
        saved = r["user"]
        self.w.set_user(saved)
        for field, value in zip((edit, bio, buid), self._profile_values(saved)):
            if field is not None:
                field.setText(value)
                field.setCursorPosition(0)
        self.w.statusBar().showMessage("个人资料已保存", 3000)

    def _save_avatar(self, avatar: str, photo: QLabel, fields: tuple[QLineEdit, ...]) -> None:
        before = self._profile_values(self.w.user)
        try:
            saved = self.w.api.post("/api/account/avatar", {"avatar": avatar})["user"]
        except ApiError as exc:
            QMessageBox.warning(self, "换不了头像", exc.message)
            return
        self.w.set_user(saved)
        photo.setPixmap(make_avatar_pixmap(saved, 64))
        # 其他客户端可能已经修改了资料。只更新仍与原值相同的输入。
        for field, old, new in zip(fields, before, self._profile_values(saved)):
            if field.text() == old and old != new:
                field.setText(new)
                field.setCursorPosition(0)

    def _pick_avatar(self, save_avatar) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择头像", "", "图片 (*.png *.jpg *.jpeg *.gif *.webp);;所有文件 (*)")
        if not path:
            return
        p = Path(path)
        try:
            with p.open("rb") as source:
                data = source.read(700_001)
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
        save_avatar(avatar)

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
        for text, k in KIND_OPTIONS:
            self.kind.addItem(text.replace("蓝图", ""), k)
        self.kind.setCurrentIndex(max(0, self.kind.findData(bp.get("kind") or "factory")))
        self.kind.setEnabled(False)
        self.kind.setToolTip("类型由蓝图文件决定，更换类型需要重新上传。")
        self.status = QComboBox()
        self.status.addItem("已发布", "published")
        self.status.addItem("已下架", "hidden")
        self.status.setCurrentIndex(max(0, self.status.findData(bp.get("status") or "published")))
        self.desc = QPlainTextEdit(bp.get("description") or "")
        self.desc.setMinimumHeight(120)
        form.addRow("标题", self.title)
        self.equivalent = EquivalentEdit(self.title, bp) if bp.get("kind") == "dyson_sphere" else None
        if self.equivalent is not None:
            form.addRow("戴森球当量（可选）", self.equivalent)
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

    def accept(self) -> None:
        if self.equivalent is None or self.equivalent.valid():
            super().accept()

    def values(self) -> dict:
        return {
            **(self.equivalent.changes() if self.equivalent is not None else {}),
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
    status_changed = Signal(dict)

    def __init__(self, window: MainWindow):
        super().__init__()
        self.w = window
        self._content: QWidget | None = None
        self.new_code: str | None = None
        self.admin_q = ""
        self.bp_page = 1
        self.bp_tab_index = -1
        self.bp_request = LatestRequest(self)
        self.bp_request.loaded.connect(self._render_blueprints)
        self.bp_request.failed.connect(self._bp_load_failed)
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
            self.bp_request.invalidate()
            self.bp_tab_index = -1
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
        except ApiError as exc:
            QMessageBox.warning(self, "管理数据加载失败", exc.message)
            return

        self.bp_request.invalidate()
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        v.addWidget(lbl("管理端", "h1"))
        v.addWidget(lbl("仅管理员。这里管全站的蓝图库（改标题 / 分类 / 作者 / 上下架）和作者账号。", "muted"))
        self.tabs = tabs = QTabWidget()
        tabs.addTab(self._users_tab(users), f"用户 ({len(users)})")
        self.bp_tab_index = tabs.addTab(self._blueprints_tab(), "蓝图")
        tabs.addTab(self._reports_tab(reports), f"举报与反馈 ({len(reports)})")
        tabs.addTab(self._invites_tab(invites), f"上传邀请码 ({len(invites)})")
        tabs.currentChanged.connect(self._remember_tab)
        tabs.setCurrentIndex(max(0, min(self.tab_index, tabs.count() - 1)))
        v.addWidget(tabs, 1)
        self._set(w)

    def _remember_tab(self, index: int) -> None:
        self.tab_index = int(index)
        if index != self.bp_tab_index:
            self.bp_request.invalidate()
        elif not self.bp_loaded and not self.bp_request.loading:
            self._load_blueprints()

    def hideEvent(self, event):  # noqa: N802
        self.bp_request.invalidate()
        super().hideEvent(event)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self.bp_tab_index >= 0:
            self._remember_tab(self.tabs.currentIndex())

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
            elif inv["expires_at"] < time.time():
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
        table.setHorizontalHeaderLabels(["ID", "登录账号", "昵称", "权限等级", "上传资格", "首次登录", "认领"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        for i, u in enumerate(users):
            idit = _NumItem(str(u["id"]))
            idit.setData(Qt.UserRole, int(u["id"]))
            table.setItem(i, 0, idit)
            table.setItem(i, 1, QTableWidgetItem(u["username"]))
            user_display = u.get("display_name") or u["username"]
            name_item = QTableWidgetItem(user_display)
            name_item.setData(Qt.UserRole, user_display)
            if int(u.get("sponsor_since") or 0) > 0:
                name_item.setText(user_display + "  ✦ 星冕赞助者")
            table.setItem(i, 2, name_item)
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
        row.addWidget(button("开通上传资格", "ghost", lambda: self._set_upload(table, True),
                             "给选中用户开通上传资格"))
        row.addWidget(button("收回上传资格", "danger", lambda: self._set_upload(table, False),
                             "收回选中用户的上传资格"))
        row.addWidget(button("新建作者账号…", "primary", self._new_user))
        row.addWidget(button("改昵称…", "ghost", lambda: self._rename_user(table)))
        row.addWidget(button("重置密码…", "ghost", lambda: self._reset_user_password(table)))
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
        username, ok = QInputDialog.getText(self, "新建作者账号", "登录账号（2~24 个字，中文/字母/数字/_/-）：")
        if not ok or not username.strip():
            return
        display, ok = QInputDialog.getText(
            self, "新建作者账号", f"昵称（最多 {MAX_NICKNAME} 个字符，{DEFAULT_HINT}）",
            text=nickname("", username=username.strip()))
        if not ok:
            return
        try:
            display = nickname(display, username=username.strip())
        except NicknameError as exc:
            QMessageBox.warning(self, "昵称不符合要求", str(exc))
            return
        pwd, ok = QInputDialog.getText(self, "新建作者账号", "初始密码（至少 6 位，请自行交给用户）：",
                                       QLineEdit.Password)
        if not ok or not pwd:
            return
        try:
            self.w.api.post("/api/admin/users", {"username": username.strip(),
                                                  "display_name": display,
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
        current = table.item(row, 2).data(Qt.UserRole)
        name, ok = QInputDialog.getText(self, "改昵称", f"新昵称（1～{MAX_NICKNAME} 个字符）", text=current)
        if not ok:
            return
        try:
            name = nickname(name, current=current)
            if name == current:
                return
            self.w.api.post(f"/api/admin/users/{uid}/edit", {"display_name": name})
            self.refresh()
        except NicknameError as exc:
            QMessageBox.warning(self, "昵称不符合要求", str(exc))
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    def _reset_user_password(self, table: QTableWidget) -> None:
        row = table.currentRow()
        if row < 0:
            QMessageBox.information(self, "先选一行", "先在表里选中一个用户。")
            return
        uid = int(table.item(row, 0).text())
        pwd, ok = QInputDialog.getText(self, "重置密码", f"给 @{table.item(row, 1).text()} 设置新密码：",
                                       QLineEdit.Password)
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
        name = table.item(row, 2).data(Qt.UserRole)
        verb = "设为星冕赞助者" if on else "取消赞助者"
        prompt = f"{verb}：{name}？\n这只是一个荣誉称号，没有会员/付费特权。"
        if QMessageBox.question(self, verb, literal_text(prompt)) != QMessageBox.Yes:
            return
        try:
            self.w.api.post(f"/api/admin/users/{uid}/sponsor", {"on": on})
            self.refresh()
            self.w.statusBar().showMessage("赞助者名单已更新", 3000)
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)

    # ----- blueprints

    def _blueprints_tab(self) -> QWidget:
        self.bp_loaded = False
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 10, 4, 4)
        v.setSpacing(10)
        sr = QHBoxLayout()
        self.bp_search = QLineEdit(self.admin_q)
        self.bp_search.setPlaceholderText("搜索蓝图标题、作者、标签或产物")
        self.bp_search.setClearButtonEnabled(True)
        self.bp_search.returnPressed.connect(self._search_blueprints)
        self.bp_search.textChanged.connect(self._bp_search_changed)
        sr.addWidget(self.bp_search, 1)
        sr.addWidget(button("搜索", "primary", self._search_blueprints))
        sr.addWidget(button("重置", "ghost", self._reset_bp_search))
        sr.addWidget(button("刷新", "ghost", self._load_blueprints))
        v.addLayout(sr)
        self.bp_table = table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(["ID", "标题", "类型", "作者", "状态", "评分", "使用"])
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for c in (0, 2, 3, 4, 5, 6):
            table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)
        v.addWidget(table, 1)
        self.bp_empty = lbl("", "muted", wrap=True)
        self.bp_empty.setTextFormat(Qt.PlainText)
        self.bp_empty.setAlignment(Qt.AlignCenter)
        v.addWidget(self.bp_empty, 1)
        row = QHBoxLayout()
        self.bp_edit = button("编辑蓝图…", "ghost", self._edit_blueprint)
        self.bp_author = button("修改署名…", "ghost", self._edit_author)
        self.bp_toggle = button("上架 / 下架", "ghost", self._toggle_status)
        for action in (self.bp_edit, self.bp_author, self.bp_toggle):
            row.addWidget(action)
        table.itemSelectionChanged.connect(self._update_bp_actions)
        row.addStretch(1)
        self.bp_page_lbl = lbl("", "muted")
        self.bp_prev = button("←  上一页", "ghost", lambda: self._load_blueprints(self.bp_page - 1))
        self.bp_next = button("下一页  →", "ghost", lambda: self._load_blueprints(self.bp_page + 1))
        row.addWidget(self.bp_page_lbl)
        row.addWidget(self.bp_prev)
        row.addWidget(self.bp_next)
        v.addLayout(row)
        return w

    def _bp_search_changed(self, text: str) -> None:
        if not text.strip() and self.admin_q:
            self._search_blueprints()

    def _reset_bp_search(self) -> None:
        with QSignalBlocker(self.bp_search):
            self.bp_search.clear()
        self._search_blueprints()

    def _search_blueprints(self) -> None:
        if self.bp_loaded and self.bp_page == 1 and self.admin_q == self.bp_search.text().strip():
            return
        self._load_blueprints(1)

    def _load_blueprints(self, page: int | None = None) -> None:
        """只刷新蓝图表格，保留搜索框、其他标签页及其编辑状态。"""
        query = self.bp_search.text().strip()
        target = 1 if query != self.admin_q else max(1, page or self.bp_page)
        if self.bp_request.loading and (query, target) == (self.admin_q, self.bp_page):
            return
        self.admin_q, self.bp_page = query, target
        self.bp_loaded = False
        self.bp_table.setRowCount(0)
        self.bp_table.hide()
        self.bp_empty.setText("正在加载蓝图…")
        self.bp_empty.show()
        self.bp_page_lbl.clear()
        self.bp_prev.setEnabled(False)
        self.bp_next.setEnabled(False)
        self._update_bp_actions()
        api = self.w.api
        path = "/api/blueprints?" + urllib.parse.urlencode({
            "all": 1, "previews": 0, "page": target, "page_size": 50, "sort": "new", "q": query})
        self.bp_request.start(lambda: api.get(path))

    def _bp_load_failed(self, message: str) -> None:
        self.tabs.setTabText(self.bp_tab_index, "蓝图")
        self.bp_empty.setText(f"蓝图加载失败，点击“刷新”重试。\n{message}")

    def _render_blueprints(self, data: dict) -> None:
        total, size = data["total"], data["page_size"]
        pages = max(1, (total + size - 1) // size)
        if self.bp_page > pages:
            # 编辑后末页可能不再匹配。结果为空时无需再次请求第一页。
            self.bp_page = pages
            if total:
                self._load_blueprints()
                return
        self.bp_loaded = True
        self.tabs.setTabText(self.bp_tab_index, f"蓝图 ({total})")
        summary = f"共 {total} 张    ·    第 {self.bp_page} / {pages} 页" if total else "共 0 张"
        self.bp_page_lbl.setText(summary)
        self.bp_empty.setText("没有匹配的蓝图，试试其他关键词或重置搜索。"
                              if self.admin_q else "蓝图库里还没有蓝图。")
        items = data["items"]
        table = self.bp_table
        with QSignalBlocker(table):
            table.setRowCount(len(items))
            for row, bp in enumerate(items):
                self._set_bp_row(row, bp)
        table.scrollToTop()
        table.setVisible(bool(items))
        self.bp_empty.setVisible(not items)
        self.bp_prev.setEnabled(self.bp_page > 1)
        self.bp_next.setEnabled(self.bp_page < pages)
        self._update_bp_actions()

    def _set_bp_row(self, row: int, bp: dict) -> None:
        rating = f"{float(bp['avg_rating']):.2f}" if bp.get("rating_count") else "—"
        status = "已发布" if bp.get("status") == "published" else "已下架"
        values = (bp["id"], bp["title"], kind_label(bp.get("kind")), bp["author_name"],
                  status, rating, bp.get("use_count", 0))
        for col, text in enumerate(values):
            item = QTableWidgetItem(str(text))
            if col == 1:
                item.setData(Qt.UserRole, bp)
            self.bp_table.setItem(row, col, item)

    def _selected_bp(self) -> dict | None:
        rows = self.bp_table.selectionModel().selectedRows(1)
        return rows[0].data(Qt.UserRole) if rows else None

    def _update_bp_actions(self) -> None:
        bp = self._selected_bp()
        for action in (self.bp_edit, self.bp_author, self.bp_toggle):
            action.setEnabled(bool(bp))
        self.bp_toggle.setText(("下架" if bp["status"] == "published" else "上架") if bp else "上架 / 下架")

    def _save_bp(self, bp: dict, action: str, fields: dict, message: str) -> None:
        try:
            result = self.w.api.post(f"/api/admin/blueprints/{bp['id']}/{action}", fields)
        except ApiError as exc:
            QMessageBox.warning(self, "改不了", exc.message)
            return
        self.w.statusBar().showMessage(message, 3000)
        if result["blueprint"]["status"] != bp["status"]:
            self.status_changed.emit(result["blueprint"])
        # 管理表按创建时间排序，包含已下架项。仅搜索字段变化才可能改变结果集。
        if self.admin_q and action != "status":
            self._load_blueprints()
        else:
            row = self.bp_table.selectionModel().selectedRows()[0].row()
            self._set_bp_row(row, result["blueprint"])
            self._update_bp_actions()

    def _edit_author(self) -> None:
        bp = self._selected_bp()
        if not bp:
            return
        name, ok = QInputDialog.getText(self, "改作者", "展示署名（不会转移投稿归属和积分）：", text=bp.get("author_name") or "")
        if not ok or not name.strip():
            return
        self._save_bp(bp, "author", {"author_name": name.strip()}, "署名已更新")

    def _edit_blueprint(self) -> None:
        bp = self._selected_bp()
        if not bp:
            return
        dlg = BlueprintEditDialog(self, bp)
        if dlg.exec() != QDialog.Accepted:
            return
        self._save_bp(bp, "edit", dlg.values(), "蓝图已更新")

    def _toggle_status(self) -> None:
        bp = self._selected_bp()
        if not bp:
            return
        new = "hidden" if bp.get("status") == "published" else "published"
        self._save_bp(bp, "status", {"status": new}, "已下架" if new == "hidden" else "已上架")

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
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.page = AdminPage(self)
        self.page.status_changed.connect(main_window._blueprint_status_changed)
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
        self.setWindowTitle(login_label(window))
        self.setModal(True)
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)

        self.err = lbl("", "err", wrap=True)
        self.err.setVisible(False)

        origin = _remote_origin(window)
        if origin:
            root.addWidget(lbl("远程蓝图库", "h2"))
            address = lbl(origin, "path", wrap=True)
            address.setTextInteractionFlags(Qt.TextSelectableByMouse)
            root.addWidget(address)
            root.addWidget(lbl("请核对地址后再输入账号密码。关闭程序后需重新登录，会话失效时请退出账号后再登录。", "muted", wrap=True))

        if window.needs_setup and not origin:
            self._build_setup(root)
        else:
            tabs = QTabWidget()
            tabs.addTab(self._build_login(), "登录")
            if not origin or getattr(window.api, "allow_registration", False):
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
        self.setup_display.setPlaceholderText(DEFAULT_HINT)
        self.setup_password = QLineEdit()
        self.setup_password.setEchoMode(QLineEdit.Password)
        form.addRow("管理员登录账号", self.setup_username)
        form.addRow(f"昵称（最多 {MAX_NICKNAME} 个字符）", self.setup_display)
        form.addRow("密码（至少 6 位）", self.setup_password)
        root.addLayout(form)

        btn = button("建好并进去", "primary", self._do_setup)
        self.setup_password.returnPressed.connect(self._do_setup)
        root.addWidget(btn)

    def _do_setup(self) -> None:
        try:
            username = self.setup_username.text().strip()
            raw = self.setup_display.text().strip()
            display = nickname(raw) if raw else ""
            r = self.w.api.setup_admin(username, display, self.setup_password.text())
            self.user = r["user"]
            self.accept()
        except NicknameError as exc:
            self._show_err(str(exc))
            self.setup_display.setFocus()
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
        self.remember.setChecked(not _remote_origin(self.w))
        v.addWidget(self.remember)
        self.remember.setVisible(not _remote_origin(self.w))
        v.addWidget(button("登录", "primary", self._do_login))
        self.login_password.returnPressed.connect(self._do_login)
        return w

    def _do_login(self) -> None:
        try:
            r = self.w.api.login(self.login_username.text().strip(), self.login_password.text(),
                                 remember=not _remote_origin(self.w) and self.remember.isChecked())
            self.user = r["user"]
            self.accept()
        except ApiError as exc:
            self._show_err(exc.message)

    def _build_register(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(14, 16, 14, 14)
        v.setSpacing(8)
        v.addWidget(lbl("注册只要登录账号和密码，不要邀请码。上传资格要另外在「投稿」页填上传邀请码。",
                        "muted", wrap=True))
        form = QFormLayout()
        form.setSpacing(8)
        self.reg_username = QLineEdit()
        self.reg_display = QLineEdit()
        self.reg_display.setPlaceholderText(DEFAULT_HINT)
        self.reg_password = QLineEdit()
        self.reg_password.setEchoMode(QLineEdit.Password)
        form.addRow("登录账号", self.reg_username)
        form.addRow(f"昵称（最多 {MAX_NICKNAME} 个字符）", self.reg_display)
        form.addRow("密码（至少 6 位）", self.reg_password)
        v.addLayout(form)
        v.addWidget(button("注册", "gold", self._do_register))
        self.reg_password.returnPressed.connect(self._do_register)
        return w

    def _do_register(self) -> None:
        try:
            username = self.reg_username.text().strip()
            raw = self.reg_display.text().strip()
            display = nickname(raw) if raw else ""
            r = self.w.api.register(username, display, self.reg_password.text())
            self.user = r["user"]
            self.accept()
        except NicknameError as exc:
            self._show_err(str(exc))
            self.reg_display.setFocus()
        except ApiError as exc:
            self._show_err(exc.message)
