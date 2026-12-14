"""Apple Human Interface inspired dark design system for LiveSub-Hub.

True-neutral OLED / dark graphite materiality aligned 1:1 with the Web PWA
in ``app/server/static/style.css``: concentric specular rims, SF-inspired
monochrome vector symbols, and a smooth native-feel pill toggle switch.
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget

# ------------------------------------------------------------------ palette

BG_BASE = "#000000"
BG_SURFACE = "#1C1C1E"
BG_ELEVATED = "#2C2C2E"
BG_GROUP = "rgba(44, 44, 46, 178)"
BG_HOVER = "rgba(255, 255, 255, 24)"
BG_ACTIVE = "rgba(255, 255, 255, 42)"

BORDER_SUBTLE = "rgba(255, 255, 255, 22)"
BORDER_STRONG = "rgba(255, 255, 255, 46)"
SPECULAR_RIM = "rgba(255, 255, 255, 38)"
SEPARATOR = "rgba(84, 84, 88, 130)"

FG_PRIMARY = "#F5F5F7"
FG_SECONDARY = "rgba(235, 235, 245, 174)"
FG_MUTED = "rgba(235, 235, 245, 104)"

ACCENT = "#0A84FF"
OK = "#30D158"
WARN = "#FF9F0A"
ERR = "#FF453A"

MONO_FAMILY = '"SF Mono", "Cascadia Mono", "Consolas", monospace'
UI_FONT_FAMILY = (
    '"SF Pro Text", "Segoe UI Variable Text", "Microsoft YaHei UI", '
    '"Yu Gothic UI", sans-serif'
)

# -------------------------------------------------------- subtitle canvas colors

SUB_DST_FINAL = QColor(255, 255, 255)
SUB_SRC_FINAL = QColor(224, 226, 232, 226)
SUB_DST_DRAFT = QColor(235, 235, 245, 198)
SUB_SRC_DRAFT = QColor(200, 204, 214, 178)
SUB_PENDING = QColor(174, 174, 178, 175)
SUB_SHADOW = QColor(0, 0, 0, 154)
SUB_OUTLINE = QColor(0, 0, 0, 198)
SUB_HINT = QColor(255, 159, 10)
SUB_LIVE_DOT = QColor(10, 132, 255)


def make_subtitle_font(pixel_size: int, bold: bool = False) -> QFont:
    font = QFont("Segoe UI Variable Display" if bold else "Segoe UI Variable Text")
    font.setFamilies([
        "SF Pro Display" if bold else "SF Pro Text",
        "Segoe UI Variable Display" if bold else "Segoe UI Variable Text",
        "Microsoft YaHei UI",
        "Yu Gothic UI",
    ])
    font.setPixelSize(pixel_size)
    font.setBold(bold)
    if bold:
        font.setLetterSpacing(QFont.PercentageSpacing, 101.0)
    font.setStyleStrategy(QFont.PreferAntialias)
    return font


def status_dot_style(color: str) -> str:
    return f"background:{color}; border-radius:4px; border:none;"


# ------------------------------------------------ SF-inspired monochrome icons

_ICON_CACHE: dict[tuple[str, str, int], QIcon] = {}


def make_symbol_icon(name: str, color: str = FG_PRIMARY, size: int = 14) -> QIcon:
    """Render crisp 2x HiDPI monochrome SF-inspired vector symbols."""
    key = (name, color, size)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)

    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    c = QColor(color)
    pen = QPen(c, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = float(size)
    m = s * 0.18

    if name == "pause":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        bar_w = s * 0.19
        bar_h = s * 0.56
        y = (s - bar_h) / 2.0
        p.drawRoundedRect(QRectF(s * 0.25, y, bar_w, bar_h), bar_w / 2.0, bar_w / 2.0)
        p.drawRoundedRect(QRectF(s * 0.56, y, bar_w, bar_h), bar_w / 2.0, bar_w / 2.0)
    elif name == "play":
        path = QPainterPath()
        path.moveTo(s * 0.30, s * 0.22)
        path.lineTo(s * 0.78, s * 0.50)
        path.lineTo(s * 0.30, s * 0.78)
        path.closeSubpath()
        p.setPen(QPen(c, 1.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(c)
        p.drawPath(path)
    elif name == "copy":
        p.drawRoundedRect(QRectF(s * 0.34, s * 0.30, s * 0.46, s * 0.52), 2.0, 2.0)
        back = QPainterPath()
        back.moveTo(s * 0.34, s * 0.66)
        back.lineTo(s * 0.24, s * 0.66)
        back.quadTo(s * 0.18, s * 0.66, s * 0.18, s * 0.58)
        back.lineTo(s * 0.18, s * 0.24)
        back.quadTo(s * 0.18, s * 0.18, s * 0.24, s * 0.18)
        back.lineTo(s * 0.56, s * 0.18)
        back.quadTo(s * 0.62, s * 0.18, s * 0.62, s * 0.24)
        back.lineTo(s * 0.62, s * 0.30)
        p.drawPath(back)
    elif name == "plus":
        cx = s / 2.0
        p.drawLine(QPointF(cx, s * 0.22), QPointF(cx, s * 0.78))
        p.drawLine(QPointF(s * 0.22, cx), QPointF(s * 0.78, cx))
    elif name in {"lock", "unlock"}:
        # Click-through cursor/lock metaphor: crisp padlock
        p.drawRoundedRect(QRectF(s * 0.23, s * 0.46, s * 0.54, s * 0.38), 2.2, 2.2)
        shackle = QPainterPath()
        if name == "lock":
            shackle.moveTo(s * 0.33, s * 0.46)
            shackle.lineTo(s * 0.33, s * 0.33)
            shackle.arcTo(QRectF(s * 0.33, s * 0.17, s * 0.34, s * 0.32), 180, -180)
            shackle.lineTo(s * 0.67, s * 0.46)
        else:
            shackle.moveTo(s * 0.33, s * 0.46)
            shackle.lineTo(s * 0.33, s * 0.31)
            shackle.arcTo(QRectF(s * 0.33, s * 0.16, s * 0.34, s * 0.30), 180, -145)
        p.drawPath(shackle)
    elif name == "gear":
        cx, cy = s / 2.0, s / 2.0
        r_in = s * 0.16
        r_mid = s * 0.31
        r_out = s * 0.41
        p.drawEllipse(QPointF(cx, cy), r_in, r_in)
        p.drawEllipse(QPointF(cx, cy), r_mid, r_mid)
        for i in range(6):
            ang = math.radians(i * 60)
            p.drawLine(
                QPointF(cx + math.cos(ang) * r_mid, cy + math.sin(ang) * r_mid),
                QPointF(cx + math.cos(ang) * r_out, cy + math.sin(ang) * r_out),
            )
    elif name == "qr":
        box = s * 0.27
        p.drawRoundedRect(QRectF(m, m, box, box), 1.4, 1.4)
        p.drawRoundedRect(QRectF(s - m - box, m, box, box), 1.4, 1.4)
        p.drawRoundedRect(QRectF(m, s - m - box, box, box), 1.4, 1.4)
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        dot = s * 0.12
        p.drawRoundedRect(QRectF(s * 0.56, s * 0.56, dot, dot), 1.0, 1.0)
        p.drawRoundedRect(QRectF(s * 0.72, s * 0.72, dot, dot), 1.0, 1.0)
        p.drawRoundedRect(QRectF(s * 0.72, s * 0.56, dot, dot), 1.0, 1.0)
    else:
        p.drawEllipse(QPointF(s / 2.0, s / 2.0), s * 0.25, s * 0.25)

    p.end()
    icon = QIcon(pm)
    _ICON_CACHE[key] = icon
    return icon


# -------------------------------------------------------- native Apple toggle


class AppleToggleSwitch(QPushButton):
    """Smooth iOS/macOS pill toggle switch drop-in compatible with QPushButton."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setCheckable(True)
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)
        self.toggled.connect(self._on_toggled)

    def _on_anim_val(self, val: Any) -> None:
        self._pos = float(val)
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._anim.stop()
            self._pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if self.signalsBlocked() or not self.isVisible():
            self._anim.stop()
            self._pos = 1.0 if checked else 0.0
            self.update()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self._anim.stop()
        self._pos = 1.0 if self.isChecked() else 0.0
        super().hideEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, 22)

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0

        # Track color interpolates smoothly from Apple dark fill to System Green
        t = self._pos
        off_c = QColor(120, 120, 128, 96)
        on_c = QColor(48, 209, 88, 255)
        track = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t),
            int(off_c.green() + (on_c.green() - off_c.green()) * t),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t),
            int(off_c.alpha() + (on_c.alpha() - off_c.alpha()) * t),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        # Crisp white thumb
        margin = 2.0
        knob = h - margin * 2.0
        x = margin + (w - knob - margin * 2.0) * t
        p.setPen(QPen(QColor(0, 0, 0, 48), 0.75))
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QRectF(x, margin, knob, knob))
        p.end()


