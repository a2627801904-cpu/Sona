"""Persistent HUD preferences (position, size, fonts, opacity, toggles)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT

log = logging.getLogger("livesub.ui")

DEFAULTS: dict[str, Any] = {
    "x": None,
    "y": None,
    "width": 780,
    "height": 200,
    "font_size": 22,
    "src_font_ratio": 0.72,
    "background_opacity": 0.35,
    "max_lines": 2,
    "display_mode": "bilingual",
    "idle_fade_enabled": True,
    "click_through": False,
    "visible": True,
    "audio_device": "",
    "streaming_enabled": True,
    "min_height": 0,
}


class UiState:
    def __init__(self, filename: str = "ui_state.json", defaults: dict[str, Any] | None = None) -> None:
        self.path = PROJECT_ROOT / filename
        self.data: dict[str, Any] = dict(DEFAULTS)
        if defaults:
            self.data.update({k: v for k, v in defaults.items() if v is not None})
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            log.warning("无法读取 %s，使用默认界面偏好", self.path)
            return
        if isinstance(stored, dict):
            self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        self._sanitize()

    def _sanitize(self) -> None:
        """Drop corrupted geometry so a bad state file can never hide the HUD."""
        try:
            width = int(self.data.get("width", 780))
            height = int(self.data.get("height", 200))
        except (TypeError, ValueError):
            self.data["width"], self.data["height"] = 780, 200
            width, height = 780, 200
        if not (360 <= width <= 4096 and 120 <= height <= 2048):
            self.data["width"], self.data["height"] = 780, 200
        x, y = self.data.get("x"), self.data.get("y")
        if x is not None:
            try:
                self.data["x"] = int(x)
            except (TypeError, ValueError):
                self.data["x"] = None
        if y is not None:
            try:
                self.data["y"] = int(y)
            except (TypeError, ValueError):
                self.data["y"] = None
        try:
            self.data["background_opacity"] = float(self.data.get("background_opacity", 0.35))
        except (TypeError, ValueError):
            self.data["background_opacity"] = 0.35
        if not 0 <= self.data["background_opacity"] <= 1:
            self.data["background_opacity"] = 0.35

    def get(self, key: str, default: Any = None) -> Any:
        value = self.data.get(key, default)
        return default if value is None else value

    def set(self, key: str, value: Any) -> None:
        if self.data.get(key) == value:
            return
        self.data[key] = value
        self.save()

    def save(self) -> None:
        # P2-5: atomic write — a crash mid-save must never truncate the file.
        tmp = self.path.with_suffix(".json.tmp")
        try:
            tmp.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp, self.path)
        except OSError:
            log.warning("无法保存界面偏好到 %s", self.path)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
