"""Unified Obsidian desktop design tokens & QSS generators.

Aligned 1:1 with the Web PWA palette in ``app/server/static/style.css`` so
HUD, popover, preset editor, quick-add dialog, QR dialog, and toast feel
like a single flagship product.
"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont

# ------------------------------------------------------------------ palette

BG_BASE = "#0B0D11"
BG_SURFACE = "#13161C"
BG_ELEVATED = "#1A1E27"
BG_HOVER = "rgba(255, 255, 255, 20)"
BG_ACTIVE = "rgba(255, 255, 255, 34)"

BORDER_SUBTLE = "rgba(255, 255, 255, 23)"
BORDER_STRONG = "rgba(255, 255, 255, 46)"

FG_PRIMARY = "#F1F4F8"
FG_SECONDARY = "#A2ACB8"
FG_MUTED = "#687382"

ACCENT = "#4F8FF7"
OK = "#52C48A"
WARN = "#E5A93B"
ERR = "#E05D5D"

MONO_FAMILY = '"Cascadia Mono", "Consolas", monospace'
UI_FONT_FAMILY = '"Segoe UI Variable Text", "Microsoft YaHei UI", "Yu Gothic UI", sans-serif'

# -------------------------------------------------------- subtitle canvas colors

SUB_DST_FINAL = QColor(255, 255, 255)
SUB_SRC_FINAL = QColor(184, 199, 212)
SUB_DST_DRAFT = QColor(203, 213, 225, 200)
SUB_SRC_DRAFT = QColor(142, 164, 184, 184)
SUB_PENDING = QColor(148, 163, 184, 175)
SUB_SHADOW = QColor(0, 0, 0, 148)
SUB_OUTLINE = QColor(0, 0, 0, 208)
SUB_HINT = QColor(229, 169, 59)


def make_subtitle_font(pixel_size: int, bold: bool = False) -> QFont:
    font = QFont("Segoe UI Variable Text")
    font.setFamilies(["Segoe UI Variable Text", "Microsoft YaHei UI", "Yu Gothic UI"])
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    font.setStyleStrategy(QFont.PreferAntialias)
    return font


def status_dot_style(color: str) -> str:
    return f"background:{color}; border-radius:4px; border:none;"


# ------------------------------------------------------------------ QSS builders


def toast_qss() -> str:
    return (
        f"color:{FG_PRIMARY}; background:rgba(19, 22, 28, 240);"
        f"border:1px solid {BORDER_STRONG}; border-radius:9px;"
        f"padding:8px 14px; font-size:12.5px; font-family:{UI_FONT_FAMILY};"
    )


def dock_qss() -> str:
    return f"""
QFrame#hoverDock {{
    background: rgba(19, 22, 28, 226);
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 14px;
}}
QFrame#hoverDock QPushButton {{
    background: transparent;
    color: {FG_SECONDARY};
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 2px 7px;
    font-size: 11.5px;
    font-family: {UI_FONT_FAMILY};
    min-height: 20px;
}}
QFrame#hoverDock QPushButton:hover {{
    background: {BG_HOVER};
    color: {FG_PRIMARY};
}}
QFrame#hoverDock QPushButton:pressed {{
    background: {BG_ACTIVE};
}}
QFrame#hoverDock QPushButton:checked {{
    background: rgba(79, 143, 247, 50);
    border-color: rgba(79, 143, 247, 130);
    color: {FG_PRIMARY};
}}
QFrame#hoverDock QPushButton#gear {{
    padding: 0;
    border-radius: 12px;
    font-size: 13px;
    color: {FG_SECONDARY};
}}
QFrame#hoverDock QPushButton#gear:hover {{
    background: {BG_HOVER};
    color: {FG_PRIMARY};
}}
"""


def popover_qss() -> str:
    return f"""
