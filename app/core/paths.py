"""Project-root path helpers for 声映 Sona.

All runtime assets resolve relative to ``PROJECT_ROOT`` (the repository root):
* ``models/``  — ASR models (``speech.cpp/``), MT GGUF, and ``silero_vad.onnx``
* ``vendor/``  — local inference binaries (``speech.cpp/``, ``llama.cpp/``)
* ``presets/`` — user-editable bilingual lexicon scenes
* ``logs/``    — runtime and engine logs
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Backward-compatible alias used across core/ui modules.
APP_ROOT = PROJECT_ROOT


def static_dir() -> Path:
    return PROJECT_ROOT / "app" / "server" / "static"


def vad_model_path(configured: str | None = None) -> Path:
    """Resolve the Silero VAD model: configured path (abs or rel), then models/."""
    if configured:
        direct = Path(configured)
        if direct.exists():
            return direct
        rel = PROJECT_ROOT / configured
        if rel.exists():
            return rel
    local = PROJECT_ROOT / "models" / "silero_vad.onnx"
    if local.exists():
        return local
    raise FileNotFoundError(
        "未找到 Silero VAD 模型文件 (models/silero_vad.onnx)。"
        "请先运行 install.bat 完成环境与模型准备。"
        f"（已检查: configured={configured!r}, local={local}）"
    )
