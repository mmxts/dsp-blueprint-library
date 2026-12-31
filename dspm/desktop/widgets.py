"""桌面程序的小部件：标签 / 按钮 / 类型徽章 / 蓝图卡片 / 排版工具。"""

from __future__ import annotations

import base64
from datetime import datetime
from functools import lru_cache
from html import escape as _html_escape

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QIcon, QImage, QImageReader, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QWidget,
    QSizePolicy,
    QVBoxLayout,
)

from ..avatars import PRESETS
from ..kinds import kind_label, valid_kind
from .theme import asset_path


def login_label(window) -> str:
    api = getattr(window, "api", None)
    if getattr(api, "remote", False) is True and not getattr(api, "allow_registration", False):
        return "登录"
    return "登录 / 注册"


def polish(w):
    w.style().unpolish(w)
    w.style().polish(w)
    return w


def lbl(text: str = "", role: str | None = None, *, wrap: bool = False, rich: bool = False) -> QLabel:
    w = QLabel()
    w.setTextFormat(Qt.RichText if rich else Qt.PlainText)
    w.setText(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(wrap)
    return w


def literal_text(text: str) -> str:
    """工具提示和静态消息框会自动识别富文本，保留输入中的尖括号与换行。"""
    if "<" not in text:
        return text
    return "<qt>" + _html_escape(text).replace("\n", "<br>") + "</qt>"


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


def set_scroll_content(scroll: QScrollArea, content: QWidget) -> None:
    # 筛选会在输入框或下拉框的信号中触发。等事件处理完再释放旧控件，
    # 防止 setWidget 立即销毁仍在执行 clear() 等操作的信号发送者。
    previous = scroll.takeWidget()
    if previous is not None:
        previous.hide()
        previous.deleteLater()
    scroll.setWidget(content)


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
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    f = p.font()
    f.setPixelSize(max(10, int(size * 0.82)))
    p.setFont(f)
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, text)
    p.end()
    return pm


def make_avatar_pixmap(user: dict | None, size: int = 40) -> QPixmap:
    """用户上传头像和预设头像共用同一层装扮。"""
    from .cosmetics import frame_avatar
    return frame_avatar(_portrait_pixmap(user, size), user)


@lru_cache(maxsize=len(PRESETS))
def _preset_bytes(code: str) -> bytes:
    # 服务端只传编号。文件名必须由安装包中的预设表确定。
    if code not in PRESETS:
        return b""
    path = asset_path(f"avatars/{code.removeprefix('default:')}.svg")
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _preset_renderer(code: str) -> QSvgRenderer | None:
    raw = _preset_bytes(code)
    if not raw:
        return None
    renderer = QSvgRenderer(QByteArray(raw))
    return renderer if renderer.isValid() and not renderer.animated() else None


def _uploaded_avatar(value: str) -> QPixmap:
    # 禁止 Qt 将上传内容自动识别为 SVG，即使它声称自己是 PNG。
    if len(value) > 1024 * 1024:
        return QPixmap()
    header, _, encoded = value.partition(",")
    formats = {"png": b"png", "jpg": b"jpeg", "jpeg": b"jpeg", "gif": b"gif", "webp": b"webp"}
    kind = header.lower().removeprefix("data:image/").removesuffix(";base64")
    if kind not in formats:
        return QPixmap()
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        return QPixmap()
    buffer = QBuffer()
    buffer.setData(raw)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, formats[kind])
    reader.setAutoDetectImageFormat(False)
    return QPixmap.fromImage(reader.read())