# ------------------------------------------------------------------ QSS builders


def toast_qss() -> str:
    return (
        f"color:{FG_PRIMARY}; background:rgba(14, 14, 16, 242);"
        f"border:1px solid {SPECULAR_RIM}; border-radius:16px;"
        f"padding:8px 16px; font-size:12.5px; font-weight:500;"
        f"font-family:{UI_FONT_FAMILY};"
    )


def dock_qss() -> str:
    return f"""
QFrame#hoverDock {{
    background: rgba(14, 14, 16, 236);
    border: 1px solid {SPECULAR_RIM};
    border-radius: 16px;
}}
QFrame#hoverDock QPushButton {{
    background: transparent;
    color: {FG_PRIMARY};
    border: none;
    border-radius: 12px;
    padding: 0;
    min-width: 24px;
    max-width: 24px;
    min-height: 24px;
    max-height: 24px;
}}
QFrame#hoverDock QPushButton:hover {{
    background: {BG_HOVER};
}}
QFrame#hoverDock QPushButton:pressed {{
    background: {BG_ACTIVE};
}}
QFrame#hoverDock QPushButton:checked {{
    background: rgba(10, 132, 255, 220);
}}
QFrame#hoverDock QPushButton#dockModePill {{
    background: rgba(255, 255, 255, 16);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 24);
    border-radius: 11px;
    padding: 0 8px;
    min-width: 28px;
    max-width: 56px;
    min-height: 22px;
    max-height: 22px;
    font-family: {UI_FONT_FAMILY};
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.4px;
}}
QFrame#hoverDock QPushButton#dockModePill:hover {{
    background: rgba(10, 132, 255, 68);
    border-color: rgba(10, 132, 255, 160);
}}
QFrame#hoverDock QPushButton#dockModePill:disabled {{
    color: {FG_MUTED};
    background: rgba(255, 255, 255, 8);
}}
QFrame#hoverDock QFrame.dockSep {{
    background: rgba(255, 255, 255, 28);
    min-width: 1px;
    max-width: 1px;
    min-height: 12px;
    max-height: 12px;
    border: none;
}}
"""


