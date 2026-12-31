"""桌面程序的配色和 QSS。深空蓝底 + 青色主色 + 金色点缀。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPalette, QFont

C_BG = "#06141b"
C_PANEL = "#0b2029"
C_LINE = "#1c3642"
C_TEXT = "#e8f2ee"
C_MUTED = "#9bb6c0"
C_CYAN = "#74d8c7"
C_GOLD = "#e7b36a"
C_GREEN = "#7cd7a6"
C_RED = "#e8968d"
C_VIOLET = "#b8a6d9"


def asset_path(rel: str) -> Path:
    """开发目录与 PyInstaller 打包后都能找到 assets/ 里的文件。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "assets" / rel
    return Path(__file__).resolve().parents[2] / "assets" / rel


def reduced_motion() -> bool:
    """应用只读取当前的 Windows 动效偏好，不修改系统设置。"""
    if os.environ.get("DSPM_REDUCE_MOTION", "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    if sys.platform == "win32":
        import ctypes

        enabled = ctypes.c_int()
        try:
            # SPI_GETCLIENTAREAANIMATION 返回 BOOL。读取失败时保留静态反馈。
            ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
            return not ok or not enabled.value
        except (AttributeError, OSError):
            return True
    return False


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(C_BG))
    pal.setColor(QPalette.WindowText, QColor(C_TEXT))
    pal.setColor(QPalette.Base, QColor("#081a23"))
    pal.setColor(QPalette.AlternateBase, QColor("#0c242d"))
    pal.setColor(QPalette.Text, QColor(C_TEXT))
    pal.setColor(QPalette.Button, QColor("#0f2630"))
    pal.setColor(QPalette.ButtonText, QColor(C_TEXT))
    pal.setColor(QPalette.Highlight, QColor("#215866"))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.PlaceholderText, QColor("#90aeb8"))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        pal.setColor(QPalette.Disabled, role, QColor("#78929c"))
    pal.setColor(QPalette.ToolTipBase, QColor("#112c36"))
    pal.setColor(QPalette.ToolTipText, QColor(C_TEXT))
    app.setPalette(pal)
    if sys.platform == "win32":
        font = QFont(app.font())
        font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", font.family()])
        font.setPixelSize(13)
        app.setFont(font)
    elif sys.platform == "darwin":
        app.setFont(QFont("PingFang SC", 10))
    try:
        bg = asset_path("brand/galaxy-bg.png")
        extra = QSS
        arrow = asset_path("icons/chevron-down.svg")
        if arrow.is_file():
            extra += """
            QComboBox::drop-down { border: none; width: 26px; background: transparent; }
            QComboBox::down-arrow { image: url("%s"); width: 10px; height: 7px; }
            """ % arrow.as_posix()
        if bg.is_file():
            extra += '\nQFrame#sidebar { border-image: url("%s") 0 0 0 0 stretch stretch; }\n' % bg.as_posix()
        app.setStyleSheet(extra)
    except Exception:
        app.setStyleSheet(QSS)
    app.setWindowIcon(make_icon())