def _portrait_pixmap(user: dict | None, size: int) -> QPixmap:
    av = str((user or {}).get("avatar") or "")
    if av in PRESETS and (renderer := _preset_renderer(av)):
        # 小头像先按图稿尺寸绘制，再平滑缩小，保留细线和圆形边缘。
        side = max(128, size)
        portrait = QPixmap(side, side)
        portrait.fill(Qt.transparent)
        painter = QPainter(portrait)
        painter.setRenderHint(QPainter.Antialiasing)
        bounds = QRectF(portrait.rect())
        clip = QPainterPath()
        clip.addEllipse(bounds)
        painter.setClipPath(clip)
        renderer.render(painter, bounds)
        painter.end()
        return portrait.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    if av.startswith("data:image/") and ";base64," in av:
        src = _uploaded_avatar(av)
        if not src.isNull():
            # 直接取原图中央的正方形，避免将极窄的上传图等比例放大成巨幅中间图。
            side = min(src.width(), src.height())
            source = QRectF((src.width() - side) / 2, (src.height() - side) / 2, side, side)
            p = QPainter(pm)
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            path = QPainterPath()
            path.addEllipse(QRectF(0, 0, size, size))
            p.setClipPath(path)
            p.drawPixmap(QRectF(pm.rect()), src, source)
            p.end()
            return pm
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


class ElidedLabel(QLabel):
    """单行纯文本，随可用宽度重新计算省略位置。"""

    def __init__(self, text: str):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text):
        self.full_text = " ".join(text.splitlines())
        self.setAccessibleName(self.full_text)
        self.setToolTip(f"<qt>{_html_escape(self.full_text)}</qt>")
        self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def _elide(self):
        self.setText(self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, self.width()))


class _CardCover(QFrame):
    """在绘制时按可用宽高比取图像中央区域，避免网格缩放时拉伸预览。"""

    def __init__(self, bp: dict, kind: str, compare_button):
        super().__init__()
        self.setObjectName("cover")
        self.setProperty("kind", kind)
        self.border = bp.get("author_blueprint_border")
        self.setFixedHeight(132)
        self.image = QPixmap()
        preview = str(bp.get("preview") or "")
        if preview.startswith("data:image/") and ";base64," in preview:
            try:
                self.image.loadFromData(base64.b64decode(preview.split(",", 1)[1]))
            except ValueError:
                pass
        self.sky = QPixmap()
        if self.image.isNull():
            self.image.load(str(asset_path(f"defaults/{kind}.png")))
            if kind == "mecha" and not self.image.isNull():
                self.sky = self.image.scaled(8, 8, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 11, 12, 8)
        badges = QHBoxLayout()
        badges.addWidget(chip(kind))
        badges.addStretch()
        if bp.get("subscribed"):
            state = QLabel("✓ 已订阅")
            state.setStyleSheet("background: #113e3d; color: #a1ebdc; font-size: 11px;"
                                "border-radius: 10px; padding: 3px 9px;")
            badges.addWidget(state)
        layout.addLayout(badges)
        layout.addStretch()
        bottom = QHBoxLayout()
        if bp.get("game_version"):
            version = ElidedLabel(str(bp["game_version"]))
            version.setStyleSheet("font-size: 11px; color: #c5d7de;")
            bottom.addWidget(version, 1)
        else:
            bottom.addStretch()
        if compare_button is not None:
            bottom.addWidget(compare_button)
        layout.addLayout(bottom)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.image.isNull() or self.rect().isEmpty():
            return
        target = QRectF(self.rect())
        source = QRectF(self.image.rect())
        scale = min(source.width() / target.width(), source.height() / target.height())
        crop = QRectF(target)
        crop.setSize(target.size() * scale)
        crop.moveCenter(source.center())

        path = QPainterPath()
        path.addRoundedRect(target.adjusted(0, 0, 0, 13), 13, 13)
        shade = QLinearGradient(0, 0, 0, target.height())
        shade.setColorAt(0, QColor(3, 16, 23, 64))
        shade.setColorAt(0.56, QColor(3, 16, 23, 0))
        shade.setColorAt(1, QColor(3, 16, 23, 202))
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setClipPath(path)
        if not self.sky.isNull() and crop.width() < source.width():
            # 机甲默认图左右各有图文。窄列保留整幅，下对齐，用顶部底色衔接徽章。
            image_top = target.height() - source.height() * target.width() / source.width()
            painter.drawPixmap(QRectF(0, 0, target.width(), image_top), self.sky,
                               QRectF(0, 0, self.sky.width(), 1))
            painter.drawPixmap(target.adjusted(0, image_top, 0, 0), self.image, source)
        else:
            painter.drawPixmap(target, self.image, crop)
        painter.fillRect(target, shade)
        if self.border:
            from .cosmetics import draw_border
            draw_border(painter, self.border, target)
        painter.end()


