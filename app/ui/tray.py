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
    painter.setBrush(QColor(18, 22, 28))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setBrush(QColor(77, 163, 255))
    painter.drawRoundedRect(14, 22, 36, 6, 3, 3)
    painter.setBrush(QColor(255, 255, 255))
    painter.drawRoundedRect(14, 36, 26, 6, 3, 3)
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

        self.setToolTip("LiveSub-Hub")
        menu = QMenu()

        self.show_action = QAction("隐藏字幕", menu)
        self.show_action.triggered.connect(overlay.toggle_visible)
        menu.addAction(self.show_action)

        reset_action = QAction("重置悬浮窗位置到屏幕中央", menu)
        reset_action.triggered.connect(self._reset_position)
        menu.addAction(reset_action)

        self.click_action = QAction("开启鼠标穿透", menu)
        self.click_action.triggered.connect(overlay.toggle_click_through)
        menu.addAction(self.click_action)

        self.pause_action = QAction("暂停监听", menu)
        self.pause_action.triggered.connect(overlay.toggle_pause)
        menu.addAction(self.pause_action)

        menu.addSeparator()
        mode_menu = menu.addMenu("识别模型")
        self.mode_group = QActionGroup(mode_menu)
        self.mode_group.setExclusive(True)
        self.mode_actions: dict[str, QAction] = {}
        for key, label in modes:
            action = QAction(label, mode_menu)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked, k=key: controller.switch_mode(k))
            self.mode_group.addAction(action)
            mode_menu.addAction(action)
            self.mode_actions[key] = action

        menu.addSeparator()
        pair_action = QAction("打开手机配对二维码", menu)
        pair_action.triggered.connect(on_pair)
        menu.addAction(pair_action)

        web_action = QAction("在浏览器打开本机 Web 界面", menu)
        web_action.triggered.connect(on_open_web)
        menu.addAction(web_action)

        menu.addSeparator()
        quit_action = QAction("退出程序", menu)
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

        self.pause_action.setText("恢复监听" if paused else "暂停监听")
        shown = self.overlay.isVisible() and self.overlay.windowOpacity() > 0.01
        self.show_action.setText("隐藏字幕" if shown else "显示/置顶悬浮窗")
        self.click_action.setText(
            "关闭鼠标穿透" if self.overlay.click_through else "开启鼠标穿透"
        )
        for key, action in self.mode_actions.items():
            action.setChecked(key == status.get("asr_mode"))
            action.setEnabled(not switching)

        self.setToolTip(
            f"LiveSub-Hub · {status.get('asr_mode', '-')}"
            + (" · 切换中…" if switching else "")
            + (" · 已暂停" if paused else "")
        )

    def notify(self, title: str, message: str) -> None:
        self.showMessage(title, message, QSystemTrayIcon.Information, 4000)
