"""Offline QR pairing dialog.

The QR code is rendered locally by the ``qrcode`` package, so pairing never
touches an external service.
"""

from __future__ import annotations

import io
import logging
import re
import socket
import subprocess
from typing import Any

import qrcode
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from app.core.process_manager import _no_window_flags
from app.ui.theme import dialog_qss

log = logging.getLogger("livesub.qr")

_IPV4 = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})")


def list_ipv4() -> list[tuple[str, str]]:
    """Return ``[(adapter, address)]`` for every usable local IPv4."""
    found: list[tuple[str, str]] = []
    try:
        raw = subprocess.run(
            ["ipconfig"], capture_output=True, timeout=15, check=False,
            creationflags=_no_window_flags(),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raw = b""

    out = ""
    for encoding in ("utf-8", "gbk", "cp936"):
        try:
            out = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        out = raw.decode("utf-8", errors="ignore")

    adapter = ""
    for line in out.splitlines():
        if line and not line[0].isspace():
            adapter = line.strip().rstrip(":")
            continue
        if "IPv4" not in line and "IP 地址" not in line:
            continue
        match = _IPV4.search(line)
        if not match:
            continue
        address = match.group(1)
        if address.startswith("127."):
            continue
        found.append((adapter, address))

    if not found:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                address = info[4][0]
                if not address.startswith("127."):
                    found.append(("本机", address))
        except OSError:
            pass

    def rank(item: tuple[str, str]) -> int:
        address = item[1]
        if address.startswith("192.168."):
            return 0
        if address.startswith("10."):
            return 1
        if address.startswith("172."):
            return 2
        if address.startswith("100."):  # Tailscale CGNAT range
            return 3
        return 4

    unique: dict[str, str] = {}
    for name, address in found:
        unique.setdefault(address, name)
    return sorted(((name, addr) for addr, name in unique.items()), key=rank)


def make_qr_pixmap(url: str, size: int = 260) -> QPixmap:
    image = qrcode.make(url, border=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    pixmap = QPixmap()
    pixmap.loadFromData(buffer.getvalue(), "PNG")
    return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class QrDialog(QDialog):
    def __init__(self, port: int, auth_token: str = "", parent: Any = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手机配对")
        self.setStyleSheet(dialog_qss())
        self.setMinimumWidth(430)
        self.port = port
        self.auth_token = auth_token
        self.addresses = list_ipv4()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        headline = QLabel("扫码连接副屏", self)
        headline.setProperty("class", "sheetTitle")
        headline.setAlignment(Qt.AlignCenter)
        layout.addWidget(headline)

        self.ip_combo = QComboBox(self)
        for adapter, address in self.addresses:
            self.ip_combo.addItem(f"{address}  ({adapter})", address)
        if not self.addresses:
            self.ip_combo.addItem("127.0.0.1（本机）", "127.0.0.1")
        self.ip_combo.currentIndexChanged.connect(self._refresh)
        layout.addWidget(QLabel("选择手机或平板可访问的局域网地址", self))
        layout.addWidget(self.ip_combo)

        qr_card = QFrame(self)
        qr_card.setObjectName("qrCard")
        qr_layout = QVBoxLayout(qr_card)
        qr_layout.setContentsMargins(10, 10, 10, 10)
        self.qr_label = QLabel(qr_card)
        self.qr_label.setAlignment(Qt.AlignCenter)
        qr_layout.addWidget(self.qr_label)
        layout.addWidget(qr_card, 0, Qt.AlignCenter)

        self.url_label = QLabel(self)
        self.url_label.setObjectName("urlPill")
        self.url_label.setAlignment(Qt.AlignCenter)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.url_label.setWordWrap(True)
        layout.addWidget(self.url_label)

        buttons = QHBoxLayout()
        self.copy_url_btn = QPushButton("复制网页地址", self)
        self.copy_url_btn.clicked.connect(self._copy_url)
        self.copy_api_btn = QPushButton("复制接口 Base URL", self)
        self.copy_api_btn.clicked.connect(self._copy_api)
        close = QPushButton("关闭", self)
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        buttons.addWidget(self.copy_url_btn)
        buttons.addWidget(self.copy_api_btn)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        if auth_token:
            token_row = QHBoxLayout()
            token_row.addWidget(QLabel("访问口令：", self))
            token_label = QLabel(auth_token, self)
            token_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            token_row.addWidget(token_label, 1)
            copy_token = QPushButton("复制", self)
            copy_token.clicked.connect(
                lambda: self._copy_with_feedback(copy_token, auth_token, "复制")
            )
            token_row.addWidget(copy_token)
            layout.addLayout(token_row)

        self._refresh()

    def _copy_with_feedback(self, button: QPushButton, text: str, orig: str) -> None:
        QGuiApplication.clipboard().setText(text)
        button.setText("已复制 ✓")
        QTimer.singleShot(1500, lambda: button.setText(orig))

    # ------------------------------------------------------------------ urls

    @property
    def api_base(self) -> str:
        return f"http://{self.ip_combo.currentData()}:{self.port}"

    @property
    def web_url(self) -> str:
        url = f"{self.api_base}/"
        return f"{url}?token={self.auth_token}" if self.auth_token else url

    def _refresh(self) -> None:
        url = self.web_url
        self.qr_label.setPixmap(make_qr_pixmap(url))
        self.url_label.setText(url)

    def _copy_url(self) -> None:
        self._copy_with_feedback(self.copy_url_btn, self.web_url, "复制网页地址")

    def _copy_api(self) -> None:
        self._copy_with_feedback(self.copy_api_btn, self.api_base, "复制接口 Base URL")