def _card_count(value: int) -> str:
    if value >= 100_000_000:
        return f"{value / 100_000_000:.1f}亿"
    if value >= 10_000:
        return f"{value / 10_000:.1f}万"
    return str(value)


class BlueprintCard(QFrame):
    """广场、订阅和个人主页共用的蓝图卡片。"""

    clicked = Signal(int)

    def __init__(self, bp: dict, parent=None, *, compare_button=None):
        super().__init__(parent)
        self.bp = bp
        self.setObjectName("bpcard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedHeight(248)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setStyleSheet("""
            QLabel[kindchip="true"] { background: rgba(5, 21, 29, 230); font-weight: 600; }
        """)

        kind = valid_kind(bp.get("kind"))
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_CardCover(bp, kind, compare_button))

        body = QVBoxLayout()
        body.setContentsMargins(14, 9, 14, 10)
        body.setSpacing(4)
        root.addLayout(body)

        title = ElidedLabel(bp.get("title") or "未命名蓝图")
        title.setObjectName("blueprintTitle")
        self.setAccessibleName(f"{kind_label(kind)} · {title.full_text}")
        heading = QHBoxLayout()
        heading.setSpacing(8)
        heading.addWidget(title, 1)
        price = int(bp.get("price", 1))
        cost = QLabel(f"{price} 积分" if price else "免费")
        cost.setObjectName("blueprintPrice")
        cost.setProperty("free", not price)
        heading.addWidget(cost, 0, Qt.AlignVCenter)
        body.addLayout(heading)

        meta = QHBoxLayout()
        meta.setSpacing(6)
        category = (bp.get("category_path") or bp.get("category") or "").replace("/", " › ")
        author = bp.get("author_name") or "佚名"
        byline = ElidedLabel(author + ("  ·  " + category if category else ""))
        byline.setObjectName("blueprintByline")
        meta.addWidget(byline, 1)
        if bp.get("author_sponsor_active"):
            meta.addWidget(QLabel(sponsor_name_html("", True)))
        body.addLayout(meta)
        body.addStretch()
        body.addWidget(hline())
        body.addSpacing(3)

        stats = QHBoxLayout()
        stats.setSpacing(8)
        count = bp.get("rating_count") or 0
        if count and bp.get("avg_rating") is not None:
            score = f"{float(bp['avg_rating']):.1f}"
            rating = QLabel(f"<span style='color:#ffc857'>★</span> {score}"
                            f" <span style='color:#a8c2ca'>({_card_count(count)})</span>")
            rating.setToolTip(f"{count} 人评分")
            rating.setAccessibleName(f"{score} 星，{count} 人评分")
        else:
            rating = lbl("☆ 暂无评分", "muted")
            rating.setAccessibleName("暂无评分")
        rating.setObjectName("blueprintRating")
        rating.setStyleSheet("font-size: 12px;")
        stats.addWidget(rating)
        used = bp.get("use_count", 0)
        usage = f"使用 {_card_count(used)}"
        full = f"使用 {used}"
        if kind == "factory":
            buildings = bp.get("buildings", 0)
            usage += f"   建筑 {_card_count(buildings)}"
            full += f"   建筑 {buildings}"
        values = ElidedLabel(usage)
        values.setObjectName("blueprintUsage")
        values.setProperty("role", "small")
        values.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        values.setToolTip(full)
        values.setAccessibleName(full)
        stats.addWidget(values, 1)
        body.addLayout(stats)
        self.setAccessibleDescription(
            f"{byline.full_text}，{cost.text()}，{rating.accessibleName()}，{full}。按回车或空格查看详情。")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            event.accept()
            self.clicked.emit(int(self.bp["id"]))
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            event.accept()
            if not event.isAutoRepeat():
                self.clicked.emit(int(self.bp["id"]))
            return
        super().keyPressEvent(event)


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
