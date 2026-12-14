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
import math
import re
import time
from collections import OrderedDict
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QCursor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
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
from app.ui.theme import (
    ERR,
    OK,
    SUB_DST_DRAFT,
    SUB_DST_FINAL,
    SUB_HINT,
    SUB_LIVE_DOT,
    SUB_OUTLINE,
    SUB_PENDING,
    SUB_SHADOW,
    SUB_SRC_DRAFT,
    SUB_SRC_FINAL,
    WARN,
    AppleToggleSwitch,
    dock_qss,
    make_subtitle_font,
    make_symbol_icon,
    popover_qss,
    status_dot_style,
    toast_qss,
)

log = logging.getLogger("livesub.overlay")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020

SOURCE_COLOR = SUB_SRC_FINAL
TRANSLATION_COLOR = SUB_DST_FINAL
PENDING_COLOR = SUB_PENDING
DRAFT_SRC_COLOR = SUB_SRC_DRAFT
DRAFT_DST_COLOR = SUB_DST_DRAFT
OUTLINE_COLOR = SUB_OUTLINE
PADDING = 16
ENTRY_GAP = 16
LINE_LEADING = 4
RESIZE_MARGIN = 9

LEAVE_DEBOUNCE_MS = 350

HOTKEY_CLICK_THROUGH = 1
HOTKEY_PAUSE = 2
HOTKEY_VISIBLE = 3

STARTUP_HINT = "准备中…"
LOCATE_SEC = 2.0

_WRAP_TOKEN_RE = re.compile(r"[A-Za-z0-9_'-]+|\s+|.")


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
    """Word-aware wrap for Latin tokens, char-level wrap for CJK."""
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for token in _WRAP_TOKEN_RE.findall(text):
        candidate = current + token
        if current and metrics.horizontalAdvance(candidate) > max_width:
            if current.strip():
                lines.append(current.rstrip())
            token = token.lstrip()
            if not token:
                current = ""
                continue
            if metrics.horizontalAdvance(token) > max_width:
                # Single word longer than the whole line: split by character
                piece = ""
                for ch in token:
                    if piece and metrics.horizontalAdvance(piece + ch) > max_width:
                        lines.append(piece)
                        piece = ch
                    else:
                        piece += ch
                current = piece
            else:
                current = token
        else:
            current = candidate
    if current.strip():
        lines.append(current.rstrip())
    return lines or [""]


