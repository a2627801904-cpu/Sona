"""Thread-safe bridge between the asyncio backend thread and the Qt UI.

Backend events reach the HUD through Qt signals (queued across threads), and
UI actions are scheduled back onto the asyncio loop with
``run_coroutine_threadsafe``.  The UI thread never waits on the backend.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from PySide6.QtCore import QObject, Signal

from app.server.api import AppContext

log = logging.getLogger("livesub.ui")


class UiBridge(QObject):
    event = Signal(dict)
    failed = Signal(str)
    loop_finished = Signal()

    def emit_event(self, payload: dict[str, Any]) -> None:
        self.event.emit(payload)

    def emit_failure(self, message: str) -> None:
        self.failed.emit(message)

    def emit_finished(self) -> None:
        self.loop_finished.emit()


class UiController:
    def __init__(self, ctx: AppContext, loop: asyncio.AbstractEventLoop, bridge: UiBridge) -> None:
        self.ctx = ctx
        self.loop = loop
        self.bridge = bridge
        self.stopping = False

    def _submit(self, label: str, factory: Callable[[], Awaitable[Any]]) -> None:
        if self.stopping:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(factory(), self.loop)
        except RuntimeError:  # loop already closed
            return
        future.add_done_callback(lambda done: self._report(done, label))

    def _report(self, done: Any, label: str) -> None:
        error = done.exception()
        if error is not None:
            log.warning("%s 失败：%r", label, error)
            self.bridge.emit_failure(f"{label}失败：{error}")

    # ------------------------------------------------------------- actions

    def switch_mode(self, mode: str) -> None:
        async def run() -> None:
            self.ctx.begin_switch(mode)

        self._submit(f"切换模型 {mode}", run)

    def set_preset(self, name: str) -> None:
        async def run() -> None:
            await self.ctx.set_preset(name)

        self._submit(f"切换预设 {name}", run)

    def set_paused(self, value: bool) -> None:
        async def run() -> None:
            await self.ctx.set_paused(value)

        self._submit("暂停/恢复监听", run)

    def set_streaming(self, enabled: bool) -> None:
        async def run() -> None:
            await self.ctx.set_streaming_enabled(enabled)

        self._submit("切换流式出字", run)

    def set_vad(self, value: float) -> None:
        async def run() -> None:
            await self.ctx.set_vad_threshold(value)

        self._submit("调整 VAD 灵敏度", run)

    def set_device(self, name: str) -> None:
        async def run() -> None:
            await self.ctx.set_audio_device(name)

        self._submit("切换音频设备", run)

    def clear(self) -> None:
        async def run() -> None:
            await self.ctx.clear_subtitles()

        self._submit("清空字幕", run)

    def save_preset(self, name: str, glossary: list, keywords: list,
                    label: str | None = None) -> None:
        """Visual editor save: atomic write + hot reload + status broadcast."""
        async def run() -> None:
            self.ctx.presets.save(name, glossary, keywords, label)
            await self.ctx.broadcast_status()

        self._submit(f"保存预设 {name}", run)

    def request_stop(self) -> None:
        self.stopping = True
        event: asyncio.Event | None = getattr(self.ctx, "stop_event", None)
        if event is None:
            return
        self.loop.call_soon_threadsafe(event.set)