QWidget#popover {{
    background: rgba(19, 22, 28, 244);
    border: 1px solid {BORDER_STRONG};
    border-radius: 12px;
    font-family: {UI_FONT_FAMILY};
}}
QWidget#popover QLabel {{
    background: transparent;
    border: none;
    color: {FG_SECONDARY};
    font-size: 12px;
}}
QWidget#popover QLabel.sectionTitle {{
    color: {FG_MUTED};
    font-size: 10.5px;
    font-weight: 600;
    letter-spacing: 0.6px;
}}
QWidget#popover QLabel.monoValue {{
    color: {FG_PRIMARY};
    font-family: {MONO_FAMILY};
    font-size: 11.5px;
}}
QWidget#popover QLabel.statusTitle {{
    color: {FG_PRIMARY};
    font-size: 12px;
    font-weight: 600;
}}
QWidget#popover QFrame.divider {{
    background: {BORDER_SUBTLE};
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QWidget#popover QPushButton {{
    background: rgba(255, 255, 255, 11);
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12px;
}}
QWidget#popover QPushButton:hover {{
    background: {BG_HOVER};
    border-color: {BORDER_STRONG};
}}
QWidget#popover QPushButton:pressed {{
    background: {BG_ACTIVE};
}}
QWidget#popover QPushButton:disabled {{
    color: {FG_MUTED};
    background: rgba(255, 255, 255, 5);
}}
QWidget#popover QPushButton:checked {{
    background: rgba(79, 143, 247, 46);
    border-color: rgba(79, 143, 247, 130);
    color: {FG_PRIMARY};
}}
QWidget#popover QPushButton#retryBtn {{
    background: rgba(224, 93, 93, 38);
    border-color: rgba(224, 93, 93, 130);
    color: #FCA5A5;
    padding: 2px 8px;
    font-size: 11px;
}}
QWidget#popover QPushButton#retryBtn:hover {{
    background: rgba(224, 93, 93, 72);
}}
QWidget#popover QComboBox {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 4px 9px;
    font-size: 12px;
}}
QWidget#popover QComboBox:hover {{
    border-color: {BORDER_STRONG};
}}
QWidget#popover QComboBox:disabled {{
    color: {FG_MUTED};
}}
QWidget#popover QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QWidget#popover QComboBox QAbstractItemView {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    selection-background-color: rgba(79, 143, 247, 56);
    selection-color: #FFFFFF;
    outline: none;
    padding: 3px;
}}
QWidget#popover QSlider::groove:horizontal {{
    height: 4px;
    background: rgba(255, 255, 255, 24);
    border-radius: 2px;
}}
QWidget#popover QSlider::sub-page:horizontal {{
    height: 4px;
    background: {ACCENT};
    border-radius: 2px;
}}
QWidget#popover QSlider::handle:horizontal {{
    width: 13px;
    height: 13px;
    margin: -5px 0;
    background: {FG_PRIMARY};
    border: 1px solid rgba(11, 13, 17, 120);
    border-radius: 6px;
}}
QWidget#popover QSlider::handle:horizontal:hover {{
    background: #FFFFFF;
}}
"""


def dialog_qss() -> str:
    return f"""
QDialog {{
    background: {BG_SURFACE};
    color: {FG_PRIMARY};
    font-family: {UI_FONT_FAMILY};
}}
QLabel {{
    color: {FG_SECONDARY};
    font-size: 12px;
}}
QLabel.sectionTitle {{
    color: {FG_MUTED};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.4px;
}}
QLabel#badge {{
    background: rgba(255, 255, 255, 14);
    color: {FG_SECONDARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 9px;
    padding: 2px 8px;
    font-family: {MONO_FAMILY};
    font-size: 11px;
}}
QLabel#lintBar {{
    background: rgba(229, 169, 59, 18);
    color: {WARN};
    border: 1px solid rgba(229, 169, 59, 65);
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 11.5px;
}}
QLabel#lintBar[ok="true"] {{
    background: rgba(82, 196, 138, 16);
    color: {OK};
    border-color: rgba(82, 196, 138, 55);
}}
QLabel#previewCard {{
    background: {BG_BASE};
    color: {FG_SECONDARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
}}
QLineEdit, QPlainTextEdit {{
    background: {BG_BASE};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 6px 9px;
    font-size: 12.5px;
    selection-background-color: rgba(79, 143, 247, 80);
}}
QLineEdit:focus, QPlainTextEdit:focus {{
    border-color: rgba(79, 143, 247, 160);
}}
QTableWidget {{
    background: {BG_BASE};
    alternate-background-color: #101319;
    color: {FG_PRIMARY};
    gridline-color: transparent;
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 8px;
    font-size: 12.5px;
    outline: none;
}}
QTableWidget::item {{
    padding: 6px 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 10);
}}
QTableWidget::item:selected {{
    background: rgba(79, 143, 247, 46);
    color: #FFFFFF;
}}
QHeaderView::section {{
    background: {BG_ELEVATED};
    color: {FG_SECONDARY};
    border: none;
    border-bottom: 1px solid {BORDER_SUBTLE};
    padding: 6px 8px;
    font-size: 11.5px;
    font-weight: 600;
}}
QComboBox {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 5px 9px;
    font-size: 12.5px;
}}
QComboBox:hover {{
    border-color: {BORDER_STRONG};
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    selection-background-color: rgba(79, 143, 247, 56);
    selection-color: #FFFFFF;
    outline: none;
}}
QPushButton {{
    background: rgba(255, 255, 255, 12);
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 7px;
    padding: 5px 12px;
    font-size: 12px;
}}
QPushButton:hover {{
    background: {BG_HOVER};
    border-color: {BORDER_STRONG};
}}
QPushButton:pressed {{
    background: {BG_ACTIVE};
}}
QPushButton#primary {{
    background: {FG_PRIMARY};
    color: #0B0D11;
    border: none;
    font-weight: 600;
}}
QPushButton#primary:hover {{
    background: #FFFFFF;
}}
QPushButton#danger {{
    background: rgba(224, 93, 93, 22);
    color: #FCA5A5;
    border-color: rgba(224, 93, 93, 72);
}}
QPushButton#danger:hover {{
    background: rgba(224, 93, 93, 46);
    border-color: rgba(224, 93, 93, 130);
}}
QFrame#qrCard {{
    background: #FFFFFF;
    border-radius: 12px;
    padding: 10px;
}}
"""