def popover_qss() -> str:
    return f"""
QWidget#popover {{
    background: rgba(28, 28, 30, 246);
    border: 1px solid rgba(255, 255, 255, 42);
    border-radius: 16px;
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
    padding-left: 4px;
}}
QWidget#popover QLabel.monoValue {{
    color: {FG_PRIMARY};
    font-family: {MONO_FAMILY};
    font-size: 11.5px;
}}
QWidget#popover QLabel.statusTitle {{
    color: {FG_PRIMARY};
    font-size: 12.5px;
    font-weight: 600;
}}
QWidget#popover QLabel.rowLabel {{
    color: {FG_PRIMARY};
    font-size: 12.5px;
}}
QWidget#popover QFrame.groupCard {{
    background: rgba(255, 255, 255, 14);
    border: 1px solid rgba(255, 255, 255, 16);
    border-radius: 12px;
}}
QWidget#popover QFrame.rowDivider {{
    background: rgba(255, 255, 255, 14);
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QWidget#popover QPushButton {{
    background: rgba(255, 255, 255, 16);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 9px;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 500;
}}
QWidget#popover QPushButton:hover {{
    background: rgba(255, 255, 255, 28);
    border-color: rgba(255, 255, 255, 32);
}}
QWidget#popover QPushButton:pressed {{
    background: rgba(255, 255, 255, 40);
}}
QWidget#popover QPushButton:disabled {{
    color: {FG_MUTED};
    background: rgba(255, 255, 255, 7);
}}
QWidget#popover QPushButton:checked {{
    background: {ACCENT};
    border-color: rgba(255, 255, 255, 36);
    color: #FFFFFF;
}}
QWidget#popover QPushButton.heroTile {{
    background: rgba(255, 255, 255, 15);
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 12px;
    padding: 10px 12px;
    font-size: 12.5px;
    font-weight: 600;
    min-height: 22px;
}}
QWidget#popover QPushButton.heroTile:hover {{
    background: rgba(255, 255, 255, 26);
}}
QWidget#popover QPushButton.heroTile:checked {{
    background: {ACCENT};
    border-color: rgba(255, 255, 255, 42);
    color: #FFFFFF;
}}
QWidget#popover QPushButton#retryBtn {{
    background: rgba(255, 69, 58, 44);
    border-color: rgba(255, 69, 58, 130);
    color: #FFB4AE;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
}}
QWidget#popover QPushButton#retryBtn:hover {{
    background: rgba(255, 69, 58, 80);
}}
QWidget#popover QComboBox {{
    background: rgba(44, 44, 46, 220);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 8px;
    padding: 5px 10px;
    font-size: 12px;
}}
QWidget#popover QComboBox:hover {{
    border-color: rgba(255, 255, 255, 44);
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
    border-radius: 8px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
    outline: none;
    padding: 4px;
}}
QWidget#popover QSlider::groove:horizontal {{
    height: 6px;
    background: rgba(120, 120, 128, 86);
    border-radius: 3px;
}}
QWidget#popover QSlider::sub-page:horizontal {{
    height: 6px;
    background: {ACCENT};
    border-radius: 3px;
}}
QWidget#popover QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    margin: -5px 0;
    background: #FFFFFF;
    border: 1px solid rgba(0, 0, 0, 75);
    border-radius: 8px;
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
QLabel.sheetTitle {{
    color: {FG_PRIMARY};
    font-size: 16px;
    font-weight: 600;
}}
QLabel.sectionTitle {{
    color: {FG_MUTED};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.4px;
}}
QLabel#badge {{
    background: rgba(255, 255, 255, 16);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 10px;
    padding: 3px 9px;
    font-family: {MONO_FAMILY};
    font-size: 11px;
}}
QLabel#lintBar {{
    background: rgba(255, 159, 10, 22);
    color: {WARN};
    border: 1px solid rgba(255, 159, 10, 72);
    border-radius: 10px;
    padding: 7px 11px;
    font-size: 11.5px;
}}
QLabel#lintBar[ok="true"] {{
    background: rgba(48, 209, 88, 20);
    color: {OK};
    border-color: rgba(48, 209, 88, 62);
}}
QLabel#previewCard {{
    background: #141416;
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 11px;
    padding: 10px 12px;
    font-size: 12px;
}}
QLabel#urlPill {{
    background: #141416;
    color: {FG_SECONDARY};
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 10px;
    padding: 7px 12px;
    font-family: {MONO_FAMILY};
    font-size: 11.5px;
}}
QLineEdit, QPlainTextEdit {{
    background: #141416;
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 10px;
    padding: 7px 11px;
    font-size: 12.5px;
    selection-background-color: rgba(10, 132, 255, 120);
}}
QLineEdit#searchField {{
    border-radius: 14px;
    padding: 6px 13px;
}}
QLineEdit:focus, QPlainTextEdit:focus {{
    border-color: {ACCENT};
}}
QTableWidget {{
    background: #141416;
    alternate-background-color: #18181B;
    color: {FG_PRIMARY};
    gridline-color: transparent;
    border: 1px solid rgba(255, 255, 255, 18);
    border-radius: 12px;
    font-size: 12.5px;
    outline: none;
}}
QTableWidget::item {{
    padding: 7px 10px;
    border-bottom: 1px solid rgba(255, 255, 255, 10);
}}
QTableWidget::item:selected {{
    background: rgba(10, 132, 255, 62);
    color: #FFFFFF;
}}
QHeaderView::section {{
    background: #232326;
    color: {FG_SECONDARY};
    border: none;
    border-bottom: 1px solid rgba(255, 255, 255, 18);
    padding: 7px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}
QComboBox {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 22);
    border-radius: 9px;
    padding: 6px 11px;
    font-size: 12.5px;
}}
QComboBox:hover {{
    border-color: rgba(255, 255, 255, 44);
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {BG_ELEVATED};
    color: {FG_PRIMARY};
    border: 1px solid {BORDER_STRONG};
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
    outline: none;
}}
QPushButton {{
    background: rgba(255, 255, 255, 16);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 20);
    border-radius: 9px;
    padding: 6px 14px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton:hover {{
    background: rgba(255, 255, 255, 28);
    border-color: rgba(255, 255, 255, 34);
}}
QPushButton:pressed {{
    background: rgba(255, 255, 255, 42);
}}
QPushButton#primary {{
    background: {ACCENT};
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    font-weight: 600;
    padding: 7px 18px;
}}
QPushButton#primary:hover {{
    background: #2894FF;
}}
QPushButton#danger {{
    background: rgba(255, 69, 58, 28);
    color: #FFB4AE;
    border-color: rgba(255, 69, 58, 82);
}}
QPushButton#danger:hover {{
    background: rgba(255, 69, 58, 56);
    border-color: rgba(255, 69, 58, 145);
}}
QFrame#qrCard {{
    background: #FFFFFF;
    border-radius: 18px;
    padding: 12px;
}}
QPushButton.tokenChip {{
    background: rgba(255, 255, 255, 14);
    color: {FG_PRIMARY};
    border: 1px solid rgba(255, 255, 255, 22);
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 500;
}}
QPushButton.tokenChip:hover {{
    background: rgba(10, 132, 255, 52);
    border-color: rgba(10, 132, 255, 160);
    color: #FFFFFF;
}}
QPushButton.tokenChip:pressed {{
    background: rgba(10, 132, 255, 120);
}}
QLabel.chipHint {{
    color: {FG_MUTED};
    font-size: 11px;
}}
QPushButton#disclosureBtn {{
    background: transparent;
    color: {FG_SECONDARY};
    border: none;
    border-radius: 8px;
    padding: 4px 2px;
    font-size: 12px;
    font-weight: 500;
    text-align: left;
}}
QPushButton#disclosureBtn:hover {{
    color: {FG_PRIMARY};
}}
QFrame#undoBar {{
    background: rgba(10, 132, 255, 24);
    border: 1px solid rgba(10, 132, 255, 82);
    border-radius: 10px;
}}
QPushButton#undoAction {{
    background: rgba(10, 132, 255, 190);
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 3px 11px;
    font-size: 11.5px;
    font-weight: 600;
}}
QPushButton#undoAction:hover {{
    background: {ACCENT};
}}
"""
