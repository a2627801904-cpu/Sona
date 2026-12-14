"""System tray fallback control centre.

When the HUD is click-through or hidden, the tray is the only way to reach the
app, so every essential action is duplicated here.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

log = logging.getLogger("livesub.tray")


def make_icon() -> QIcon:
    from PySide6.QtCore import QSize

    from app.core.paths import APP_ROOT, RESOURCE_ROOT

    for root in (APP_ROOT, RESOURCE_ROOT):
        candidate = root / "assets" / "app_icon.ico"
        if candidate.exists():
            icon = QIcon(str(candidate))
            sizes = icon.availableSizes()
            if not icon.isNull() and sizes:
                return icon
    return _draw_icon()


def _draw_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    # Obsidian squircle body matching 声映 Sona icon system
    painter.setBrush(QColor(18, 20, 26))
    painter.drawRoundedRect(3, 3, 58, 58, 15, 15)
    # 3 Apple-Blue resonance bars (声)
    painter.setBrush(QColor(10, 132, 255))
    painter.drawRoundedRect(17, 17, 6, 13, 3, 3)
    painter.setBrush(QColor(90, 200, 250))
    painter.drawRoundedRect(29, 13, 6, 21, 3, 3)
    painter.setBrush(QColor(10, 132, 255))
    painter.drawRoundedRect(41, 17, 6, 13, 3, 3)
    # 2 luminous bilingual subtitle bars (映)
    painter.setBrush(QColor(215, 220, 232, 195))
    painter.drawRoundedRect(18, 39, 28, 4, 2, 2)
    painter.setBrush(QColor(245, 245, 247))
    painter.drawRoundedRect(12, 46, 40, 5, 2.5, 2.5)
    painter.end()
    return QIcon(pixmap)


class TrayIcon(QSystemTrayIcon):
    def __init__(
        self,
        overlay: Any,
        controller: Any,
        modes: list[tuple[str, str]],
        on_pair: Callable[[], None],
        on_open_web: Callable[[], None],
        on_quit: Callable[[], None],
        icon: QIcon | None = None,
    ) -> None:
        super().__init__(icon or make_icon())
        self.overlay = overlay
        self.controller = controller
        self.on_pair = on_pair
        self.on_open_web = on_open_web
        self.on_quit = on_quit
        self.modes = modes

        self.setToolTip("声映 Sona")
        menu = QMenu()

        self.show_action = QAction("隐藏字幕浮窗", menu)
        self.show_action.triggered.connect(overlay.toggle_visible)
        menu.addAction(self.show_action)

        reset_action = QAction("浮窗居中复位", menu)
        reset_action.triggered.connect(self._reset_position)
        menu.addAction(reset_action)

        self.click_action = QAction("锁定浮窗（点击穿透）", menu)
        self.click_action.triggered.connect(overlay.toggle_click_through)
        menu.addAction(self.click_action)

        self.pause_action = QAction("暂停识别", menu)
        self.pause_action.triggered.connect(overlay.toggle_pause)
        menu.addAction(self.pause_action)

        menu.addSeparator()
        mode_menu = menu.addMenu("听译语言")
        self.mode_group = QActionGroup(mode_menu)
        self.mode_group.setExclusive(True)
        self.mode_actions: dict[str, QAction] = {}
        self._mode_labels: dict[str, str] = {}
        for key, label in modes:
            self._mode_labels[key] = label
            action = QAction(label, mode_menu)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked, k=key: controller.switch_mode(k))
            self.mode_group.addAction(action)
            mode_menu.addAction(action)
            self.mode_actions[key] = action

        menu.addSeparator()
        pair_action = QAction("连接副屏…", menu)
        pair_action.triggered.connect(on_pair)
        menu.addAction(pair_action)

        web_action = QAction("在浏览器中打开", menu)
        web_action.triggered.connect(on_open_web)
        menu.addAction(web_action)

        menu.addSeparator()
        quit_action = QAction("退出声映", menu)
        quit_action.triggered.connect(on_quit)
        menu.addAction(quit_action)

        self.setContextMenu(menu)
        self.activated.connect(self._activated)

    def _activated(self, reason: Any) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.overlay.toggle_visible()

    def _reset_position(self) -> None:
        self.overlay.reset_position()

    def apply_status(self, status: dict[str, Any]) -> None:
        switching = status.get("asr_state") == "switching"
        paused = bool((status.get("pipeline") or {}).get("paused"))

        self.pause_action.setText("继续识别" if paused else "暂停识别")
        shown = self.overlay.isVisible() and self.overlay.windowOpacity() > 0.01
        self.show_action.setText("隐藏字幕浮窗" if shown else "显示字幕浮窗")
        self.click_action.setText(
            "解锁浮窗" if self.overlay.click_through else "锁定浮窗（点击穿透）"
        )
        mode_key = str(status.get("asr_mode", ""))
        for key, action in self.mode_actions.items():
            action.setChecked(key == mode_key)
            action.setEnabled(not switching)

        mode_name = self._mode_labels.get(mode_key, mode_key or "-")
        self.setToolTip(
            f"声映 Sona · {mode_name}"
            + (" · 切换中…" if switching else "")
            + (" · 已暂停" if paused else "")
        )

    def notify(self, title: str, message: str) -> None:
        self.showMessage(title, message, QSystemTrayIcon.Information, 4000)
