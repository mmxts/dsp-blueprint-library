"""桌面程序的小部件：标签 / 按钮 / 类型徽章 / 蓝图卡片 / 排版工具。"""

from __future__ import annotations

import base64
import time
from datetime import datetime
from html import escape as _html_escape

from PySide6.QtCore import QByteArray, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..kinds import kind_label
from .theme import asset_path


def polish(w):
    w.style().unpolish(w)
    w.style().polish(w)
    return w


def lbl(text: str = "", role: str | None = None, *, wrap: bool = False) -> QLabel:
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(wrap)
    return w


def sponsor_name_html(name: str, active: bool) -> str:
    """名字后面带「✦ 星冕赞助者」深金标；只给赞助者加。QLabel 用 RichText 显示。"""
    text = _html_escape(str(name or ""))
    if active:
        text += (" <span style='font-size:11px;font-weight:700;color:#f4dfa5;"
                 "background-color:#2f2817;'> &nbsp;✦ 星冕赞助者&nbsp; </span>")
    return text


def chip(kind: str) -> QLabel:
    w = QLabel(kind_label(kind))
    w.setProperty("kindchip", True)
    w.setProperty("kind", kind or "factory")
    w.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
    return w


def button(text: str, variant: str | None = None, on_click=None, tip: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if on_click is not None:
        b.clicked.connect(lambda *_: on_click())
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def link_button(text: str, on_click=None) -> QPushButton:
    b = button(text, "link", on_click)
    b.setCursor(Qt.PointingHandCursor)
    return b


def hline() -> QFrame:
    f = QFrame()
    f.setProperty("line", True)
    f.setFixedHeight(1)
    return f


def fmt_date(ts) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")


def fmt_time(ts) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")


def fmt_bytes(n) -> str:
    n = float(n or 0)
    if n < 1024:
        return f"{int(n)} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"


def _truncate(s: str, n: int = 30) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                clear_layout(sub)


def make_sweat_bean_pixmap(size: int = 30, filled: bool = False) -> QPixmap:
    """0 星的“流汗黄豆”：未点 = 空心；点了 = 黄色填满 + 蓝汗滴。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = float(size)
    edge = QColor("#E5B52F") if filled else QColor("#61738c")
    p.setPen(QPen(edge, max(1.4, s * 0.05)))
    p.setBrush(QBrush(QColor("#ffd84d")) if filled else QBrush(Qt.NoBrush))
    p.drawEllipse(QRectF(s * 0.08, s * 0.13, s * 0.68, s * 0.72))
    # 眼睛（两个小黑点）
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor("#4a3310") if filled else QColor("#61738c")))
    p.drawEllipse(QRectF(s * 0.27, s * 0.36, s * 0.07, s * 0.10))
    p.drawEllipse(QRectF(s * 0.50, s * 0.36, s * 0.07, s * 0.10))
    # 微笑
    p.setPen(QPen(QColor("#4a3310") if filled else QColor("#61738c"), max(1.2, s * 0.04)))
    p.setBrush(Qt.NoBrush)
    p.drawArc(QRectF(s * 0.25, s * 0.42, s * 0.34, s * 0.30), 200 * 16, 140 * 16)
    # 汗滴（右上角）
    drop = QPainterPath()
    drop.moveTo(s * 0.83, s * 0.05)
    drop.quadTo(s * 0.99, s * 0.29, s * 0.83, s * 0.40)
    drop.quadTo(s * 0.67, s * 0.29, s * 0.83, s * 0.05)
    p.setPen(QPen(QColor("#3fa6d9") if filled else QColor("#61738c"), max(1.2, s * 0.04)))
    p.setBrush(QBrush(QColor("#4fc3f7")) if filled else QBrush(Qt.NoBrush))
    p.drawPath(drop)
    p.end()
    return pm


def make_emoji_pixmap(text: str, size: int = 18) -> QPixmap:
    """给标签页 / 商城用的 小图标（用系统 emoji 字体画）。"""
    from PySide6.QtGui import QFont
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    f = QFont("Segoe UI Emoji")
    f.setPixelSize(max(10, int(size * 0.82)))
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, text)
    p.end()
    return pm


def make_avatar_pixmap(user: dict | None, size: int = 40) -> QPixmap:
    """用户头像：上传的 data URL / 3 个默认头像 / 没头像用名字首字。"""
    from PySide6.QtGui import QFont

    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    av = str((user or {}).get("avatar") or "")
    if av.startswith("data:image/") and ";base64," in av:
        try:
            raw = base64.b64decode(av.split(",", 1)[1])
            src = QPixmap()
            if src.loadFromData(QByteArray(raw)):
                src = src.scaled(size, size, Qt.KeepAspectRatioByExpanding,
                                 Qt.SmoothTransformation)
                out = QPixmap(size, size)
                out.fill(Qt.transparent)
                p = QPainter(out)
                p.setRenderHint(QPainter.Antialiasing)
                path = QPainterPath()
                path.addEllipse(QRectF(0, 0, size, size))
                p.setClipPath(path)
                p.drawPixmap(int((size - src.width()) / 2),
                             int((size - src.height()) / 2), src)
                p.end()
                return out
        except Exception:
            pass
    # 默认头像：伊卡洛斯（从游戏 mecha-front Sprite 来的）——不再写「星/阳/芽」
    bg = {"default:1": "#153746", "default:2": "#3e3320", "default:3": "#203b36"}.get(av, "#153746")
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(bg))
    p.drawEllipse(QRectF(0, 0, size, size))
    src = QPixmap(str(asset_path("icons/mecha-front.png")))
    if not src.isNull():
        src = src.scaled(int(size * 0.78), int(size * 1.02), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, size, size))
        p.setClipPath(clip)
        p.drawPixmap(int((size - src.width()) / 2), int(size * 0.01), src)
    p.end()
    return pm


class BlueprintCard(QFrame):
    """广场里的卡片。点一下进详情。"""

    clicked = Signal(int)

    def __init__(self, bp: dict, parent=None):
        super().__init__(parent)
        self.bp = bp
        self.setObjectName("bpcard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(182)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

        kind = bp.get("kind") or "factory"
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        pv = str(bp.get("preview") or "")
        pm = QPixmap()
        loaded = False
        if pv.startswith("data:image/") and ";base64," in pv:
            try:
                raw = base64.b64decode(pv.split(",", 1)[1])
                loaded = pm.loadFromData(QByteArray(raw)) and not pm.isNull()
            except Exception:
                loaded = False
        if not loaded:
            # 没有作者预览图时，用按三大分类做的游戏默认示意图
            fallback = {"factory": "factory.png", "dyson_sphere": "dyson_sphere.png",
                        "mecha": "mecha.png"}.get(kind, "factory.png")
            loaded = pm.load(str(asset_path("defaults/" + fallback))) and not pm.isNull()
        if loaded:
            pic = QLabel()
            pic.setFixedHeight(120)
            pic.setScaledContents(True)
            pic.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            pic.setMinimumWidth(0)
            pic.setPixmap(pm)
            pic.setStyleSheet("border-top-left-radius: 14px; border-top-right-radius: 14px;")
            root.addWidget(pic)
            self.setFixedHeight(302)

        cover = QFrame()
        cover.setObjectName("cover")
        cover.setProperty("kind", kind)
        cover.setFixedHeight(68)
        cv = QVBoxLayout(cover)
        cv.setContentsMargins(14, 8, 14, 4)
        cv.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(chip(kind))
        top.addStretch(1)
        ver = QLabel(str(bp.get("game_version") or "")[:18])
        ver.setProperty("role", "muted")
        ver.setStyleSheet("font-size: 11px;")
        top.addWidget(ver)
        cv.addLayout(top)
        mono = QLabel(_truncate(bp.get("title") or "?", 2))
        mono.setStyleSheet(
            "font-size: 30px; font-weight: 800; color: rgba(255,255,255,0.10);")
        cv.addWidget(mono)
        mono.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        root.addWidget(cover)

        body = QVBoxLayout()
        body.setContentsMargins(14, 8, 14, 10)
        body.setSpacing(2)
        t = QLabel(_truncate(bp.get("title") or "未命名蓝图", 30))
        t.setStyleSheet("font-size: 15px; font-weight: 600;")
        t.setToolTip(bp.get("title") or "")
        t.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(t)
        cat = (bp.get("category_path") or bp.get("category") or "").replace("/", " › ")
        author_name = bp.get("author_name") or "佚名"
        author_txt = sponsor_name_html(_truncate(author_name, 24),
                                    bool(bp.get("author_sponsor_active")))
        if cat:
            author_txt += "  ·  " + _html_escape(cat)
        author = QLabel(author_txt)
        author.setTextFormat(Qt.RichText)
        author.setProperty("role", "muted")
        author.setStyleSheet("font-size: 12px;")
        author.setToolTip(author_name + ("  ·  " + cat if cat else ""))
        author.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(author)
        body.addStretch(1)

        rc = bp.get("rating_count") or 0
        rt = f"{float(bp.get('avg_rating')):.1f}" if rc else "—"
        stars = "★" if rc else "☆"
        stats = (f"<span style='color:#ffc857'>{stars}</span> {rt}"
                 f" <span style='color:#7084a4'>· {rc} 人评</span>"
                 f" &nbsp;&nbsp; 使用 {bp.get('use_count', 0)}")
        if (bp.get("kind") or "factory") == "factory":
            stats += f" &nbsp;&nbsp; 建筑 {bp.get('buildings', 0)}"
        st = QLabel(stats)
        st.setTextFormat(Qt.RichText)
        st.setStyleSheet("font-size: 12px;")
        st.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(st)
        root.addLayout(body)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(int(self.bp["id"]))
        super().mouseReleaseEvent(event)


def make_white_icon(rel: str, size: int = 20) -> QIcon:
    """把游戏图标刷成统一的奶白色（侧栏导航用）。"""
    pm = QPixmap(str(asset_path(rel)))
    if pm.isNull():
        return QIcon()
    pm = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    im = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    for y in range(im.height()):
        for x in range(im.width()):
            c = im.pixelColor(x, y)
            if c.alpha() > 0:
                c.setRed(236)
                c.setGreen(244)
                c.setBlue(240)
                im.setPixelColor(x, y, c)
    return QIcon(QPixmap.fromImage(im))


def make_gear_pixmap(size: int = 22) -> QPixmap:
    """经典的齿轮设置图标（白色齿，中间镂空）。"""
    import math
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ecf4f0"))
    cx = cy = size / 2.0
    path = QPainterPath()
    n = 8
    for i in range(n * 2):
        ang = i * math.pi / n - math.pi / 2
        r = size * (0.47 if i % 2 == 0 else 0.34)
        x = cx + math.cos(ang) * r
        y = cy + math.sin(ang) * r
        (path.moveTo if i == 0 else path.lineTo)(x, y)
    path.closeSubpath()
    p.drawPath(path)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    p.drawEllipse(QRectF(cx - size * 0.14, cy - size * 0.14, size * 0.28, size * 0.28))
    p.end()
    return pm


def make_alien_pixmap(size: int = 22) -> QPixmap:
    """裁决庭用得上的白色外星人头像：小天线 + 尖下巴 + 斜大眼。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    w = QColor("#ecf4f0")
    p.setPen(QPen(w, max(1.3, size * 0.065)))
    p.drawLine(int(size * 0.37), int(size * 0.22), int(size * 0.30), int(size * 0.04))
    p.drawLine(int(size * 0.63), int(size * 0.22), int(size * 0.70), int(size * 0.04))
    p.setBrush(w)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(size * 0.25, -size * 0.01, size * 0.11, size * 0.11))
    p.drawEllipse(QRectF(size * 0.64, -size * 0.01, size * 0.11, size * 0.11))
    path = QPainterPath()
    path.moveTo(size * 0.50, size * 0.14)
    path.cubicTo(size * 0.70, size * 0.13, size * 0.86, size * 0.28, size * 0.82, size * 0.49)
    path.cubicTo(size * 0.76, size * 0.72, size * 0.58, size * 0.87, size * 0.50, size * 0.92)
    path.cubicTo(size * 0.42, size * 0.87, size * 0.24, size * 0.72, size * 0.18, size * 0.49)
    path.cubicTo(size * 0.14, size * 0.28, size * 0.30, size * 0.13, size * 0.50, size * 0.14)
    p.drawPath(path)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    for sign in (-1, 1):
        p.save()
        p.translate(size * (0.5 + sign * 0.17), size * 0.46)
        p.rotate(sign * 25)
        p.drawEllipse(QRectF(-size * 0.15, -size * 0.075, size * 0.30, size * 0.14))
        p.restore()
    p.end()
    return pm