QSS = r"""
QWidget { color: #e8f2ee; font-size: 13px; }
QMainWindow, QDialog { background: #06141b; }
QWidget#root { background: #06141b; }
QFrame#sidebar { background: #071820; border-right: 1px solid #20404b; }
QFrame#navMarker { background: #89ead6; border: none; border-radius: 2px; }
QLabel[role="brand"] { font-size: 16px; font-weight: 700; }
QLabel[role="brandGame"] { font-size: 12px; color: #9bb6c0; letter-spacing: 2px; }
QLabel[role="navGroup"] { color: #98b5c1; font-size: 12px; font-weight: 600; padding: 0 12px 2px; }
QLabel#sidebarName { font-size: 14px; font-weight: 600; }
QLabel#sidebarRole { color: #a5bec8; font-size: 12px; }
QLabel#sidebarSponsor {
    font-size: 11px; font-weight: 600; color: #f4d899; background: #362e1b;
    border-radius: 5px; padding: 1px 6px;
}
QLabel#sidebarVersion { font-size: 11px; color: #90aab5; }
QLabel[role="h1"] { font-size: 26px; font-weight: 700; }
QLabel[role="h2"] { font-size: 18px; font-weight: 600; }
QLabel[role="h3"] { font-size: 14px; font-weight: 600; }
QLabel[role="muted"] { color: #9bb6c0; }
QLabel[role="small"] { font-size: 12px; }
QLabel[role="err"] { color: #ff9b9b; font-size: 12px; }
QLabel[role="ok"] { color: #9adfbb; font-size: 12px; }
QLabel#catalogStats { font-size: 12px; color: #9bb6c0; }
QLabel#catalogStatus { font-size: 13px; color: #abc4cc; }
QLabel#catalogStatus[state="busy"] { color: #91e5d8; font-weight: 600; }
QLabel#catalogStatus[state="error"] { color: #ffaaa1; font-weight: 600; }
QFrame#catalogNotice {
    background: #091d26; border: 1px dashed #30505c; border-radius: 14px;
}
QFrame#catalogNotice[failed="true"] { background: #1d2028; border: 1px solid #67444a; }
QLabel#catalogWarning {
    color: #ffbbb2; background: #472e34; border: 1px solid #865055; border-radius: 21px;
    font-size: 23px; font-weight: 700;
}
QLabel[role="path"] {
    font-family: "Cascadia Code", Consolas;
    font-size: 12px;
    color: #9ed5cf;
    background: #071a22;
    border: 1px solid #1c3642;
    border-radius: 8px;
    padding: 7px 10px;
}
QLabel[role="code"] {
    font-family: "Cascadia Code", Consolas;
    font-size: 24px;
    font-weight: 600;
    color: #74d8c7;
    letter-spacing: 2px;
    background: #071a22;
    border: 1px solid #21404a;
    border-radius: 10px;
    padding: 10px 16px;
}
QLabel[role="stat"] {
    font-size: 12px;
    color: #93aab0;
    background: #0a1d26;
    border: 1px solid #1c3642;
    border-radius: 9px;
    padding: 4px 10px;
}
QLabel[kindchip="true"] {
    font-size: 11px;
    border-radius: 10px;
    padding: 2px 8px;
}
QLabel[kindchip="true"][kind="factory"] { color: #74d8c7; border: 1px solid rgba(79,214,255,.35); background: rgba(79,214,255,.08); }
QLabel[kindchip="true"][kind="dyson_sphere"] { color: #e7b36a; border: 1px solid rgba(255,200,87,.38); background: rgba(255,200,87,.08); }
QLabel[kindchip="true"][kind="mecha"] { color: #b8a6d9; border: 1px solid rgba(196,155,255,.4); background: rgba(196,155,255,.08); }

QPushButton {
    border: 1px solid #2a4651;
    border-radius: 10px;
    padding: 7px 14px;
    background: #0f2630;
    color: #dbe7f7;
    text-align: center;
}
QPushButton:hover { border-color: #54888e; background: #153540; }
QPushButton:pressed { background: #1c4550; }
QPushButton[variant="primary"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #89e5d4, stop:1 #55bfb8);
    color: #04171b; border: 1px solid transparent; font-weight: 600; padding: 7px 15px;
}
QPushButton[variant="primary"]:hover { background: #a1ebdb; }
QPushButton[variant="primary"]:pressed { background: #50b7ab; }
QPushButton[variant="gold"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f1cd8d, stop:1 #c8924d);
    color: #1c1406; border: 1px solid transparent; font-weight: 600; padding: 7px 15px;
}
QPushButton[variant="gold"]:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f7dfae, stop:1 #d3a658); }
QPushButton[variant="gold"]:pressed { background: #daaa63; }
QPushButton[variant="ghost"] { background: transparent; border: 1px solid #2a4651; }
QPushButton[variant="ghost"]:hover { border-color: #4c7980; background: #102b33; }
QPushButton[variant="ghost"]:pressed { background: #1c4550; }
QPushButton[variant="link"] {
    background: transparent; border: none; border-bottom: 1px solid transparent;
    color: #74d8c7; padding: 2px 0 1px; text-align: left; border-radius: 3px;
}
QPushButton[variant="link"]:hover { color: #adefdf; }
QPushButton[variant="back"] {
    background: #133b42; color: #a5f4e4; border: 1px solid #488f8c;
    font-size: 16px; font-weight: 600; padding: 8px 18px;
}
QPushButton[variant="back"]:hover { background: #195157; color: #e0fff7; border-color: #74d8c7; }
QPushButton[variant="back"]:pressed { background: #0b2a33; }
QPushButton[variant="back"]:focus { border-color: #d6fff7; }
QPushButton[variant="danger"] { background: transparent; border: 1px solid rgba(255,123,123,.4); color: #ff9b9b; }
QPushButton[variant="danger"]:hover { background: rgba(255,123,123,.1); }
QPushButton[variant="danger"]:pressed { background: #4f3038; }
QPushButton[nav="true"] {
    text-align: left; padding: 8px 14px; border: 1px solid transparent; border-radius: 9px;
    background: transparent; color: #b8cfd6; font-size: 14px;
}
QPushButton[nav="true"]:hover { background: #152d36; color: #e8f2ee; }
QPushButton[nav="true"]:pressed { background: #21434f; }
QPushButton[nav="true"][active="true"] { background: #133b42; border-color: #24545c; color: #a5f4e4; font-weight: 600; }
QPushButton[filter="true"] {
    border-radius: 8px; padding: 5px 8px; font-size: 12px;
    background: #0b1e27; color: #adbec7; border: 1px solid #1c3642;
}
QPushButton[filter="true"]:hover { color: #e8f2ee; }
QPushButton[filter="true"][active="true"] { color: #9fe3d8; border-color: rgba(116,216,199,.42); background: rgba(116,216,199,.08); }
QPushButton[filter="true"]:checked { color: #e2f5ef; border-color: rgba(116,216,199,.62); background: rgba(116,216,199,.13); font-weight: 600; }
QPushButton[filter="true"]:checked:hover { color: #f4fbf8; background: rgba(116,216,199,.19); }
QPushButton[star="true"] { border: 0; background: transparent; color: #2f4b55; font-size: 28px; padding: 0 3px; }
QPushButton[star="true"]:hover { color: #d2a453; }
QPushButton[star="true"][on="true"] { color: #e7b36a; }
QPushButton[sweat="true"] { border: 0; background: transparent; padding: 0; }
QPushButton[sweat="true"]:hover { background: rgba(79,214,255,.08); border-radius: 18px; }
QPushButton:focus, QPushButton[variant="ghost"]:focus, QPushButton[variant="danger"]:focus,
QPushButton[nav="true"]:focus, QPushButton[nav="true"][active="true"]:focus,
QPushButton[filter="true"]:focus, QPushButton[filter="true"]:checked:focus { border-color: #9ef1df; }
QPushButton[variant="link"]:focus { color: #d6fff7; background: #12424b; border-bottom-color: #88efda; }
QPushButton[variant="primary"]:focus, QPushButton[variant="gold"]:focus { border-color: #ffffff; }
QPushButton[star="true"]:focus, QPushButton[sweat="true"]:focus { background: #215866; }
QPushButton:disabled, QPushButton[variant="primary"]:disabled, QPushButton[variant="gold"]:disabled,
QPushButton[variant="back"]:disabled, QPushButton[variant="ghost"]:disabled, QPushButton[variant="danger"]:disabled,
QPushButton[filter="true"]:disabled { color: #78929c; border-color: #263d46; background: #0b1c24; }
QPushButton[variant="link"]:disabled { color: #78929c; background: transparent; border-color: transparent; }

QLineEdit#catalogSearch { min-height: 22px; padding: 7px 14px; background: #0a202a; border-color: #28434d; }
QLineEdit#catalogSearch:focus { border-color: #80dec9; }
QLabel#searchShortcut {
    background: #102e38; color: #b4ccd3; border: 1px solid #315460; border-radius: 5px;
    font-size: 12px; padding: 1px 6px;
}
QFrame#kindSwitch { background: #0d232d; border: 1px solid #1d3944; border-radius: 10px; }
QFrame#kindSwitch QPushButton {
    background: transparent; border: 1px solid transparent; color: #acc3cc; padding: 4px 12px; border-radius: 7px;
}
QFrame#kindSwitch QPushButton:hover { background: #18363e; color: #e8f2ee; }
QFrame#kindSwitch QPushButton:checked { color: #9cecdf; background: #1a494c; font-weight: 600; }
QFrame#kindSwitch QPushButton:focus { border-color: #9ef1df; }
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #081a23; border: 1px solid #2b4954; border-radius: 9px;
    padding: 7px 10px; selection-background-color: #215866; selection-color: white; color: #e8f2ee;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus { border-color: #80dec9; }
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QComboBox:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled { color: #78929c; border-color: #203b45; }
QCheckBox:focus, QRadioButton:focus { background: #163a42; color: #b4f8e8; }
QComboBox { padding-right: 22px; }
QComboBox QAbstractItemView { background: #0b1f28; border: 1px solid #25434c; selection-background-color: #1b3d47; }
QPlainTextEdit { padding: 8px; }

QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #355765; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background: #56838d; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #355765; border-radius: 5px; min-width: 30px; }

QFrame[card="true"] { background: #0b2029; border: 1px solid #1c3642; border-radius: 14px; }
QFrame[card="true"][hoverable="true"]:hover { border-color: #4e7e82; background: #102b35; }
QFrame#bpcard { background: #0b2029; border: 1px solid #1c3642; border-radius: 14px; }
QFrame#bpcard:hover { border-color: #54878b; background: #102b35; }
QFrame#bpcard:focus { border-color: #9ef1df; background: #10333c; }
QLabel#blueprintTitle { font-size: 16px; font-weight: 600; }
QLabel#blueprintByline { font-size: 12px; color: #a8c2ca; }
QLabel#blueprintPrice {
    color: #f4ce8d; background: #372d1e; border-radius: 5px; padding: 1px 6px;
    font-size: 12px; font-weight: 600;
}
QLabel#blueprintPrice[free="true"] { color: #98e4d1; background: #123d3b; }
QFrame#cover { border: 0; border-top-left-radius: 13px; border-top-right-radius: 13px; }
QFrame#cover[kind="factory"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0d2a3f, stop:1 #0a1827); }
QFrame#cover[kind="dyson_sphere"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #35290d, stop:1 #1a150b); }
QFrame#cover[kind="mecha"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2a1b42, stop:1 #140f22); }
QFrame[line="true"] { background: #17253a; border: 0; max-height: 1px; min-height: 1px; }

QTabWidget::pane { border: 0; background: transparent; }
QTabBar::tab { background: transparent; color: #9bb6c0; padding: 8px 16px; border: 0; border-bottom: 2px solid transparent; font-size: 13px; }
QTabBar::tab:hover { color: #e8f2ee; }
QTabBar::tab:selected { color: #91e5d8; border-bottom: 2px solid #74d8c7; }
QTabBar::tab:selected:focus { color: #d6fff7; background: #12424b; }

QTableWidget { background: #0b2029; border: 1px solid #1c3642; border-radius: 10px; gridline-color: #1c3642; }
QTableWidget:focus { border-color: #80dec9; }
QTableWidget::item { padding: 5px 7px; }
QTableWidget::item:selected { background: #215866; color: #ffffff; }
QHeaderView::section { background: #102b35; color: #abc4cc; border: 0; border-bottom: 1px solid #254650; padding: 7px; }
QTableCornerButton::section { background: #0b1f28; border: 0; }

QMenu { background: #101c2f; border: 1px solid #223a59; }
QMenu::item { padding: 6px 20px; }
QMenu::item:selected { background: #1a3550; }
QToolTip { background: #112c36; color: #e8f2ee; border: 1px solid #2a4366; padding: 4px; }
QMessageBox { background: #0a1d26; }
QProgressBar { background: #112c36; border: 1px solid #25434c; border-radius: 7px;
               text-align: center; min-height: 20px; color: #e8f2ee; }
QProgressBar::chunk { background: #21726e; border-radius: 6px; }
QStatusBar { color: #9bb6c0; background: #071820; border-top: 1px solid #18323d; }
"""


def make_icon(size: int = 64) -> QIcon:
    """画一个简版轨道图标（不需要外部图片）。"""
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0a1424"))
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)

    p.setBrush(QColor(C_CYAN))
    p.drawEllipse(QRectF(size * 0.33, size * 0.33, size * 0.34, size * 0.34))

    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(C_CYAN), size * 0.04))
    p.save()
    p.translate(size / 2, size / 2)
    p.rotate(-28)
    p.drawEllipse(QRectF(-size * 0.43, -size * 0.16, size * 0.86, size * 0.32))
    p.restore()

    p.setPen(QPen(QColor(C_GOLD), size * 0.035))
    p.save()
    p.translate(size / 2, size / 2)
    p.rotate(38)
    p.drawEllipse(QRectF(-size * 0.43, -size * 0.16, size * 0.86, size * 0.32))
    p.restore()

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C_GOLD))
    p.drawEllipse(QRectF(size * 0.79, size * 0.30, size * 0.09, size * 0.09))
    p.end()
    return QIcon(pix)