class SubtitleCanvas(QWidget):
    """Renders recent subtitle entries with dual-layer shadow, outline & HiDPI cache."""

    _LINE_CACHE_MAX = 32
    _ENTER_ANIM_SEC = 0.18
    _TR_FADE_SEC = 0.18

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

        self._line_cache: OrderedDict[tuple[Any, ...], tuple[QPixmap, int, int]] = OrderedDict()
        self._anim: dict[Any, dict[str, Any]] = {}
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_anim)

    # ------------------------------------------------------------------ data

    def set_entries(self, entries: list[dict[str, Any]]) -> None:
        self._entries = list(entries)[-self.max_lines :]
        now = time.monotonic()
        active_ids = set()
        need_anim = False
        for entry in self._entries:
            uid = entry.get("id")
            active_ids.add(uid)
            has_tr = bool(entry.get("translation"))
            if entry.get("is_draft"):
                need_anim = True
            anim = self._anim.get(uid)
            if anim is None:
                self._anim[uid] = {
                    "enter_t": now,
                    "had_tr": has_tr,
                    "tr_t": 0.0,  # entries born with translation stay crisp immediately
                }
                need_anim = True
            else:
                if has_tr and not anim["had_tr"]:
                    anim["had_tr"] = True
                    anim["tr_t"] = now
                    need_anim = True
                elif (now - anim["enter_t"]) < self._ENTER_ANIM_SEC or (
                    anim["tr_t"] > 0.0 and (now - anim["tr_t"]) < self._TR_FADE_SEC
                ):
                    need_anim = True
        for stale_id in [k for k in self._anim if k not in active_ids]:
            self._anim.pop(stale_id, None)
        if need_anim and not self._anim_timer.isActive():
            self._anim_timer.start()
        self.update()

    def _tick_anim(self) -> None:
        now = time.monotonic()
        still_running = any(bool(e.get("is_draft")) for e in self._entries)
        if not still_running:
            for anim in self._anim.values():
                if (now - anim["enter_t"]) < self._ENTER_ANIM_SEC:
                    still_running = True
                    break
                if anim["tr_t"] > 0.0 and (now - anim["tr_t"]) < self._TR_FADE_SEC:
                    still_running = True
                    break
        if not still_running:
            self._anim_timer.stop()
        self.update()

    def set_hint(self, text: str) -> None:
        if self._hint != text:
            self._hint = text
            self.update()

    def clear_entries(self) -> None:
        self._entries = []
        self._anim.clear()
        self._anim_timer.stop()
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
        src = make_subtitle_font(max(10, round(self.font_size * self.src_font_ratio)), bold=False)
        dst = make_subtitle_font(max(12, self.font_size), bold=True)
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
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = self.rect()
        if self.background_opacity > 0.001:
            alpha = int(255 * self.background_opacity)
            # Concentric dark glass plate: neutral dark fill + outer edge + inner specular rim
            painter.setBrush(QColor(16, 16, 18, alpha))
            outer_edge = min(95, int(130 * self.background_opacity))
            painter.setPen(QPen(QColor(0, 0, 0, outer_edge), 1))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 16, 16)

            rim_alpha = min(40, int(62 * self.background_opacity))
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, rim_alpha), 1))
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 15, 15)

        src_font, dst_font = self._fonts()
        src_metrics = QFontMetrics(src_font)
        dst_metrics = QFontMetrics(dst_font)
        max_width = max(120, rect.width() - PADDING * 2)

        y = rect.bottom() - PADDING
        if self._hint:
            y -= self._draw_text(
                painter, self._hint, rect.left() + PADDING, y,
                src_font, SUB_HINT, max_width, align_center=True, rect=rect,
            ) + ENTRY_GAP

        now = time.monotonic()
        for rev_idx, entry in enumerate(reversed(self._entries)):
            draft = bool(entry.get("is_draft"))
            anim = self._anim.get(entry.get("id"))
            # Apple Live Captions focus hierarchy: newest sentence leads at 1.0,
            # earlier context softly recedes to 0.72 so eyes lock effortlessly.
            entry_focus = 1.0 if rev_idx == 0 else 0.72
            dy = 0
            tr_alpha = 1.0
            if anim is not None:
                ep = min(1.0, max(0.0, (now - anim["enter_t"]) / self._ENTER_ANIM_SEC))
                if ep < 1.0:
                    eased = 1.0 - (1.0 - ep) ** 5
                    dy = int(round((1.0 - eased) * 5.0))
                if anim["tr_t"] > 0.0:
                    tp = min(1.0, max(0.0, (now - anim["tr_t"]) / self._TR_FADE_SEC))
                    if tp < 1.0:
                        eased_t = 1.0 - (1.0 - tp) ** 2
                        tr_alpha = 0.45 + 0.55 * eased_t

            if self.display_mode != "source":
                text = entry.get("translation") or "…"
                if entry.get("translation"):
                    color = DRAFT_DST_COLOR if draft else TRANSLATION_COLOR
                else:
                    color = PENDING_COLOR
                y -= self._draw_text(
                    painter, text, rect.left() + PADDING, y + dy,
                    dst_font, color, max_width, align_center=True, rect=rect,
                    opacity=entry_focus * tr_alpha,
                )
                # breathing room between the translation and its source line
                y -= 2
            if self.display_mode != "translation":
                source = entry.get("source", "")
                if source:
                    src_h = self._draw_text(
                        painter, source, rect.left() + PADDING, y + dy,
                        src_font, DRAFT_SRC_COLOR if draft else SOURCE_COLOR,
                        max_width, align_center=True, rect=rect,
                        opacity=entry_focus,
                    )
                    if draft:
                        # Subtle Apple-blue breathing live indicator dot beside active draft
                        first_line = _wrapped(source, src_metrics, max_width)[0]
                        lw = src_metrics.horizontalAdvance(first_line)
                        dot_x = max(
                            rect.left() + 8.0,
                            rect.left() + PADDING + (max_width - lw) / 2.0 - 11.0,
                        )
                        dot_y = (y + dy) - src_h + src_metrics.height() / 2.0
                        pulse = 0.42 + 0.56 * (0.5 + 0.5 * math.sin(now * 5.2))
                        dot_color = QColor(
                            SUB_LIVE_DOT.red(),
                            SUB_LIVE_DOT.green(),
                            SUB_LIVE_DOT.blue(),
                            int(255 * pulse * entry_focus),
                        )
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(dot_color)
                        painter.drawEllipse(QPointF(dot_x, dot_y), 2.5, 2.5)
                    y -= src_h
            y -= ENTRY_GAP

    def _render_line_pixmap(
        self, line: str, font: QFont, metrics: QFontMetrics, color: QColor
    ) -> tuple[QPixmap, int, int]:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        key = (line, font.pixelSize(), font.bold(), color.rgba(), round(dpr, 2))
        cached = self._line_cache.get(key)
        if cached is not None:
            self._line_cache.move_to_end(key)
            return cached

        pad_x = 5
        pad_y = 4
        logical_w = max(8, metrics.horizontalAdvance(line) + pad_x * 2)
        logical_h = max(8, metrics.height() + pad_y * 2)
        pixmap = QPixmap(int(math.ceil(logical_w * dpr)), int(math.ceil(logical_h * dpr)))
        pixmap.fill(Qt.transparent)
        pixmap.setDevicePixelRatio(dpr)

        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        pix_baseline = pad_y + metrics.ascent()

        # Pass 1: soft drop shadow
        shadow_path = QPainterPath()
        shadow_path.addText(pad_x, pix_baseline + 1.5, font, line)
        shadow_pen = QPen(SUB_SHADOW, max(1.8, font.pixelSize() / 10.0))
        shadow_pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(shadow_pen)
        p.setBrush(SUB_SHADOW)
        p.drawPath(shadow_path)

        # Pass 2: crisp outline + Pass 3: foreground fill
        path = QPainterPath()
        path.addText(pad_x, pix_baseline, font, line)
        stroke = QPen(OUTLINE_COLOR, max(1.6, font.pixelSize() / 11.0))
        stroke.setJoinStyle(Qt.RoundJoin)
        p.setPen(stroke)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawPath(path)
        p.end()

        entry = (pixmap, pad_x, pix_baseline)
        self._line_cache[key] = entry
        while len(self._line_cache) > self._LINE_CACHE_MAX:
            self._line_cache.popitem(last=False)
        return entry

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
        opacity: float = 1.0,
    ) -> int:
        metrics = QFontMetrics(font)
        lines = _wrapped(text, metrics, max_width)
        y = bottom
        prev_opacity = painter.opacity()
        if opacity < 0.999:
            painter.setOpacity(prev_opacity * opacity)
        for line in reversed(lines):
            baseline = y - metrics.descent()
            offset = 0
            if align_center and rect is not None:
                offset = max(0, (max_width - metrics.horizontalAdvance(line)) // 2)

            pixmap, pad_x, pix_baseline = self._render_line_pixmap(line, font, metrics, color)
            painter.drawPixmap(int(x + offset - pad_x), int(baseline - pix_baseline), pixmap)

            y -= metrics.height() + LINE_LEADING
        if opacity < 0.999:
            painter.setOpacity(prev_opacity)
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
        self._label.setStyleSheet(toast_qss())
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._label)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(140)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)

    def show_text(self, text: str, above: QWidget, msec: int = 1500) -> None:
        self._label.setText(text)
        self._label.adjustSize()
        self.adjustSize()
        geo = above.geometry()
        self.move(
            geo.center().x() - self.width() // 2,
            max(0, geo.top() - self.height() - 10),
        )
        self._fade.stop()
        self.setWindowOpacity(0.0)
        self.show()
        self._apply_click_through()
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._timer.start(msec)

    def _apply_click_through(self) -> None:
        hwnd = int(self.winId())
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_TRANSPARENT)


