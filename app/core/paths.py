"""Path roots that survive PyInstaller packaging.

Two roots exist side by side in a frozen build:

``APP_ROOT``      directory next to ``LiveSub-Hub.exe`` — user-editable files
                 (config.yaml, ui_state.json, presets/, vendor/, logs/).
``RESOURCE_ROOT`` bundled read-only resources (``app/server/static``, the
                 Silero VAD ``.onnx``) — ``sys._MEIPASS`` when frozen, the
                 project tree in dev.

In dev both point at the repository root, so nothing else in the codebase has
to special-case ``frozen``.
"""

from __future__ import annotations

import sys
from pathlib import Path

_FROZEN = getattr(sys, "frozen", False)

if _FROZEN:
    APP_ROOT = Path(sys.executable).resolve().parent
    _MEIPASS = getattr(sys, "_MEIPASS", None)
    RESOURCE_ROOT = Path(_MEIPASS).resolve() if _MEIPASS else APP_ROOT
else:
    APP_ROOT = Path(__file__).resolve().parents[2]
    RESOURCE_ROOT = APP_ROOT


def static_dir() -> Path:
    return RESOURCE_ROOT / "app" / "server" / "static"


def vad_model_path(configured: str | None = None) -> Path:
    """Resolve the Silero VAD model: configured path, then exe-dir, then bundled."""
    if configured:
        direct = Path(configured)
        if direct.exists():
            return direct
        rel = APP_ROOT / configured
        if rel.exists():
            return rel
    bundled = RESOURCE_ROOT / "silero_vad.onnx"
    if bundled.exists():
        return bundled
    local = APP_ROOT / "models" / "silero_vad.onnx"
    if local.exists():
        return local
    raise FileNotFoundError(
        "未找到 Silero VAD 模型文件 (silero_vad.onnx)。"
        f"已检查路径: configured={configured!r}, bundled={bundled}, local={local}"
    )
