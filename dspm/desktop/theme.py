"""桌面程序的配色和 QSS。深空蓝底 + 青色主色 + 金色点缀。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPalette, QFont

C_BG = "#06141b"
C_PANEL = "#0b2029"
C_LINE = "#1c3642"
C_TEXT = "#e8f2ee"
C_MUTED = "#88a4ad"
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


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(C_BG))
    pal.setColor(QPalette.WindowText, QColor(C_TEXT))
    pal.setColor(QPalette.Base, QColor("#081a23"))
    pal.setColor(QPalette.AlternateBase, QColor("#0c242d"))
    pal.setColor(QPalette.Text, QColor(C_TEXT))
    pal.setColor(QPalette.Button, QColor("#0f2630"))
    pal.setColor(QPalette.ButtonText, QColor("#dbe7f7"))
    pal.setColor(QPalette.Highlight, QColor("#1d5f89"))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.PlaceholderText, QColor("#5c737f"))
    pal.setColor(QPalette.ToolTipBase, QColor("#112c36"))
    pal.setColor(QPalette.ToolTipText, QColor(C_TEXT))
    app.setPalette(pal)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    try:
        bg = asset_path("brand/galaxy-bg.png")
        extra = QSS
        if bg.is_file():
            extra += "\nQFrame#sidebar { border-image: url(" + bg.as_posix() + ") 0 0 0 0 stretch stretch; }\n"
        app.setStyleSheet(extra)
    except Exception:
        app.setStyleSheet(QSS)
    app.setWindowIcon(make_icon())


QSS = r"""
QWidget { color: #e8f2ee; font-size: 13px; }
QMainWindow, QDialog { background: #06141b; }
QWidget#root { background: #06141b; }
QFrame#sidebar { background: #071820; border-right: 1px solid #18323d; }
QLabel[role="h1"] { font-size: 26px; font-weight: 700; }
QLabel[role="h2"] { font-size: 18px; font-weight: 600; }
QLabel[role="h3"] { font-size: 14px; font-weight: 600; }
QLabel[role="muted"] { color: #88a4ad; }
QLabel[role="small"] { font-size: 12px; }
QLabel[role="err"] { color: #ff9b9b; font-size: 12px; }
QLabel[role="ok"] { color: #9adfbb; font-size: 12px; }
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
QPushButton:hover { border-color: #4c7980; background: #132c37; }
QPushButton:pressed { background: #1a3943; }
QPushButton:disabled { color: #4d616b; border-color: #1b2d36; background: #0a1b24; }
QPushButton[variant="primary"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #7edccb, stop:1 #3d9ca6);
    color: #04171b; border: none; font-weight: 600; padding: 8px 16px;
}
QPushButton[variant="primary"]:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #a4ebdd, stop:1 #56b7ba); }
QPushButton[variant="gold"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f1cd8d, stop:1 #c8924d);
    color: #1c1406; border: none; font-weight: 600; padding: 8px 16px;
}
QPushButton[variant="gold"]:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f7dfae, stop:1 #d3a658); }
QPushButton[variant="ghost"] { background: transparent; border: 1px solid #2a4651; }
QPushButton[variant="ghost"]:hover { border-color: #4c7980; background: #102b33; }
QPushButton[variant="link"] { background: transparent; border: none; color: #74d8c7; padding: 2px 0; text-align: left; }
QPushButton[variant="link"]:hover { color: #adefdf; }
QPushButton[variant="danger"] { background: transparent; border: 1px solid rgba(255,123,123,.4); color: #ff9b9b; }
QPushButton[variant="danger"]:hover { background: rgba(255,123,123,.1); }
QPushButton[nav="true"] {
    text-align: left; padding: 9px 14px; border: 0; border-radius: 10px;
    background: transparent; color: #88a4ad; font-size: 14px;
}
QPushButton[nav="true"]:hover { background: #152d36; color: #e8f2ee; }
QPushButton[nav="true"][active="true"] { background: rgba(79,214,255,.13); color: #74d8c7; }
QPushButton[filter="true"] {
    border-radius: 15px; padding: 4px 13px; font-size: 12px;
    background: #0a1d26; color: #88a4ad; border: 1px solid #1c3642;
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

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox {
    background: #081a23; border: 1px solid #1c3642; border-radius: 9px;
    padding: 7px 10px; selection-background-color: #1b454a; color: #e8f2ee;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #3c8d8e; }
QComboBox::drop-down { border: 0; width: 22px; }
QComboBox QAbstractItemView { background: #0b1f28; border: 1px solid #25434c; selection-background-color: #1b3d47; }
QPlainTextEdit { padding: 8px; }

QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #213b44; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #32616a; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #213b44; border-radius: 5px; min-width: 30px; }

QFrame[card="true"] { background: #0b2029; border: 1px solid #1c3642; border-radius: 14px; }
QFrame[card="true"][hoverable="true"]:hover { border-color: #4e7e82; background: #102b35; }
QFrame#bpcard { background: #0b2029; border: 1px solid #1c3642; border-radius: 14px; }
QFrame#bpcard:hover { border-color: #4e7e82; background: #102b35; }
QFrame#cover { border: 0; border-top-left-radius: 13px; border-top-right-radius: 13px; }
QFrame#cover[kind="factory"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0d2a3f, stop:1 #0a1827); }
QFrame#cover[kind="dyson_sphere"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #35290d, stop:1 #1a150b); }
QFrame#cover[kind="mecha"] { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #2a1b42, stop:1 #140f22); }
QFrame[line="true"] { background: #17253a; border: 0; max-height: 1px; min-height: 1px; }

QTabWidget::pane { border: 0; background: transparent; }
QTabBar::tab { background: transparent; color: #88a4ad; padding: 8px 16px; border: 0; border-bottom: 2px solid transparent; font-size: 13px; }
QTabBar::tab:hover { color: #e8f2ee; }
QTabBar::tab:selected { color: #74d8c7; border-bottom: 2px solid #74d8c7; }

QTableWidget { background: #0b1626; border: 1px solid #1c3642; border-radius: 10px; gridline-color: #17263c; }
QTableWidget::item { padding: 5px 7px; }
QTableWidget::item:selected { background: #1b3d47; }
QHeaderView::section { background: #0b1f28; color: #88a4ad; border: 0; border-bottom: 1px solid #1c3642; padding: 7px; }
QTableCornerButton::section { background: #0b1f28; border: 0; }

QMenu { background: #101c2f; border: 1px solid #223a59; }
QMenu::item { padding: 6px 20px; }
QMenu::item:selected { background: #1a3550; }
QToolTip { background: #112c36; color: #e8f2ee; border: 1px solid #2a4366; padding: 4px; }
QMessageBox { background: #0a1d26; }
QStatusBar { color: #88a4ad; background: #071820; border-top: 1px solid #18323d; }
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
