"""Game HUD subtitle overlay.

The subtitle block is painted by hand: every glyph is stroked with a black
outline first and filled afterwards, so it stays readable on a white flash or
a saturated game frame even when the background box is at 0% opacity.

UI layout follows a two-tier reduction: a slim hover capsule with the five
high-frequency controls, and a settings popover for everything else. Toolbar
collapse is protected by an interaction lock + leave debounce so open combo
popups (separate top-level windows!) can never tear the toolbar away.
"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.ui.hotkeys import HotkeyManager, read_wm_hotkey
from app.ui.settings import UiState

log = logging.getLogger("livesub.overlay")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020

# Subtitle typography: source is secondary (dim, slightly cyan), the Chinese
# translation carries the main visual weight in high-contrast white.
SOURCE_COLOR = QColor(176, 196, 206)
TRANSLATION_COLOR = QColor(255, 255, 255)
PENDING_COLOR = QColor(150, 158, 166)
DRAFT_SRC_COLOR = QColor(168, 196, 204)   # 柔和淡青：草稿原文原地增长
DRAFT_DST_COLOR = QColor(196, 204, 210)   # 柔和浅灰：草稿译文
OUTLINE_COLOR = QColor(0, 0, 0, 240)
PADDING = 14
ENTRY_GAP = 14
LINE_LEADING = 3
RESIZE_MARGIN = 9

# Restrained chrome: charcoal capsule, hairline border.
CHROME_BG = "rgba(16, 18, 22, 224)"
CHROME_BORDER = "rgba(255, 255, 255, 26)"
FG = "#E7EAEE"
DIM = "#9AA3AC"

LEAVE_DEBOUNCE_MS = 350

HOTKEY_CLICK_THROUGH = 1
HOTKEY_PAUSE = 2
HOTKEY_VISIBLE = 3

STARTUP_HINT = "加载中..."
LOCATE_SEC = 2.0


def safe_geometry(x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """Clamp the restored window position into a visible screen region.

    Returns a validated ``(x, y)``. Anything off-screen, oversized or landing on
    a detached monitor is reset to bottom-center of the primary screen.
    """
    width = int(width)
    height = int(height)
    if width < 360 or height < 120 or width > 4096 or height > 2048:
        return _fallback_position(780, 200)
    x = int(x)
    y = int(y)
    from PySide6.QtGui import QGuiApplication

    screens = QGuiApplication.screens()
    if not screens:
        return _fallback_position(width, height)
    for screen in screens:
        geo = screen.availableGeometry()
        if (
            geo.x() <= x
            and geo.y() <= y
            and x + width <= geo.x() + geo.width()
            and y + height <= geo.y() + geo.height()
        ):
            return x, y
    return _fallback_position(width, height)


def _fallback_position(width: int, height: int) -> tuple[int, int]:
    from PySide6.QtGui import QGuiApplication

    screen = QGuiApplication.primaryScreen()
    if screen is None and QGuiApplication.screens():
        screen = QGuiApplication.screens()[0]
    if screen is None:
        return 100, 100
    geo = screen.availableGeometry()
    return geo.center().x() - width // 2, geo.bottom() - height - 80


def _wrapped(text: str, metrics: QFontMetrics, max_width: int) -> list[str]:
    """Greedy wrap that also breaks between CJK characters."""
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if current and metrics.horizontalAdvance(candidate) > max_width:
            lines.append(current.rstrip())
            current = char.lstrip()
        else:
            current = candidate
    if current.strip():
        lines.append(current.rstrip())
    return lines or [""]


class SubtitleCanvas(QWidget):
    """Renders the recent subtitle entries with a stroked outline."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._entries: list[dict[str, Any]] = []
        self._hint = ""
        self.font_size = 22
        self.src_font_ratio = 0.72
        self.display_mode = "bilingual"
        self.background_opacity = 0.35
        self.max_lines = 2

    # ------------------------------------------------------------------ data

    def set_entries(self, entries: list[dict[str, Any]]) -> None:
        self._entries = list(entries)[-self.max_lines :]
        self.update()

    def set_hint(self, text: str) -> None:
        if self._hint != text:
            self._hint = text
            self.update()

    def clear_entries(self) -> None:
        self._entries = []
        self.update()

    def content_height(self) -> int:
        """Exact painted height of current entries + hint (no empty slack)."""
        src_font, dst_font = self._fonts()
        src_metrics = QFontMetrics(src_font)
        dst_metrics = QFontMetrics(dst_font)
        max_width = max(120, self.width() - PADDING * 2)
        height = PADDING * 2
        if self._hint:
            lines = _wrapped(self._hint, src_metrics, max_width)
            height += len(lines) * (src_metrics.height() + LINE_LEADING) + ENTRY_GAP
        for entry in self._entries:
            if self.display_mode != "source":
                text = entry.get("translation") or "…"
                lines = _wrapped(text, dst_metrics, max_width)
                height += len(lines) * (dst_metrics.height() + LINE_LEADING) + 2
            if self.display_mode != "translation":
                source = entry.get("source", "")
                if source:
                    lines = _wrapped(source, src_metrics, max_width)
                    height += len(lines) * (src_metrics.height() + LINE_LEADING)
            height += ENTRY_GAP
        return height

    # --------------------------------------------------------------- metrics

    def _fonts(self) -> tuple[QFont, QFont]:
        src = QFont("Microsoft YaHei UI")
        src.setPixelSize(max(10, round(self.font_size * self.src_font_ratio)))
        dst = QFont("Microsoft YaHei UI")
        dst.setPixelSize(max(12, self.font_size))
        dst.setBold(True)
        return src, dst

    def sizeHint(self) -> Any:
        src_font, dst_font = self._fonts()
        src_metrics = QFontMetrics(src_font)
        dst_metrics = QFontMetrics(dst_font)
        width = max(320, self.width())
        height = PADDING * 2
        for entry in self._entries:
            if self.display_mode != "translation":
                lines = _wrapped(entry.get("source", ""), src_metrics, width - PADDING * 2)
                height += len(lines) * (src_metrics.height() + LINE_LEADING)
            if self.display_mode != "source":
                lines = _wrapped(
                    entry.get("translation") or "…", dst_metrics, width - PADDING * 2
                )
                height += len(lines) * (dst_metrics.height() + LINE_LEADING)
            height += ENTRY_GAP
        return self._size(width, height)

    def _size(self, width: int, height: int) -> Any:
        from PySide6.QtCore import QSize

        return QSize(width, height)

    # ----------------------------------------------------------------- paint

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        rect = self.rect()
        if self.background_opacity > 0.001:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(9, 10, 12, int(255 * self.background_opacity)))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 10, 10)

        src_font, dst_font = self._fonts()
        src_metrics = QFontMetrics(src_font)
        dst_metrics = QFontMetrics(dst_font)
        max_width = max(120, rect.width() - PADDING * 2)

        y = rect.bottom() - PADDING
        if self._hint:
            y -= self._draw_text(
                painter, self._hint, rect.left() + PADDING, y,
                src_font, QColor(217, 164, 65), max_width, align_center=True, rect=rect,
            ) + ENTRY_GAP

        for entry in reversed(self._entries):
            draft = bool(entry.get("is_draft"))
            if self.display_mode != "source":
                text = entry.get("translation") or "…"
                if entry.get("translation"):
                    color = DRAFT_DST_COLOR if draft else TRANSLATION_COLOR
                else:
                    color = PENDING_COLOR
                y -= self._draw_text(
                    painter, text, rect.left() + PADDING, y,
                    dst_font, color, max_width, align_center=True, rect=rect,
                )
                # breathing room between the translation and its source line
                y -= 2
            if self.display_mode != "translation":
                source = entry.get("source", "")
                if source:
                    y -= self._draw_text(
                        painter, source, rect.left() + PADDING, y,
                        src_font, DRAFT_SRC_COLOR if draft else SOURCE_COLOR,
                        max_width, align_center=True, rect=rect,
                    )
            y -= ENTRY_GAP

    def _draw_text(
        self,
        painter: QPainter,
        text: str,
        x: int,
        bottom: int,
        font: QFont,
        color: QColor,
        max_width: int,
        align_center: bool = False,
        rect: QRect | None = None,
    ) -> int:
        metrics = QFontMetrics(font)
        lines = _wrapped(text, metrics, max_width)
        y = bottom
        for line in reversed(lines):
            baseline = y - metrics.descent()
            offset = 0
            if align_center and rect is not None:
                offset = max(0, (max_width - metrics.horizontalAdvance(line)) // 2)

            path = QPainterPath()
            path.addText(x + offset, baseline, font, line)

            stroke = QPen(OUTLINE_COLOR, max(2.0, font.pixelSize() / 9.0))
            stroke.setJoinStyle(Qt.RoundJoin)
            painter.setPen(stroke)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawPath(path)

            y -= metrics.height() + LINE_LEADING
        return bottom - y


class Toast(QWidget):
    """Short lived status line shown above the HUD, always click-through."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._label = QLabel("", self)
        self._label.setAlignment(Qt.AlignCenter)
        self._label.setStyleSheet(
            f"color:{FG}; background:rgba(16,18,22,235);"
            f"border:1px solid {CHROME_BORDER}; border-radius:8px;"
            "padding:8px 14px; font-size:13px;"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_text(self, text: str, above: QWidget, msec: int = 1500) -> None:
        self._label.setText(text)
        self._label.adjustSize()
        self.adjustSize()
        geo = above.geometry()
        self.move(
            geo.center().x() - self.width() // 2,
            max(0, geo.top() - self.height() - 8),
        )
        self.show()
        self._apply_click_through()
        self._timer.start(msec)

    def _apply_click_through(self) -> None:
        hwnd = int(self.winId())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT)


_CHROME_QSS = f"""
QWidget#capsule, QWidget#popover {{
    background: {CHROME_BG};
    border: 1px solid {CHROME_BORDER};
    border-radius: 9px;
}}
QWidget#capsule QLabel, QWidget#popover QLabel {{
    background: transparent; border: none; color: {DIM}; font-size: 12px;
}}
QPushButton {{
    background: rgba(255,255,255,10); color: {FG};
    border: 1px solid rgba(255,255,255,18); border-radius: 6px;
    padding: 3px 10px; font-size: 12px;
}}
QPushButton:hover {{ background: rgba(255,255,255,20); }}
QPushButton:pressed {{ background: rgba(255,255,255,28); }}
QPushButton:disabled {{ color: #6E7680; background: rgba(255,255,255,6); }}
QPushButton:checked {{ background: rgba(255,255,255,26); border-color: rgba(255,255,255,46); }}
QComboBox {{
    background: rgba(255,255,255,10); color: {FG};
    border: 1px solid rgba(255,255,255,18); border-radius: 6px;
    padding: 3px 8px; font-size: 12px;
}}
QComboBox:hover {{ background: rgba(255,255,255,20); }}
QComboBox:disabled {{ color: #6E7680; }}
QComboBox::drop-down {{ border: none; width: 16px; }}
QComboBox QAbstractItemView {{
    background: #16181D; color: {FG};
    border: 1px solid rgba(255,255,255,26);
    selection-background-color: rgba(255,255,255,26);
    selection-color: #FFFFFF; outline: none; padding: 2px;
}}
QSlider::groove:horizontal {{
    height: 3px; background: rgba(255,255,255,26); border-radius: 1px;
}}
QSlider::handle:horizontal {{
    width: 12px; margin: -5px 0; background: #C7CDD4; border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{ background: #FFFFFF; }}
"""


class _Combo(QComboBox):
    """QComboBox that reports popup closure so the owner can re-check hover.

    The popup is a separate top-level window: while it is open the overlay
    receives a leaveEvent even though the user is actively choosing an item.
    """

    def __init__(self, owner: "SubtitleOverlay", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._owner = owner

    def hidePopup(self) -> None:
        super().hidePopup()
        # Layer 3: after the popup closes, re-evaluate (debounced) whether the
        # cursor is really gone before collapsing the toolbar.
        self._owner._schedule_hover_check()


class SettingsPopover(QFrame):
    """Low-frequency controls, opened from the capsule's settings button."""

    def __init__(self, overlay: "SubtitleOverlay") -> None:
        super().__init__(overlay, Qt.Popup)
        self.setObjectName("popover")
        self.setStyleSheet(_CHROME_QSS)
        self._overlay = overlay

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        # Closing the popover re-arms the debounced hover check so the capsule
        # collapses only when the cursor has really left.
        self._overlay._schedule_hover_check()


class SubtitleOverlay(QWidget):
    """Frameless, always-on-top, translucent subtitle window."""

    pair_requested = Signal()
    closed = Signal()

    def __init__(
        self,
        state: UiState,
        modes: list[tuple[str, str]],
        presets: list[tuple[str, str]],
        devices: list[str],
        controller: Any,
    ) -> None:
        super().__init__(None)
        self.state = state
        self.controller = controller
        self.setWindowTitle("LiveSub-Hub HUD")
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._entries: list[dict[str, Any]] = []
        self._status: dict[str, Any] = {}
        self._hover = False
        self._click_through = False
        self._drag_offset: QPoint | None = None
        self._resize_mode: str | None = None
        self._resize_origin = QPoint()
        self._resize_geom = QRect()
        self._last_activity = time.time()
        self._ready = False
        self._locate_until = 0.0
        self._paused = False
        self._switching = False
        self._qr_dialog: Any = None
        self._editor_dialog: Any = None
        self._partial_revs: dict[Any, int] = {}

        self.canvas = SubtitleCanvas(self)
        self.popover = SettingsPopover(self)
        self._build_popover(modes, presets, devices)
        self.toast = Toast()

        # YouTube-CC minimal: no capsule bar. A single tiny ⚙ floats at the
        # top-right on hover; every control lives in the settings popover.
        self.settings_button = QPushButton("⚙", self)
        self.settings_button.setObjectName("gear")
        self.settings_button.setFixedSize(24, 24)
        self.settings_button.setToolTip("设置")
        self.settings_button.setStyleSheet(
            "QPushButton#gear{background:rgba(16,18,22,160);color:#C7CDD4;"
            "border:1px solid rgba(255,255,255,26);border-radius:12px;"
            "font-size:13px;padding:0;}"
            "QPushButton#gear:hover{background:rgba(30,34,40,220);color:#fff;}"
        )
        self.settings_button.clicked.connect(self._toggle_popover)
        self.settings_button.hide()
        # compatibility alias: older tests/tray code referenced the toolbar
        self.toolbar = self.settings_button

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas, 1)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(500)
        self._fade.setEasingCurve(QEasingCurve.InOutQuad)
        self._fade.finished.connect(self._on_fade_finished)

        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(500)
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start()

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._save_geometry)

        # Layer 2: leave debounce — a leaveEvent only *schedules* a collapse.
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(LEAVE_DEBOUNCE_MS)
        self._leave_timer.timeout.connect(self._collapse_if_idle)

        self.hotkeys = HotkeyManager(int(self.winId()))
        self._apply_state()
        self._register_hotkeys()

        # Show a visible boot state immediately: the window is painted before
        # the engines finish loading, so the user never stares at nothing.
        self.setWindowOpacity(1.0)
        self.canvas.set_hint(STARTUP_HINT)
        self.wake()

    # ------------------------------------------------------------------ setup

    def _build_popover(self, modes: list[tuple[str, str]],
                       presets: list[tuple[str, str]], devices: list[str]) -> None:
        """All controls live here (YouTube-CC minimal: single ⚙ entry)."""
        grid = QGridLayout(self.popover)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.pause_button = QPushButton("暂停监听", self.popover)
        self.pause_button.clicked.connect(self._toggle_pause)
        grid.addWidget(self.pause_button, 0, 0, 1, 2)

        self.click_button = QPushButton("鼠标穿透", self.popover)
        self.click_button.setCheckable(True)
        self.click_button.clicked.connect(self.toggle_click_through)
        grid.addWidget(self.click_button, 0, 2, 1, 2)

        grid.addWidget(QLabel("模型", self.popover), 1, 0)
        self.mode_combo = _Combo(self, self.popover)
        for key, label in modes:
            self.mode_combo.addItem(label, key)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        grid.addWidget(self.mode_combo, 1, 1, 1, 3)

        grid.addWidget(QLabel("预设", self.popover), 2, 0)
        self.preset_combo = _Combo(self, self.popover)
        for key, label in presets:
            self.preset_combo.addItem(label, key)
        self.preset_combo.currentIndexChanged.connect(self._preset_changed)
        grid.addWidget(self.preset_combo, 2, 1, 1, 2)
        self.edit_terms_button = QPushButton("编辑术语", self.popover)
        self.edit_terms_button.clicked.connect(self._open_preset_editor)
        grid.addWidget(self.edit_terms_button, 2, 3)

        grid.addWidget(QLabel("显示", self.popover), 3, 0)
        self.display_combo = _Combo(self, self.popover)
        for key, label in (("bilingual", "双语"), ("source", "仅原文"), ("translation", "仅译文")):
            self.display_combo.addItem(label, key)
        self.display_combo.currentIndexChanged.connect(self._display_changed)
        grid.addWidget(self.display_combo, 3, 1)

        grid.addWidget(QLabel("行数", self.popover), 3, 2)
        self.lines_combo = _Combo(self, self.popover)
        for count in (1, 2, 3):
            self.lines_combo.addItem(f"{count} 条", count)
        self.lines_combo.currentIndexChanged.connect(self._lines_changed)
        grid.addWidget(self.lines_combo, 3, 3)

        grid.addWidget(QLabel("底框", self.popover), 4, 0)
        self.opacity_slider = QSlider(Qt.Horizontal, self.popover)
        self.opacity_slider.setRange(0, 85)
        self.opacity_slider.setFixedWidth(150)
        self.opacity_slider.valueChanged.connect(self._opacity_changed)
        grid.addWidget(self.opacity_slider, 4, 1)

        grid.addWidget(QLabel("字号", self.popover), 4, 2)
        self.font_slider = QSlider(Qt.Horizontal, self.popover)
        self.font_slider.setRange(14, 40)
        self.font_slider.setFixedWidth(150)
        self.font_slider.valueChanged.connect(self._font_changed)
        grid.addWidget(self.font_slider, 4, 3)

        grid.addWidget(QLabel("VAD", self.popover), 5, 0)
        self.vad_slider = QSlider(Qt.Horizontal, self.popover)
        self.vad_slider.setRange(20, 90)
        self.vad_slider.setFixedWidth(150)
        self.vad_slider.valueChanged.connect(self._vad_changed)
        grid.addWidget(self.vad_slider, 5, 1)

        self.streaming_check = QPushButton("流式出字", self.popover)
        self.streaming_check.setCheckable(True)
        self.streaming_check.setChecked(bool(self.state.get("streaming_enabled", True)))
        self.streaming_check.clicked.connect(self._streaming_toggled)
        grid.addWidget(self.streaming_check, 5, 2, 1, 2)

        grid.addWidget(QLabel("设备", self.popover), 6, 0)
        self.device_combo = _Combo(self, self.popover)
        self.device_combo.addItem("默认内录设备", "")
        for name in devices:
            self.device_combo.addItem(name, name)
        self.device_combo.currentIndexChanged.connect(self._device_changed)
        grid.addWidget(self.device_combo, 6, 1, 1, 3)

        self.pair_button = QPushButton("手机配对二维码", self.popover)
        self.pair_button.clicked.connect(self._open_pair)
        grid.addWidget(self.pair_button, 7, 0, 1, 4)

        self.popover.adjustSize()

    def _toggle_popover(self) -> None:
        if self.popover.isVisible():
            self.popover.hide()
            self._schedule_hover_check()
            return
        self.popover.adjustSize()
        # Anchor below the gear, clamped to the current screen.
        anchor = self.mapToGlobal(QPoint(self.width(), 28))
        screen = self.screen().availableGeometry()
        x = min(max(screen.left(), anchor.x() - self.popover.width()),
                screen.right() - self.popover.width())
        y = anchor.y() + 4
        if y + self.popover.height() > screen.bottom():
            y = max(screen.top(), self.mapToGlobal(QPoint(0, 0)).y() - self.popover.height() - 4)
        self.popover.move(x, y)
        self.popover.show()
        self.wake()

    def _open_pair(self) -> None:
        self.popover.hide()
        self.pair_requested.emit()

    def _open_preset_editor(self) -> None:
        from app.ui.preset_dialog import PresetEditorDialog

        current = self.preset_combo.currentData() or ""
        dialog = PresetEditorDialog(self.controller.ctx.presets, current, self)
        self._editor_dialog = dialog
        dialog.saved.connect(self._on_preset_saved)
        dialog.deleted.connect(self._on_preset_deleted)
        try:
            dialog.exec()
        finally:
            self._editor_dialog = None
            self._schedule_hover_check()

    def _refresh_preset_combo(self, select: str = "") -> None:
        presets = self.controller.ctx.presets
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        for item in presets.list():
            self.preset_combo.addItem(item["label"] or item["name"], item["name"])
        idx = self.preset_combo.findData(select)
        if idx < 0 and self.preset_combo.count():
            idx = 0
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.blockSignals(False)

    def _on_preset_saved(self, name: str) -> None:
        self._refresh_preset_combo(name)
        self.controller.set_preset(name)
        self.toast.show_text("术语已保存并生效", self)

    def _on_preset_deleted(self, name: str) -> None:
        # 若删的是正在使用的预设，回退到模式默认/列表首个
        self._refresh_preset_combo()
        pipeline = getattr(self.controller.ctx, "pipeline", None)
        if pipeline is not None and pipeline.preset_name == name:
            fallback = self.preset_combo.currentData() or ""
            if fallback:
                self.controller.set_preset(fallback)
        self.toast.show_text(f"预设 {name} 已删除", self)

    def _streaming_toggled(self) -> None:
        enabled = self.streaming_check.isChecked()
        if hasattr(self.controller, "set_streaming"):
            self.controller.set_streaming(enabled)
        else:
            pipeline = getattr(self.controller.ctx, "pipeline", None)
            if pipeline is not None:
                pipeline.set_streaming_enabled(enabled)
        self.state.set("streaming_enabled", enabled)

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self.settings_button.move(self.width() - 30, 6)
        # 宽度变化（手动拉宽）→ 换行数变化 → 高度重新贴合
        if getattr(self, "_resize_mode", None) in ("right", "corner"):
            QTimer.singleShot(0, self._fit_height)

    def track_qr_dialog(self, dialog: Any) -> None:
        """Main wires the modal pairing dialog here so the interaction lock
        knows about it (and never fades while pairing)."""
        self._qr_dialog = dialog

    def _apply_state(self) -> None:
        width = int(self.state.get("width", 780))
        height = int(self.state.get("height", 200))
        x = self.state.get("x", None)
        y = self.state.get("y", None)
        if x is None or y is None:
            screen = self.screen().availableGeometry()
            x = screen.center().x() - width // 2
            y = screen.bottom() - height - 120
        x, y = safe_geometry(x, y, width, height)
        self.setGeometry(int(x), int(y), width, height)
        # 初始即贴合内容（底边锚定），消除短句上方的大片空白
        QTimer.singleShot(0, self._fit_height)

        self.canvas.font_size = int(self.state.get("font_size", 22))
        self.canvas.src_font_ratio = float(self.state.get("src_font_ratio", 0.72))
        self.canvas.background_opacity = float(self.state.get("background_opacity", 0.35))
        self.canvas.max_lines = int(self.state.get("max_lines", 2))
        self.canvas.display_mode = str(self.state.get("display_mode", "bilingual"))

        self.display_combo.blockSignals(True)
        self.display_combo.setCurrentIndex(
            max(0, self.display_combo.findData(self.canvas.display_mode))
        )
        self.display_combo.blockSignals(False)

        self.lines_combo.blockSignals(True)
        self.lines_combo.setCurrentIndex(
            max(0, self.lines_combo.findData(self.canvas.max_lines))
        )
        self.lines_combo.blockSignals(False)

        self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(int(round(self.canvas.background_opacity * 100)))
        self.opacity_slider.blockSignals(False)

        self.font_slider.blockSignals(True)
        self.font_slider.setValue(self.canvas.font_size)
        self.font_slider.blockSignals(False)

        self.vad_slider.blockSignals(True)
        self.vad_slider.setValue(55)
        self.vad_slider.blockSignals(False)

        device = str(self.state.get("audio_device", ""))
        index = self.device_combo.findData(device)
        self.device_combo.blockSignals(True)
        self.device_combo.setCurrentIndex(max(0, index))
        self.device_combo.blockSignals(False)

    def _register_hotkeys(self) -> None:
        config = self.controller.ctx.config.ui.get("hotkeys", {}) or {}
        combos = {
            HOTKEY_CLICK_THROUGH: config.get("click_through", "Ctrl+Alt+T"),
            HOTKEY_PAUSE: config.get("pause", "Ctrl+Alt+P"),
            HOTKEY_VISIBLE: config.get("toggle_visible", "Ctrl+Alt+H"),
        }
        self.hotkey_failures: list[str] = []
        for hotkey_id, combo in combos.items():
            if not self.hotkeys.register(hotkey_id, combo):
                self.hotkey_failures.append(combo)

    # ------------------------------------------------------------- native msg

    def nativeEvent(self, eventType: Any, message: Any) -> Any:
        if eventType == b"windows_generic_MSG":
            hotkey_id = read_wm_hotkey(message)
            if hotkey_id is not None:
                self._handle_hotkey(hotkey_id)
                return True, 0
        return super().nativeEvent(eventType, message)

    def _handle_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_CLICK_THROUGH:
            self.toggle_click_through()
        elif hotkey_id == HOTKEY_PAUSE:
            self._toggle_pause()
        elif hotkey_id == HOTKEY_VISIBLE:
            self.toggle_visible()

    # ----------------------------------------------------------------- events

    def add_subtitle(self, payload: dict[str, Any]) -> None:
        uid = payload.get("id")
        # final for an existing draft row: lock it in place (white, no draft)
        for entry in self._entries:
            if entry["id"] == uid:
                entry["source"] = payload.get("source", "")
                entry["is_draft"] = False
                entry["rev"] = 1 << 30
                break
        else:
            self._entries.append(
                {
                    "id": uid,
                    "source": payload.get("source", ""),
                    "translation": "",
                    "is_draft": False,
                    "rev": 1 << 30,
                }
            )
        self._entries = self._entries[-10:]
        self._partial_revs.pop(uid, None)
        self.canvas.set_hint("")  # 首条字幕到来立即清空加载提示
        self.canvas.set_entries(self._entries)
        self.wake()

    def upsert_partial(self, payload: dict[str, Any]) -> None:
        uid = payload.get("id")
        rev = int(payload.get("rev", 0))
        for entry in self._entries:
            if entry["id"] == uid:
                if entry.get("rev", 0) >= rev:
                    return  # 滞后草稿丢弃
                entry["source"] = payload.get("text", "")
                entry["rev"] = rev
                entry["is_draft"] = not entry.get("final", False)
                break
        else:
            self._entries.append(
                {
                    "id": uid,
                    "source": payload.get("text", ""),
                    "translation": "",
                    "is_draft": True,
                    "rev": rev,
                }
            )
            self._entries = self._entries[-10:]
        self.canvas.set_hint("")
        self.canvas.set_entries(self._entries)
        self.wake()

    def fill_partial_translation(self, payload: dict[str, Any]) -> None:
        uid = payload.get("id")
        rev = int(payload.get("rev", 0))
        for entry in self._entries:
            if entry["id"] == uid:
                if entry.get("dst_rev", 0) >= rev or not entry.get("is_draft", False):
                    return
                entry["translation"] = payload.get("translation", "")
                entry["dst_rev"] = rev
                break
        self.canvas.set_entries(self._entries)
        self.wake()

    def add_translation(self, payload: dict[str, Any]) -> None:
        for entry in self._entries:
            if entry["id"] == payload.get("id"):
                entry["translation"] = payload.get("translation", "")
                entry["dst_rev"] = 1 << 30
                break
        self.canvas.set_entries(self._entries)
        self.wake()

    def clear_subtitles(self) -> None:
        self._entries = []
        self._partial_revs.clear()
        self.canvas.clear_entries()
        self.wake()

    def apply_status(self, status: dict[str, Any]) -> None:
        self._status = status
        self._switching = status.get("asr_state") == "switching"
        self._paused = bool((status.get("pipeline") or {}).get("paused"))

        self.mode_combo.blockSignals(True)
        index = self.mode_combo.findData(status.get("asr_mode"))
        if index >= 0:
            self.mode_combo.setCurrentIndex(index)
        self.mode_combo.setEnabled(not self._switching)
        self.mode_combo.blockSignals(False)

        pipeline = status.get("pipeline") or {}
        if pipeline.get("preset"):
            self.preset_combo.blockSignals(True)
            index = self.preset_combo.findData(pipeline["preset"])
            if index >= 0:
                self.preset_combo.setCurrentIndex(index)
            self.preset_combo.blockSignals(False)

        if isinstance(pipeline.get("vad_threshold"), (int, float)):
            self.vad_slider.blockSignals(True)
            self.vad_slider.setValue(int(round(pipeline["vad_threshold"] * 100)))
            self.vad_slider.blockSignals(False)

        if "streaming_enabled" in pipeline:
            self.streaming_check.blockSignals(True)
            self.streaming_check.setChecked(bool(pipeline["streaming_enabled"]))
            self.streaming_check.blockSignals(False)

        self.pause_button.setText("恢复监听" if self._paused else "暂停监听")
        self.click_button.setText("退出穿透" if self._click_through else "鼠标穿透")

        # 唯一允许的画布小字：引擎加载期间一行「加载中...」；
        # 就绪/出错/暂停等一律不画（错误细节收进 ⚙ 面板 tooltip）。
        asr_state = status.get("asr_state")
        if asr_state in {"starting", "stopped"} or self._switching or not status.get("mt_ready"):
            self.canvas.set_hint(STARTUP_HINT)
        else:
            self.canvas.set_hint("")
        if asr_state == "error":
            self.mode_combo.setToolTip(
                f"识别模型异常：{status.get('asr_error', '')} · 选择当前模型可重试"
            )
        else:
            self.mode_combo.setToolTip("")

        ready = asr_state == "ready" and status.get("mt_ready")
        self._ready = bool(ready)
        if not ready:
            self.wake()

    def force_locate(self) -> None:
        """Flash the locator frame so a lost/invisible overlay can be found."""
        self._locate_until = time.time() + LOCATE_SEC
        if self._fade.state() == QPropertyAnimation.Running:
            self._fade.stop()
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self.canvas.update()
        self.update()

    def reset_position(self) -> None:
        """Move the overlay to the center of the primary screen."""
        width = max(360, self.width())
        height = max(120, self.height())
        x, y = _fallback_position(width, height)
        self.move(x, y)
        self.state.data["x"] = x
        self.state.data["y"] = y
        self.state.data["width"] = width
        self.state.data["height"] = height
        self.state.data["min_height"] = 0  # 重置同时恢复全自动高度贴合
        self.state.save()
        self.force_locate()
        self.toast.show_text("悬浮窗已重置到屏幕中央", self)

    # ---------------------------------------------------- interaction locking

    def _combos(self) -> list[QComboBox]:
        return [
            self.mode_combo,
            self.preset_combo,
            self.display_combo,
            self.lines_combo,
            self.device_combo,
        ]

    def _sliders(self) -> list[QSlider]:
        return [self.opacity_slider, self.font_slider, self.vad_slider]

    def _cursor_in_interaction_area(self) -> bool:
        pos = QCursor.pos()
        if self.frameGeometry().contains(pos):
            return True
        if self.popover.isVisible() and self.popover.frameGeometry().contains(pos):
            return True
        popup = QApplication.activePopupWidget()
        if popup is not None and popup.frameGeometry().contains(pos):
            return True
        for combo in self._combos():
            view = combo.view()
            if view is not None and view.isVisible():
                # combo popup container is a top-level frame around the view
                window = view.window()
                if window is not None and window.frameGeometry().contains(pos):
                    return True
        return False

    def _cursor_physically_inside(self) -> bool:
        """Ask Windows directly — immune to synthetic QCursor.setPos drift in
        headless self-tests where the OS cursor may sit elsewhere."""
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            pos = QPoint(pt.x, pt.y)
            if self.frameGeometry().contains(pos):
                return True
            if self.popover.isVisible() and self.popover.frameGeometry().contains(pos):
                return True
            popup = QApplication.activePopupWidget()
            if popup is not None and popup.frameGeometry().contains(pos):
                return True
        return False

    def is_interacting(self) -> bool:
        """Layer 1: absolute lock — never collapse the toolbar or fade while
        any popup / popover / slider drag / modal dialog is active, or the
        cursor is still inside the overlay or an open popup."""
        if QApplication.activePopupWidget() is not None:
            return True
        for combo in self._combos():
            view = combo.view()
            if view is not None and view.isVisible():
                return True
        if self.popover.isVisible():
            return True
        if self._qr_dialog is not None and self._qr_dialog.isVisible():
            return True
        if self._editor_dialog is not None and self._editor_dialog.isVisible():
            return True
        for slider in self._sliders():
            if slider.isSliderDown():
                return True
        if self._drag_offset is not None or self._resize_mode is not None:
            return True
        return self._cursor_in_interaction_area() or self._cursor_physically_inside()

    def _schedule_hover_check(self) -> None:
        """(Re)start the leave debounce after a leave / popup close."""
        timer = getattr(self, "_leave_timer", None)
        if timer is not None:
            timer.start(LEAVE_DEBOUNCE_MS)

    def _collapse_if_idle(self) -> None:
        """Debounce fired: re-verify interaction state before collapsing."""
        if self._click_through:
            self._hover = False
            self.settings_button.hide()
            self.update()
            return
        if self.is_interacting():
            # still busy (popup open, cursor inside…): keep watching
            self._schedule_hover_check()
            return
        self._hover = False
        self.settings_button.hide()
        self.update()

    # ------------------------------------------------------------- behaviour

    def wake(self) -> None:
        self._last_activity = time.time()
        if self._fade.state() == QPropertyAnimation.Running:
            self._fade.stop()
        self.setWindowOpacity(1.0)
        self._fit_height()
        self.canvas.update()

    def _check_idle(self) -> None:
        if not self.state.get("idle_fade_enabled", True):
            return
        # P1-9 (kept behaviour per fix spec): click-through + idle fade stays
        # enabled for game anti-occlusion; recovery is guaranteed by wake() on
        # hotkey toggle / tray locate, which also lights the locator frame.
        if self._hover or self._fade.state() == QPropertyAnimation.Running:
            return
        if self.is_interacting():
            self._last_activity = time.time()
            return
        now = time.time()
        if now < self._locate_until:
            self._last_activity = now
            return
        idle_sec = float(self.controller.ctx.config.ui.get("idle_fade_sec", 8))
        if now - self._last_activity < idle_sec:
            return
        if self.windowOpacity() > 0.01:
            self._fade.setStartValue(self.windowOpacity())
            self._fade.setEndValue(0.0)
            self._fade.start()

    def _on_fade_finished(self) -> None:
        if self._fade.endValue() == 0.0:
            self.setWindowOpacity(0.0)

    def toggle_visible(self) -> None:
        if self.isVisible() and self.windowOpacity() > 0.01:
            self.popover.hide()
            self.hide()
            self.state.set("visible", False)
        else:
            self.state.set("visible", True)
            self.force_locate()

    @property
    def click_through(self) -> bool:
        return self._click_through

    def toggle_pause(self) -> None:
        self.controller.set_paused(not self._paused)

    def toggle_click_through(self) -> None:
        self.set_click_through(not self._click_through, announce=True)

    def set_click_through(self, enabled: bool, announce: bool = False) -> None:
        self._click_through = enabled
        hwnd = int(self.winId())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if enabled:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)

        self.click_button.setChecked(enabled)
        self.click_button.setText("退出穿透" if enabled else "鼠标穿透")
        self.state.set("click_through", enabled)
        if enabled:
            self.popover.hide()
            self.settings_button.hide()
            self._hover = False
            self._leave_timer.stop()
            self.update()
        if announce:
            self.toast.show_text(
                "已开启鼠标穿透 — 按 Ctrl+Alt+T 取消（淡出后可用托盘「显示/置顶」找回）"
                if enabled
                else "已关闭鼠标穿透",
                self,
            )
        self.wake()
        if not enabled:
            # P1-9: leaving click-through must instantly light the locator
            # frame even when the window had fully faded out.
            self._locate_until = time.time() + LOCATE_SEC
            self.canvas.update()
            self.update()

    # -------------------------------------------------------------- ui hooks

    def _toggle_pause(self) -> None:
        self.toggle_pause()

    def _mode_changed(self, _index: int) -> None:
        if self._switching:
            return
        mode = self.mode_combo.currentData()
        if not mode:
            return
        # P1-2: in ERROR state the current mode must be re-selectable so the
        # user can retry a failed engine start without switching away and back.
        retry = self._status.get("asr_state") == "error"
        if retry or mode != self._status.get("asr_mode"):
            self.controller.switch_mode(mode)

    def _preset_changed(self, _index: int) -> None:
        name = self.preset_combo.currentData()
        if name:
            self.controller.set_preset(name)

    def _display_changed(self, _index: int) -> None:
        mode = str(self.display_combo.currentData())
        self.canvas.display_mode = mode
        self.state.set("display_mode", mode)
        self._fit_height()
        self.canvas.update()

    def _lines_changed(self, _index: int) -> None:
        count = int(self.lines_combo.currentData())
        self.canvas.max_lines = count
        self.state.set("max_lines", count)
        self.canvas.set_entries(self._entries)
        self._fit_height()

    def _vad_changed(self, value: int) -> None:
        self.controller.set_vad(value / 100.0)

    def _opacity_changed(self, value: int) -> None:
        self.canvas.background_opacity = value / 100.0
        self.state.set("background_opacity", value / 100.0)
        self.canvas.update()

    def _font_changed(self, value: int) -> None:
        self.canvas.font_size = int(value)
        self.state.set("font_size", int(value))
        self._fit_height()
        self.canvas.update()

    def _device_changed(self, _index: int) -> None:
        name = str(self.device_combo.currentData() or "")
        self.state.set("audio_device", name)
        self.controller.set_device(name)

    # -------------------------------------------------------------- mouse

    def enterEvent(self, event: Any) -> None:
        if self._click_through:
            return
        self._leave_timer.stop()
        self._hover = True
        self.settings_button.move(self.width() - 30, 6)
        self.settings_button.show()
        self.settings_button.raise_()
        self.wake()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:
        # Layer 2: never collapse instantly — a combo popup is a separate
        # top-level window and moving onto it fires leaveEvent here.
        self._schedule_hover_check()
        super().leaveEvent(event)

    def _edge_mode(self, pos: QPoint) -> str | None:
        right = self.width() - pos.x() <= RESIZE_MARGIN
        bottom = self.height() - pos.y() <= RESIZE_MARGIN
        if right and bottom:
            return "corner"
        if right:
            return "right"
        if bottom:
            return "bottom"
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            return
        pos = event.position().toPoint()
        self._resize_mode = self._edge_mode(pos)
        self._resize_origin = event.globalPosition().toPoint()
        self._resize_geom = self.geometry()
        if self._resize_mode is None:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        if self._resize_mode is None and self._drag_offset is None:
            mode = self._edge_mode(pos)
            if mode == "corner":
                self.setCursor(Qt.SizeFDiagCursor)
            elif mode == "right":
                self.setCursor(Qt.SizeHorCursor)
            elif mode == "bottom":
                self.setCursor(Qt.SizeVerCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return

        delta = event.globalPosition().toPoint() - self._resize_origin
        if self._resize_mode:
            geom = QRect(self._resize_geom)
            if self._resize_mode in {"right", "corner"}:
                geom.setWidth(max(360, self._resize_geom.width() + delta.x()))
            if self._resize_mode in {"bottom", "corner"}:
                # 下限 48：允许拉回内容高度以下以恢复全自动贴合
                geom.setHeight(max(48, self._resize_geom.height() + delta.y()))
            self.setGeometry(geom)
        elif self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        # 手动拉伸持久化：宽度始终记住；纵向拉伸记为高度下限 min_height，
        # 自适应只在该下限之上收缩。拉回到旧下限以下 = 用户想恢复全自动。
        if self._resize_mode in {"bottom", "corner"}:
            old_floor = int(self.state.get("min_height", 0))
            content = self.canvas.content_height()
            if old_floor and self.height() < old_floor - 4:
                self.state.set("min_height", 0)  # 主动缩小 → 恢复自动贴合
            elif self.height() > max(content, old_floor) + 4:
                self.state.set("min_height", self.height())  # 拉高 → 记新下限
        self._drag_offset = None
        self._resize_mode = None
        self._save_timer.start()
        QTimer.singleShot(0, self._fit_height)

    def _fit_height(self) -> None:
        """Shrink/grow the window to hug the subtitles (bottom edge anchored).

        The canvas paints bottom-up; a fixed tall window wastes the space
        above short lines. Keep the user's width & bottom position, adjust
        height to the exact content height — but never below the user's
        manually stretched height (min_height). Empty minimum is 48px so the
        ⚙/drag area survives.
        """
        if self._resize_mode is not None or self._drag_offset is not None:
            return  # never fight an in-progress manual drag/resize
        floor = max(48, int(self.state.get("min_height", 0)))
        target = max(floor, self.canvas.content_height())
        if abs(self.height() - target) <= 2:
            return
        geom = self.geometry()
        bottom = geom.bottom()
        # clamp to screen: grow upward, but never past the top edge
        screen = self.screen().availableGeometry()
        new_y = max(screen.top(), bottom - target + 1)
        self.setGeometry(geom.x(), new_y, geom.width(), bottom - new_y + 1)

    def _save_geometry(self) -> None:
        geom = self.geometry()
        self.state.data["x"] = geom.x()
        self.state.data["y"] = geom.y()
        self.state.data["width"] = geom.width()
        # height is auto-fit now; persist only the user-chosen width/anchor
        self.state.data["height"] = geom.height()
        self.state.save()

    # ------------------------------------------------------------- lifecycle

    def paintEvent(self, _event: Any) -> None:
        # YouTube-CC minimal: no hover border. Only a 2s hairline dashed frame
        # when the user asks to locate the window (tray reset / show).
        if time.time() >= self._locate_until:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor(199, 205, 212, 160), 1, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)

    def closeEvent(self, event: Any) -> None:
        self._save_geometry()
        self.hotkeys.unregister_all()
        self.popover.hide()
        self.toast.hide()
        event.accept()
        self.closed.emit()

    def shutdown(self) -> None:
        self.hotkeys.unregister_all()
        self.popover.hide()
        self.popover.close()
        self.toast.close()
        self._save_geometry()