_CHROME_QSS = popover_qss()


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
        self.setWindowTitle("声映 Sona")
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
        self._snap_guides: list[tuple[str, int]] = []
        self._last_activity = time.time()
        self._ready = False
        self._locate_until = 0.0
        self._paused = False
        self._switching = False
        self._qr_dialog: Any = None
        self._editor_dialog: Any = None
        self._quick_term_dialog: Any = None
        self._partial_revs: dict[Any, int] = {}
        self._last_ready_mode: str = ""
        self._was_switching: bool = False
        self._last_error_sig: str = ""

        self.canvas = SubtitleCanvas(self)
        self.popover = SettingsPopover(self)
        self._build_popover(modes, presets, devices)
        self.toast = Toast()

        # Dynamic Island hover capsule: 100% invisible when idle; on hover a
        # monochrome SF-inspired vector icon pill floats effortlessly top-right.
        self.hover_dock = QFrame(self)
        self.hover_dock.setObjectName("hoverDock")
        self.hover_dock.setStyleSheet(dock_qss())
        dock_layout = QHBoxLayout(self.hover_dock)
        dock_layout.setContentsMargins(9, 4, 6, 4)
        dock_layout.setSpacing(4)

        self.dock_status_dot = QLabel("", self.hover_dock)
        self.dock_status_dot.setObjectName("dockStatusDot")
        self.dock_status_dot.setFixedSize(8, 8)
        self.dock_status_dot.setStyleSheet(status_dot_style(WARN))
        dock_layout.addWidget(self.dock_status_dot)

        self.dock_mode_btn = QPushButton(
            self._mode_short_label(modes[0][0] if modes else ""), self.hover_dock
        )
        self.dock_mode_btn.setObjectName("dockModePill")
        self.dock_mode_btn.setToolTip("点击切换听译语言")
        self.dock_mode_btn.clicked.connect(self._cycle_mode)
        dock_layout.addWidget(self.dock_mode_btn)

        sep1 = QFrame(self.hover_dock)
        sep1.setProperty("class", "dockSep")
        dock_layout.addWidget(sep1)

        icon_sz = QSize(14, 14)
        self.dock_pause_btn = QPushButton("", self.hover_dock)
        self.dock_pause_btn.setIcon(make_symbol_icon("pause"))
        self.dock_pause_btn.setIconSize(icon_sz)
        self.dock_pause_btn.setToolTip("暂停/继续识别 (Ctrl+Alt+P)")
        self.dock_pause_btn.clicked.connect(self._toggle_pause)
        dock_layout.addWidget(self.dock_pause_btn)

        self.dock_copy_btn = QPushButton("", self.hover_dock)
        self.dock_copy_btn.setIcon(make_symbol_icon("copy"))
        self.dock_copy_btn.setIconSize(icon_sz)
        self.dock_copy_btn.setToolTip("复制当前字幕")
        self.dock_copy_btn.clicked.connect(self._copy_latest_subtitle)
        dock_layout.addWidget(self.dock_copy_btn)

        self.dock_term_btn = QPushButton("", self.hover_dock)
        self.dock_term_btn.setIcon(make_symbol_icon("plus"))
        self.dock_term_btn.setIconSize(icon_sz)
        self.dock_term_btn.setToolTip("快速添加词条")
        self.dock_term_btn.clicked.connect(self._open_quick_term)
        dock_layout.addWidget(self.dock_term_btn)

        self.dock_lock_btn = QPushButton("", self.hover_dock)
        self.dock_lock_btn.setCheckable(True)
        self.dock_lock_btn.setIcon(make_symbol_icon("unlock"))
        self.dock_lock_btn.setIconSize(icon_sz)
        self.dock_lock_btn.setToolTip("锁定浮窗，开启点击穿透 (Ctrl+Alt+T)")
        self.dock_lock_btn.clicked.connect(self.toggle_click_through)
        dock_layout.addWidget(self.dock_lock_btn)

        sep2 = QFrame(self.hover_dock)
        sep2.setProperty("class", "dockSep")
        dock_layout.addWidget(sep2)

        self.settings_button = QPushButton("", self.hover_dock)
        self.settings_button.setObjectName("gear")
        self.settings_button.setFixedSize(24, 24)
        self.settings_button.setIcon(make_symbol_icon("gear"))
        self.settings_button.setIconSize(icon_sz)
        self.settings_button.setToolTip("控制中心")
        self.settings_button.clicked.connect(self._toggle_popover)
        dock_layout.addWidget(self.settings_button)

        self._dock_opacity = QGraphicsOpacityEffect(self.hover_dock)
        self._dock_opacity.setOpacity(1.0)
        self.hover_dock.setGraphicsEffect(self._dock_opacity)
        self._dock_fade = QPropertyAnimation(self._dock_opacity, b"opacity", self)
        self._dock_fade.setDuration(140)
        self._dock_fade.setEasingCurve(QEasingCurve.OutCubic)

        self.hover_dock.adjustSize()
        self.hover_dock.hide()
        # compatibility alias: older tests/tray code referenced the toolbar
        self.toolbar = self.hover_dock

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
        """macOS Control Center style popover with grouped inset cards & iOS toggle."""
        self.popover.setMinimumWidth(358)
        root = QVBoxLayout(self.popover)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # Header: semantic status dot + summary + tabular latency + retry pill
        status_row = QHBoxLayout()
        status_row.setContentsMargins(2, 0, 2, 2)
        status_row.setSpacing(8)
        self.status_dot = QLabel("", self.popover)
        self.status_dot.setFixedSize(8, 8)
        self.status_dot.setStyleSheet(status_dot_style(WARN))
        status_row.addWidget(self.status_dot)

        self.status_title = QLabel("准备中…", self.popover)
        self.status_title.setProperty("class", "statusTitle")
        status_row.addWidget(self.status_title, 1)

        self.latency_label = QLabel("", self.popover)
        self.latency_label.setProperty("class", "monoValue")
        status_row.addWidget(self.latency_label)

        self.retry_button = QPushButton("重试", self.popover)
        self.retry_button.setObjectName("retryBtn")
        self.retry_button.hide()
        self.retry_button.clicked.connect(self._retry_engine)
        status_row.addWidget(self.retry_button)
        root.addLayout(status_row)

        # Control Center 2-tile hero actions
        hero_row = QHBoxLayout()
        hero_row.setSpacing(9)
        self.pause_button = QPushButton("暂停识别", self.popover)
        self.pause_button.setProperty("class", "heroTile")
        self.pause_button.setIcon(make_symbol_icon("pause"))
        self.pause_button.setIconSize(QSize(14, 14))
        self.pause_button.clicked.connect(self._toggle_pause)
        hero_row.addWidget(self.pause_button, 1)

        self.click_button = QPushButton("锁定浮窗", self.popover)
        self.click_button.setProperty("class", "heroTile")
        self.click_button.setCheckable(True)
        self.click_button.setIcon(make_symbol_icon("unlock"))
        self.click_button.setIconSize(QSize(14, 14))
        self.click_button.setToolTip("锁定时点击穿透浮窗，不干扰游戏或视频操作")
        self.click_button.clicked.connect(self.toggle_click_through)
        hero_row.addWidget(self.click_button, 1)
        root.addLayout(hero_row)

        # Group Card 1: Language & Lexicon
        sec1 = QLabel("听译与词库", self.popover)
        sec1.setProperty("class", "sectionTitle")
        root.addWidget(sec1)

        card1 = QFrame(self.popover)
        card1.setProperty("class", "groupCard")
        c1_lay = QVBoxLayout(card1)
        c1_lay.setContentsMargins(12, 10, 12, 10)
        c1_lay.setSpacing(9)

        g1 = QGridLayout()
        g1.setHorizontalSpacing(8)
        g1.setVerticalSpacing(8)
        g1.addWidget(QLabel("语言", card1), 0, 0)
        self.mode_combo = _Combo(self, card1)
        for key, label in modes:
            self.mode_combo.addItem(label, key)
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        g1.addWidget(self.mode_combo, 0, 1, 1, 2)

        g1.addWidget(QLabel("场景", card1), 1, 0)
        self.preset_combo = _Combo(self, card1)
        for key, label in presets:
            self.preset_combo.addItem(label, key)
        self.preset_combo.currentIndexChanged.connect(self._preset_changed)
        g1.addWidget(self.preset_combo, 1, 1)
        self.edit_terms_button = QPushButton("管理词库", card1)
        self.edit_terms_button.clicked.connect(self._open_preset_editor)
        g1.addWidget(self.edit_terms_button, 1, 2)
        c1_lay.addLayout(g1)

        c1_div = QFrame(card1)
        c1_div.setProperty("class", "rowDivider")
        c1_lay.addWidget(c1_div)

        stream_row = QHBoxLayout()
        stream_row.setContentsMargins(0, 1, 0, 0)
        stream_lbl = QLabel("边说边译", card1)
        stream_lbl.setProperty("class", "rowLabel")
        stream_lbl.setToolTip("开启后说话过程中实时预览草稿，停顿后定稿")
        stream_row.addWidget(stream_lbl, 1)
        self.streaming_check = AppleToggleSwitch(card1)
        self.streaming_check.setChecked(bool(self.state.get("streaming_enabled", True)))
        self.streaming_check.clicked.connect(self._streaming_toggled)
        stream_row.addWidget(self.streaming_check)
        c1_lay.addLayout(stream_row)
        root.addWidget(card1)

        # Group Card 2: Subtitle Appearance
        sec2 = QLabel("字幕外观", self.popover)
        sec2.setProperty("class", "sectionTitle")
        root.addWidget(sec2)

        card2 = QFrame(self.popover)
        card2.setProperty("class", "groupCard")
        c2_lay = QVBoxLayout(card2)
        c2_lay.setContentsMargins(12, 10, 12, 10)
        c2_lay.setSpacing(9)

        top2 = QHBoxLayout()
        top2.setSpacing(8)
        top2.addWidget(QLabel("显示", card2))
        self.display_combo = _Combo(self, card2)
        for key, label in (("bilingual", "双语"), ("source", "仅原文"), ("translation", "仅译文")):
            self.display_combo.addItem(label, key)
        self.display_combo.currentIndexChanged.connect(self._display_changed)
        top2.addWidget(self.display_combo, 1)

        top2.addWidget(QLabel("条数", card2))
        self.lines_combo = _Combo(self, card2)
        for count in (1, 2, 3):
            self.lines_combo.addItem(f"{count} 条", count)
        self.lines_combo.currentIndexChanged.connect(self._lines_changed)
        top2.addWidget(self.lines_combo, 1)
        c2_lay.addLayout(top2)

        c2_div = QFrame(card2)
        c2_div.setProperty("class", "rowDivider")
        c2_lay.addWidget(c2_div)

        g2 = QGridLayout()
        g2.setHorizontalSpacing(10)
        g2.setVerticalSpacing(9)
        g2.addWidget(QLabel("透度", card2), 0, 0)
        self.opacity_slider = QSlider(Qt.Horizontal, card2)
        self.opacity_slider.setRange(0, 85)
        self.opacity_slider.setToolTip("字幕背景透度（0% 为纯浮空描边）")
        self.opacity_slider.valueChanged.connect(self._opacity_changed)
        g2.addWidget(self.opacity_slider, 0, 1)
        self.opacity_value_label = QLabel("35%", card2)
        self.opacity_value_label.setProperty("class", "monoValue")
        self.opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.opacity_value_label.setFixedWidth(40)
        g2.addWidget(self.opacity_value_label, 0, 2)

        g2.addWidget(QLabel("字号", card2), 1, 0)
        self.font_slider = QSlider(Qt.Horizontal, card2)
        self.font_slider.setRange(14, 40)
        self.font_slider.valueChanged.connect(self._font_changed)
        g2.addWidget(self.font_slider, 1, 1)
        self.font_value_label = QLabel("22px", card2)
        self.font_value_label.setProperty("class", "monoValue")
        self.font_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.font_value_label.setFixedWidth(40)
        g2.addWidget(self.font_value_label, 1, 2)

        vad_lbl = QLabel("灵敏度", card2)
        vad_lbl.setToolTip("收音灵敏度：调低更易捕捉轻声，调高更抗环境噪音")
        g2.addWidget(vad_lbl, 2, 0)
        self.vad_slider = QSlider(Qt.Horizontal, card2)
        self.vad_slider.setRange(20, 90)
        self.vad_slider.setToolTip("收音灵敏度：调低更易捕捉轻声，调高更抗环境噪音")
        self.vad_slider.valueChanged.connect(self._vad_changed)
        g2.addWidget(self.vad_slider, 2, 1)
        self.vad_value_label = QLabel("0.55", card2)
        self.vad_value_label.setProperty("class", "monoValue")
        self.vad_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.vad_value_label.setFixedWidth(40)
        g2.addWidget(self.vad_value_label, 2, 2)
        c2_lay.addLayout(g2)
        root.addWidget(card2)

        # Group Card 3: Audio & Companion
        sec3 = QLabel("声音与副屏", self.popover)
        sec3.setProperty("class", "sectionTitle")
        root.addWidget(sec3)

        card3 = QFrame(self.popover)
        card3.setProperty("class", "groupCard")
        c3_lay = QVBoxLayout(card3)
        c3_lay.setContentsMargins(12, 10, 12, 10)
        c3_lay.setSpacing(8)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(8)
        dev_row.addWidget(QLabel("音源", card3))
        self.device_combo = _Combo(self, card3)
        self.device_combo.addItem("跟随系统声音", "")
        for name in devices:
            self.device_combo.addItem(name, name)
        self.device_combo.currentIndexChanged.connect(self._device_changed)
        dev_row.addWidget(self.device_combo, 1)
        c3_lay.addLayout(dev_row)

        self.pair_button = QPushButton("连接副屏", card3)
        self.pair_button.setIcon(make_symbol_icon("qr"))
        self.pair_button.setIconSize(QSize(14, 14))
        self.pair_button.clicked.connect(self._open_pair)
        c3_lay.addWidget(self.pair_button)
        root.addWidget(card3)

        self.popover.adjustSize()

    @staticmethod
    def _mode_short_label(mode_key: str) -> str:
        mapping = {"jp": "JP", "en": "EN", "mix": "MIX"}
        key = str(mode_key or "").strip().lower()
        return mapping.get(key, key.upper()[:4] or "MIX")

    def _cycle_mode(self) -> None:
        if self._switching:
            return
        count = self.mode_combo.count()
        if count <= 0:
            return
        if self._status.get("asr_state") == "error":
            self._retry_engine()
            return
        if count == 1:
            return
        cur = self.mode_combo.currentIndex()
        nxt = (cur + 1) % count
        mode = self.mode_combo.itemData(nxt)
        if mode:
            self.controller.switch_mode(mode)

    def _retry_engine(self) -> None:
        mode = self.mode_combo.currentData() or self._status.get("asr_mode")
        if mode:
            self.controller.switch_mode(mode)

    def _toggle_popover(self, anchor_pos: Any = None) -> None:
        if self.popover.isVisible() and not isinstance(anchor_pos, QPoint):
            self.popover.hide()
            self._schedule_hover_check()
            return
        self.popover.adjustSize()
        screen = self.screen().availableGeometry()
        if isinstance(anchor_pos, QPoint):
            x = min(max(screen.left() + 8, anchor_pos.x() - self.popover.width() // 2),
                    screen.right() - self.popover.width() - 8)
            y = anchor_pos.y() + 8
            if y + self.popover.height() > screen.bottom() - 8:
                y = max(screen.top() + 8, anchor_pos.y() - self.popover.height() - 8)
        else:
            # Anchor below the gear, clamped to the current screen.
            anchor = self.mapToGlobal(QPoint(self.width(), 28))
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

    def _copy_latest_subtitle(self) -> None:
        if not self._entries:
            self.toast.show_text("当前暂无可复制的字幕", self, 1400)
            return
        last = self._entries[-1]
        parts = [p for p in (last.get("source", "").strip(), last.get("translation", "").strip()) if p]
        if not parts:
            self.toast.show_text("当前暂无可复制的字幕", self, 1400)
            return
        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setText("\n".join(parts))
        self.toast.show_text("已复制当前字幕", self, 1400)

    def _open_quick_term(self) -> None:
        presets = getattr(self.controller.ctx, "presets", None)
        if presets is None:
            self.toast.show_text("当前环境暂不支持管理词库", self, 1600)
            return
        from app.ui.preset_dialog import QuickTermDialog

        current = self.preset_combo.currentData() or (presets.names()[0] if presets.names() else "")
        if not current:
            self.toast.show_text("暂无可用的词库场景", self, 1600)
            return
        last = self._entries[-1] if self._entries else {}
        dialog = QuickTermDialog(
            presets,
            current,
            latest_source=str(last.get("source", "")),
            latest_translation=str(last.get("translation", "")),
            parent=self,
        )
        self._quick_term_dialog = dialog
        dialog.saved.connect(self._on_preset_saved)
        try:
            dialog.exec()
        finally:
            self._quick_term_dialog = None
            self._schedule_hover_check()

    def _position_dock(self) -> None:
        self.hover_dock.adjustSize()
        x = max(6, self.width() - self.hover_dock.width() - 8)
        self.hover_dock.move(x, 6)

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
        self.toast.show_text("词条已保存并立即生效", self)

    def _on_preset_deleted(self, name: str) -> None:
        # 若删的是正在使用的预设，回退到模式默认/列表首个
        self._refresh_preset_combo()
        pipeline = getattr(self.controller.ctx, "pipeline", None)
        if pipeline is not None and pipeline.preset_name == name:
            fallback = self.preset_combo.currentData() or ""
            if fallback:
                self.controller.set_preset(fallback)
        self.toast.show_text(f"场景词库「{name}」已移除", self)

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
        self._position_dock()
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
        op_pct = int(round(self.canvas.background_opacity * 100))
        self.opacity_slider.setValue(op_pct)
        self.opacity_slider.blockSignals(False)
        self.opacity_value_label.setText(f"{op_pct}%")

        self.font_slider.blockSignals(True)
        self.font_slider.setValue(self.canvas.font_size)
        self.font_slider.blockSignals(False)
        self.font_value_label.setText(f"{self.canvas.font_size}px")

        self.vad_slider.blockSignals(True)
        self.vad_slider.setValue(55)
        self.vad_slider.blockSignals(False)
        self.vad_value_label.setText("0.55")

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
            val = int(round(pipeline["vad_threshold"] * 100))
            self.vad_slider.setValue(val)
            self.vad_slider.blockSignals(False)
            self.vad_value_label.setText(f"{val / 100:.2f}")

        if "streaming_enabled" in pipeline:
            self.streaming_check.blockSignals(True)
            self.streaming_check.setChecked(bool(pipeline["streaming_enabled"]))
            self.streaming_check.blockSignals(False)

        self.pause_button.setText("继续识别" if self._paused else "暂停识别")
        pause_icon = make_symbol_icon("play" if self._paused else "pause")
        self.pause_button.setIcon(pause_icon)
        self.dock_pause_btn.setIcon(pause_icon)
        self.click_button.setText("解锁浮窗" if self._click_through else "锁定浮窗")
        lock_icon = make_symbol_icon("lock" if self._click_through else "unlock")
        self.click_button.setIcon(lock_icon)
        self.dock_lock_btn.setIcon(lock_icon)
        self.dock_lock_btn.setChecked(self._click_through)

        # 唯一允许的画布小字：引擎加载期间一行「准备中…」；
        # 就绪/出错/暂停等一律不画（错误细节收进控制中心 tooltip）。
        asr_state = status.get("asr_state")
        if asr_state in {"starting", "stopped"} or self._switching or not status.get("mt_ready"):
            self.canvas.set_hint(STARTUP_HINT)
        else:
            self.canvas.set_hint("")
        if asr_state == "error":
            self.mode_combo.setToolTip(
                f"听译引擎遇到异常：{status.get('asr_error', '')} · 重新选择当前语言可重试"
            )
        else:
            self.mode_combo.setToolTip("")

        prev_ready = self._ready
        ready = asr_state == "ready" and bool(status.get("mt_ready"))
        self._ready = ready
        if not ready or not prev_ready:
            self.wake()

        # Header & hover dock status readout
        mode_key = str(status.get("asr_mode", ""))
        mode_label = self.mode_combo.currentText() or mode_key
        self.dock_mode_btn.setText(self._mode_short_label(mode_key))
        self.dock_mode_btn.setEnabled(not self._switching)
        self.dock_mode_btn.setToolTip(
            f"当前：{mode_label} · 点击重试"
            if asr_state == "error"
            else f"当前：{mode_label} · 点击切换听译语言"
        )
        self._position_dock()
        if asr_state == "error":
            self.status_dot.setStyleSheet(status_dot_style(ERR))
            self.dock_status_dot.setStyleSheet(status_dot_style(ERR))
            self.dock_status_dot.setToolTip(f"听译异常：{status.get('asr_error', '')}")
            self.status_title.setText(f"听译异常 · {mode_label}")
            self.retry_button.show()
            err_sig = f"asr:{status.get('asr_error', '')}"
            if err_sig != self._last_error_sig:
                self._last_error_sig = err_sig
                if self.isVisible():
                    self.toast.show_text("听译引擎遇到异常，右键打开控制中心点击「重试」可恢复", self, 2800)
        elif not status.get("mt_ready"):
            dot_c = ERR if status.get("mt_error") else WARN
            self.status_dot.setStyleSheet(status_dot_style(dot_c))
            self.dock_status_dot.setStyleSheet(status_dot_style(dot_c))
            self.dock_status_dot.setToolTip(status.get("mt_error") or "翻译引擎准备中")
            self.status_title.setText("翻译异常" if status.get("mt_error") else "翻译准备中…")
            self.retry_button.setVisible(bool(status.get("mt_error")))
            if status.get("mt_error"):
                err_sig = f"mt:{status.get('mt_error')}"
                if err_sig != self._last_error_sig:
                    self._last_error_sig = err_sig
                    if self.isVisible():
                        self.toast.show_text("翻译引擎异常，正在自动恢复或点击重试", self, 2800)
        elif self._switching or asr_state in {"starting", "stopped"}:
            self.status_dot.setStyleSheet(status_dot_style(WARN))
            self.dock_status_dot.setStyleSheet(status_dot_style(WARN))
            self.dock_status_dot.setToolTip("正在切换听译语言")
            self.status_title.setText(f"切换中 · {mode_label}" if self._switching else "正在准备引擎…")
            self.retry_button.hide()
            self._was_switching = True
        elif self._paused:
            self.status_dot.setStyleSheet(status_dot_style(WARN))
            self.dock_status_dot.setStyleSheet(status_dot_style(WARN))
            self.dock_status_dot.setToolTip("已暂停识别")
            self.status_title.setText(f"已暂停 · {mode_label}")
            self.retry_button.hide()
        else:
            self.status_dot.setStyleSheet(status_dot_style(OK))
            self.dock_status_dot.setStyleSheet(status_dot_style(OK))
            self.dock_status_dot.setToolTip(f"已就绪 · {mode_label}")
            self.status_title.setText(f"已就绪 · {mode_label}")
            self.retry_button.hide()
            self._last_error_sig = ""
            if (
                self._last_ready_mode
                and mode_key
                and mode_key != self._last_ready_mode
                and not self._was_switching
                and self.isVisible()
            ):
                self.toast.show_text(f"已切换至 {mode_label}", self, 1500)
            if mode_key:
                self._last_ready_mode = mode_key
            self._was_switching = False

        lat = pipeline.get("latency") or {}
        last = lat.get("last")
        if isinstance(last, dict):
            self.latency_label.setText(
                f"听写 {int(round(last.get('asr_ms', 0)))}ms · 翻译 {int(round(last.get('mt_ms', 0)))}ms"
            )
        elif lat.get("samples"):
            self.latency_label.setText(f"均值 {int(round(lat.get('p50_e2e_ms', 0)))}ms")
        else:
            self.latency_label.setText("")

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
        self.toast.show_text("字幕浮窗已移至屏幕中央", self)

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
        if self._quick_term_dialog is not None and self._quick_term_dialog.isVisible():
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
            self.hover_dock.hide()
            self.update()
            return
        if self.is_interacting():
            # still busy (popup open, cursor inside…): keep watching
            self._schedule_hover_check()
            return
        self._hover = False
        self.hover_dock.hide()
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
        self.click_button.setText("解锁浮窗" if enabled else "锁定浮窗")
        lock_icon = make_symbol_icon("lock" if enabled else "unlock")
        self.click_button.setIcon(lock_icon)
        self.dock_lock_btn.setIcon(lock_icon)
        self.dock_lock_btn.setChecked(enabled)
        self.state.set("click_through", enabled)
        if enabled:
            self.popover.hide()
            self.hover_dock.hide()
            self._hover = False
            self._leave_timer.stop()
            self.update()
        if announce:
            self.toast.show_text(
                "浮窗已锁定并开启点击穿透 · 按 Ctrl+Alt+T 解锁"
                if enabled
                else "浮窗已解锁",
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
        self.vad_value_label.setText(f"{value / 100:.2f}")
        self.controller.set_vad(value / 100.0)

    def _opacity_changed(self, value: int) -> None:
        self.opacity_value_label.setText(f"{int(value)}%")
        self.canvas.background_opacity = value / 100.0
        self.state.set("background_opacity", value / 100.0)
        self.canvas.update()

    def _font_changed(self, value: int) -> None:
        self.font_value_label.setText(f"{int(value)}px")
        self.canvas.font_size = int(value)
        self.canvas._line_cache.clear()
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
        was_visible = self.hover_dock.isVisible()
        self._hover = True
        self._position_dock()
        self.hover_dock.show()
        self.hover_dock.raise_()
        if not was_visible:
            self._dock_fade.stop()
            self._dock_opacity.setOpacity(0.0)
            self._dock_fade.setStartValue(0.0)
            self._dock_fade.setEndValue(1.0)
            self._dock_fade.start()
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

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._click_through or event.button() != Qt.LeftButton:
            return
        if self._edge_mode(event.position().toPoint()) is not None:
            return
        self._drag_offset = None
        self._resize_mode = None
        self._copy_latest_subtitle()
        event.accept()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self._click_through:
            return
        self._toggle_popover(anchor_pos=event.globalPos())
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._click_through:
            return
        delta = event.angleDelta().y()
        if not delta:
            return
        step = 1 if delta > 0 else -1
        mods = event.modifiers()
        if mods & Qt.ControlModifier:
            val = max(
                self.font_slider.minimum(),
                min(self.font_slider.maximum(), self.font_slider.value() + step),
            )
            if val != self.font_slider.value():
                self.font_slider.setValue(val)
            self.toast.show_text(f"字号 {val}px", self, 900)
            self.wake()
            event.accept()
            return
        if mods & Qt.ShiftModifier:
            val = max(
                self.opacity_slider.minimum(),
                min(self.opacity_slider.maximum(), self.opacity_slider.value() + step * 5),
            )
            if val != self.opacity_slider.value():
                self.opacity_slider.setValue(val)
            self.toast.show_text(f"背景透度 {val}%", self, 900)
            self.wake()
            event.accept()
            return
        super().wheelEvent(event)

    def _snap_drag_pos(self, target: QPoint) -> tuple[QPoint, list[tuple[str, int]]]:
        """Magnetic alignment to screen horizontal center & safe edges."""
        screen = self.screen().availableGeometry()
        snap_px = 14
        x, y = target.x(), target.y()
        guides: list[tuple[str, int]] = []

        center_x = screen.center().x() - self.width() // 2
        if abs(x - center_x) <= snap_px:
            x = center_x
            guides.append(("v", self.width() // 2))
        elif abs(x - (screen.left() + 16)) <= snap_px:
            x = screen.left() + 16
            guides.append(("v", 2))
        elif abs(x - (screen.right() - 16 - self.width())) <= snap_px:
            x = screen.right() - 16 - self.width()
            guides.append(("v", self.width() - 3))

        if abs(y - (screen.top() + 16)) <= snap_px:
            y = screen.top() + 16
            guides.append(("h", 2))
        elif abs(y - (screen.bottom() - 36 - self.height())) <= snap_px:
            y = screen.bottom() - 36 - self.height()
            guides.append(("h", self.height() - 3))

        return QPoint(x, y), guides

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
            raw_pos = event.globalPosition().toPoint() - self._drag_offset
            if event.modifiers() & Qt.AltModifier:
                snapped, guides = raw_pos, []
            else:
                snapped, guides = self._snap_drag_pos(raw_pos)
            self.move(snapped)
            if guides != self._snap_guides:
                self._snap_guides = guides
                self.update()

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
        if self._snap_guides:
            self._snap_guides = []
            self.update()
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
        # when locating, plus delicate Apple-blue magnetic snap guides while dragging.
        show_locate = time.time() < self._locate_until
        if not show_locate and not self._snap_guides:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if show_locate:
            painter.setPen(QPen(QColor(199, 205, 212, 160), 1, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
        if self._snap_guides:
            painter.setPen(QPen(QColor(10, 132, 255, 190), 1, Qt.SolidLine))
            for axis, pos in self._snap_guides:
                if axis == "v":
                    painter.drawLine(pos, 6, pos, self.height() - 6)
                else:
                    painter.drawLine(6, pos, self.width() - 6, pos)

    def closeEvent(self, event: Any) -> None:
        self._save_geometry()
        self.hotkeys.unregister_all()
        self.canvas._anim_timer.stop()
        self._dock_fade.stop()
        self.toast._fade.stop()
        if self._quick_term_dialog is not None:
            self._quick_term_dialog.close()
        self.popover.hide()
        self.toast.hide()
        event.accept()
        self.closed.emit()

    def shutdown(self) -> None:
        self.hotkeys.unregister_all()
        self.canvas._anim_timer.stop()
        self._dock_fade.stop()
        self.toast._fade.stop()
        if self._quick_term_dialog is not None:
            self._quick_term_dialog.close()
        self.popover.hide()
        self.popover.close()
        self.toast.close()
        self._save_geometry()