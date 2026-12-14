"""Live pipeline: capture -> dual-track VAD -> ASR -> translation -> publish.

Two-stage subtitles: the recognised source text is published the moment ASR
returns, then the translation is backfilled under the same ``utterance_id``.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Awaitable, Callable

import numpy as np

from app.audio.capture import FileCapture, LoopbackCapture
from app.audio.vad import DualTrackVAD, Segment
from app.core.config import Config, PresetManager
from app.core.glossary import CompiledPreset
from app.core.metrics import LatencySample, LatencyTracker
from app.core.paths import vad_model_path
from app.core.process_manager import ASRState, ProcessManager
from app.services.asr_service import ASRService
from app.services.mt_service import (
    MTService,
    apply_glossary_aliases,
    is_chinese_target,
    looks_chinese,
)

log = logging.getLogger("livesub.pipeline")

Publisher = Callable[[dict[str, Any]], Awaitable[None]]


class LivePipeline:
    def __init__(
        self,
        config: Config,
        processes: ProcessManager,
        presets: PresetManager,
        asr: ASRService,
        mt: MTService,
        publish: Publisher,
    ) -> None:
        self.config = config
        self.processes = processes
        self.presets = presets
        self.asr = asr
        self.mt = mt
        self.publish = publish

        self.paused = False
        self.preset_name: str = self._default_preset()
        self.utterance_id = 0
        self.recent: deque[dict[str, Any]] = deque(maxlen=30)
        self.dropped_segments = 0
        self.errors = 0

        vad_cfg = config.audio["vad"]
        stream_cfg = config._data.get("streaming") or {}
        self.streaming_enabled = bool(stream_cfg.get("enabled", False))
        self._draft_mt_interval = float(stream_cfg.get("draft_mt_interval", 0.45))
        self._draft_mt_min_growth = int(stream_cfg.get("draft_mt_min_growth", 2))
        self._partial_haas = float(stream_cfg.get("partial_interval_haas", 0.45))
        self._partial_cohere = float(stream_cfg.get("partial_interval_cohere", 0.80))
        self._vad = DualTrackVAD(
            model_path=vad_model_path(vad_cfg.get("model")),
            sample_rate=int(config.audio["sample_rate"]),
            frame_samples=int(config.audio["frame_samples"]),
            pre_roll_sec=float(vad_cfg["pre_roll_sec"]),
            threshold=float(vad_cfg["vad_threshold"]),
            min_speech_sec=float(vad_cfg["min_speech_sec"]),
            silence_timeout_sec=float(vad_cfg["silence_timeout_sec"]),
            max_segment_sec=float(vad_cfg["max_segment_sec"]),
            force_cut_window_sec=float(vad_cfg["force_cut_window_sec"]),
            bandpass_low_hz=float(vad_cfg["bandpass_low_hz"]),
            bandpass_high_hz=float(vad_cfg["bandpass_high_hz"]),
            on_segment=self._on_segment_threadsafe,
            on_partial=self._on_segment_threadsafe if self.streaming_enabled else None,
            partial_interval_sec=self._interval_for_mode(),
        )

        self._raw_frames: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=400)
        self._frames: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=400)
        self._asr_queue: asyncio.Queue[Segment] = asyncio.Queue(
            maxsize=int(config.audio["asr_queue_maxsize"])
        )
        # 单槽草稿：新快照直接覆盖未消费的旧快照，绝不排队
        self._latest_partial: Segment | None = None
        self._partial_event: asyncio.Event | None = None
        # 每个 utterance 已发布的最大 rev（防乱序）与草稿翻译节流状态
        self._published_rev: dict[int, int] = {}
        self._draft_mt_state: dict[int, dict[str, Any]] = {}
        self._final_texts: dict[int, str] = {}
        self._epoch: int = 0
        self._inflight_mt: set[asyncio.Task[Any]] = set()
        self._metrics = LatencyTracker()
        self._seg_enqueued_at: dict[int, float] = {}
        self._final_timing: dict[int, dict[str, float]] = {}
        self._vad_exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vad")
        self._bridge: threading.Thread | None = None
        self._tasks: list[asyncio.Task] = []
        self._capture: LoopbackCapture | FileCapture | None = None
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None

    # ------------------------------------------------------------------ state

    def _interval_for_mode(self) -> float:
        mode_cfg = self.config.asr_mode(self.processes.asr_mode)
        return self._partial_haas if mode_cfg.get("use_keywords") else self._partial_cohere

    def sync_streaming_interval(self) -> None:
        """Called after a hot switch so Haas/Cohere get their own cadence."""
        self._vad.set_partial_interval(self._interval_for_mode())

    def _default_preset(self) -> str:
        mode_cfg = self.config.asr_mode(self.processes.asr_mode)
        preset = mode_cfg.get("preset") or ""
        return preset if self.presets.exists(preset) else (self.presets.names() or [""])[0]

    def set_preset(self, name: str) -> None:
        if not self.presets.exists(name):
            raise KeyError(f"unknown preset: {name}")
        self.preset_name = name
        log.info("preset -> %s", name)

    def sync_preset_with_mode(self) -> None:
        self.preset_name = self._default_preset()

    def set_vad_threshold(self, value: float) -> None:
        self._vad.set_threshold(value)

    def set_paused(self, value: bool) -> None:
        self.paused = value
        log.info("paused -> %s", value)

    def set_streaming_enabled(self, enabled: bool) -> None:
        self.streaming_enabled = bool(enabled)
        self._vad.on_partial = self._on_segment_threadsafe if self.streaming_enabled else None
        if not self.streaming_enabled:
            self._latest_partial = None
        log.info("streaming -> %s", self.streaming_enabled)

    def reset_stream_state(self, reset_vad: bool = False) -> None:
        """Advance epoch, cancel inflight MT tasks, and drop stale queued audio."""
        self._epoch += 1
        for task in list(self._inflight_mt):
            if not task.done():
                task.cancel()
        for state in self._draft_mt_state.values():
            task = state.get("task")
            if task is not None and not task.done():
                task.cancel()
        self._inflight_mt.clear()
        self._latest_partial = None
        while True:
            try:
                self._asr_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._draft_mt_state.clear()
        self._final_timing.clear()
        self._seg_enqueued_at.clear()
        if reset_vad:
            self._vad.reset()

    async def set_audio_device(self, name: str) -> None:
        if not isinstance(self._capture, LoopbackCapture):
            raise RuntimeError("audio file mode does not support device switching")
        self.config.audio["device"] = name
        self._capture.stop()
        self._capture = LoopbackCapture(self.config, self._raw_frames)
        self._capture.start()

    def status(self) -> dict[str, Any]:
        return {
            "paused": self.paused,
            "streaming_enabled": self.streaming_enabled,
            "preset": self.preset_name,
            "vad_threshold": self._vad.threshold,
            "vad_segments": self._vad.stats.segments,
            "vad_dropped_short": self._vad.stats.dropped_short,
            "vad_forced_cuts": self._vad.stats.forced_cuts,
            "asr_queue": self._asr_queue.qsize(),
            "asr_dropped": self.dropped_segments,
            "utterances": self.utterance_id,
            "errors": self.errors,
            "latency": self._metrics.summary(),
        }

    # ------------------------------------------------------------------ lifecycle

    async def start(self, audio_file: str | None = None) -> None:
        self._loop = asyncio.get_running_loop()
        self._partial_event = asyncio.Event()
        self._stop.clear()

        if audio_file:
            self._capture = FileCapture(
                self.config, self.config.resolve_path(audio_file), self._raw_frames
            )
        else:
            self._capture = LoopbackCapture(self.config, self._raw_frames)

        self._bridge = threading.Thread(target=self._bridge_frames, name="frame-bridge", daemon=True)
        self._bridge.start()
        self._capture.start()

        self._tasks = [
            asyncio.create_task(self._vad_loop(), name="vad-loop"),
            asyncio.create_task(self._asr_loop(), name="asr-loop"),
        ]

    async def stop(self) -> None:
        self._stop.set()
        capture = self._capture
        self._capture = None
        inflight = list(self._inflight_mt)
        self.reset_stream_state()
        for task in [*self._tasks, *inflight]:
            task.cancel()
        stop_capture = asyncio.to_thread(capture.stop) if capture is not None else None
        for task in [*self._tasks, *inflight]:
            try:
                await task
            except asyncio.CancelledError:
                pass
        if stop_capture is not None:
            try:
                await stop_capture
            except Exception:  # noqa: BLE001
                log.debug("capture stop failed", exc_info=True)
        self._tasks = []
        self._vad_exec.shutdown(wait=False)

    # ------------------------------------------------------------------ frames

    def _bridge_frames(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self._raw_frames.get(timeout=0.3)
            except queue.Empty:
                continue
            if self._loop is None:
                continue
            self._loop.call_soon_threadsafe(self._push_frame, frame)

    def _push_frame(self, frame: np.ndarray) -> None:
        if self._frames.full():
            try:
                self._frames.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self._frames.put_nowait(frame)

    async def _vad_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            frame = await self._frames.get()
            try:
                await loop.run_in_executor(self._vad_exec, self._vad.process, frame)
            except Exception:  # noqa: BLE001
                self.errors += 1
                log.exception("vad failure")

    # ------------------------------------------------------------------ segments

    def _on_segment_threadsafe(self, seg: "Segment | np.ndarray") -> None:
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._enqueue_segment, seg)

    def _enqueue_segment(self, seg: "Segment | np.ndarray") -> None:
        if self.paused:
            return
        if self.processes.asr_state != ASRState.READY:
            # hot switching: never let audio pile up behind a loading model
            return

        if not isinstance(seg, Segment):
            # legacy path (streaming disabled): plain PCM, allocate id here
            self.utterance_id += 1
            seg = Segment(self.utterance_id, 1, True, seg)

        if not seg.is_final:
            # 单槽覆盖：新草稿直接顶掉未消费的旧草稿
            if seg.rev <= self._published_rev.get(seg.id, 0):
                return
            self._latest_partial = seg
            if self._partial_event is not None:
                self._partial_event.set()
            return

        self.utterance_id = max(self.utterance_id, seg.id)
        # final 到来即作废同 id 的未消费草稿
        if self._latest_partial is not None and self._latest_partial.id == seg.id:
            self._latest_partial = None

        if self._asr_queue.full():
            try:
                dropped = self._asr_queue.get_nowait()
                self._seg_enqueued_at.pop(dropped.id, None)
                self.dropped_segments += 1
                log.debug("asr queue full, dropped oldest segment")
            except asyncio.QueueEmpty:
                pass
        self._seg_enqueued_at[seg.id] = time.perf_counter()
        self._asr_queue.put_nowait(seg)
        if self._partial_event is not None:
            self._partial_event.set()

    # ------------------------------------------------------------------ asr / mt

    def _glossary(self) -> list[tuple[str, str]]:
        # 与 api.py:_glossary 对齐：空/不存在预设安全返回 []，不抛 KeyError
        if not self.preset_name or not self.presets.exists(self.preset_name):
            return []
        preset = self.presets.get(self.preset_name)
        return [(item["source"], item["target"]) for item in preset["glossary"]]

    def _glossary_items(self) -> list[Any]:
        """Full glossary dicts (incl. aliases) for ASR-output normalisation."""
        if not self.preset_name or not self.presets.exists(self.preset_name):
            return []
        return list(self.presets.get(self.preset_name)["glossary"])

    def _compiled_preset(self) -> CompiledPreset | None:
        if (
            not self.preset_name
            or not self.presets.exists(self.preset_name)
            or not hasattr(self.presets, "compiled")
        ):
            return None
        return self.presets.compiled(self.preset_name)

    def _track_mt_task(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._inflight_mt.add(task)
        task.add_done_callback(self._inflight_mt.discard)
        return task

    async def _next_segment(self) -> Segment | None:
        """final 队列永远优先；两者都空时等待任一到来。"""
        try:
            return self._asr_queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        if self._latest_partial is not None:
            seg = self._latest_partial
            self._latest_partial = None
            return seg
        assert self._partial_event is not None
        self._partial_event.clear()
        getter = asyncio.create_task(self._asr_queue.get())
        waiter = asyncio.create_task(self._partial_event.wait())
        done, pending = await asyncio.wait(
            {getter, waiter}, return_when=asyncio.FIRST_COMPLETED
        )
        for t in pending:
            t.cancel()
        # getter 完成即持有元素（即使随后被取消），绝不能丢
        if getter.done() and not getter.cancelled():
            return getter.result()
        return None

    async def _asr_loop(self) -> None:
        while True:
            seg = await self._next_segment()
            if seg is None:
                continue
            if self.paused:
                self._seg_enqueued_at.pop(seg.id, None)
                continue
            if seg.rev <= self._published_rev.get(seg.id, 0) and not seg.is_final:
                continue  # 滞后草稿丢弃
            epoch = self._epoch
            enqueued_at = self._seg_enqueued_at.pop(seg.id, None) if seg.is_final else None
            vad_queue_ms = ((time.perf_counter() - enqueued_at) * 1000) if enqueued_at is not None else 0.0
            try:
                if hasattr(self.asr, "transcribe_segment"):
                    result = await self.asr.transcribe_segment(
                        seg.pcm,
                        mode=self.processes.asr_mode,
                        preset_name=self.preset_name,
                        is_final=seg.is_final,
                    )
                else:
                    result = await self.asr.transcribe(
                        seg.pcm, mode=self.processes.asr_mode, preset_name=self.preset_name
                    )
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                log.warning("asr failed: %r", exc)
                continue

            if epoch != self._epoch:
                continue  # 切档或清屏前的旧推理结果直接丢弃
            if not result.text:
                continue
            # ASR 后别名归一化：clean_text/repetition 之后、上屏与翻译之前，
            # 草稿与定稿同一路径，避免先显示错词再跳变（Cohere 无热词的补偿）。
            alias_t0 = time.perf_counter()
            compiled = self._compiled_preset()
            if compiled is not None:
                result.text = compiled.apply_aliases(result.text)
            else:
                result.text = apply_glossary_aliases(result.text, self._glossary_items())
            alias_ms = (time.perf_counter() - alias_t0) * 1000
            if not result.text:
                continue
            # ASR 返回期间可能已有更新的 rev 发布（防乱序）
            if seg.rev <= self._published_rev.get(seg.id, 0) and not seg.is_final:
                continue
            self._published_rev[seg.id] = max(self._published_rev.get(seg.id, 0), seg.rev)
            if len(self._published_rev) > 64:
                for k in sorted(self._published_rev)[:-32]:
                    self._published_rev.pop(k, None)
                    self._draft_mt_state.pop(k, None)
                    self._final_texts.pop(k, None)
                    self._final_timing.pop(k, None)

            if not seg.is_final:
                await self.publish({
                    "type": "subtitle_partial", "id": seg.id, "rev": seg.rev,
                    "text": result.text, "lang": result.language,
                })
                self._maybe_draft_translate(seg.id, seg.rev, result.text, epoch=epoch)
                continue

            entry = {
                "id": seg.id,
                "source": result.text,
                "translation": "",
                "lang": result.language,
                "asr_ms": round(result.latency_ms, 1),
                "ts": time.time(),
            }
            self.recent.append(entry)
            self._final_texts[seg.id] = result.text
            self._final_timing[seg.id] = {
                "started_at": enqueued_at if enqueued_at is not None else time.perf_counter(),
                "vad_queue_ms": vad_queue_ms,
                "asr_wait_ms": float(getattr(result, "wait_ms", 0.0)),
                "asr_ms": float(result.latency_ms),
                "alias_ms": alias_ms,
            }
            await self.publish({"type": "subtitle", **entry})

            if is_chinese_target(self.config.mt["target_lang"]) and looks_chinese(result.text):
                self._final_timing.pop(seg.id, None)
                continue
            self._track_mt_task(self._translate(seg.id, result.text, epoch=epoch))

    # ------------------------------------------------------------------ draft MT

    def _maybe_draft_translate(
        self, uid: int, rev: int, text: str, epoch: int | None = None
    ) -> None:
        """Throttled single-slot draft translation; never records history."""
        if is_chinese_target(self.config.mt["target_lang"]) and looks_chinese(text):
            return
        cur_epoch = self._epoch if epoch is None else epoch
        state = self._draft_mt_state.setdefault(uid, {"task": None, "last": 0.0, "src": "", "dst": ""})
        now = time.monotonic()
        if now - state["last"] < self._draft_mt_interval:
            return
        if len(text) - len(state["src"]) < self._draft_mt_min_growth and state["src"]:
            return
        if state["task"] is not None and not state["task"].done():
            state["task"].cancel()  # 单槽覆盖：取消在飞的旧草稿翻译
        state["last"] = now
        state["task"] = self._track_mt_task(self._draft_translate(uid, rev, text, epoch=cur_epoch))

    async def _draft_translate(
        self, uid: int, rev: int, text: str, epoch: int | None = None
    ) -> None:
        cur_epoch = self._epoch if epoch is None else epoch
        try:
            res = await self.mt.translate(
                text,
                target_lang=self.config.mt["target_lang"],
                glossary=self._glossary(),
                context=self.mt.snapshot_context(),
                live=False,
                record=False,  # 硬约束：草稿严禁写入历史上下文
                compiled_preset=self._compiled_preset(),
            )
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001 - draft failures are non-fatal
            log.debug("draft mt failed: %s", exc)
            return
        if cur_epoch != self._epoch:
            return
        state = self._draft_mt_state.get(uid)
        if state is None:
            return
        state["src"], state["dst"] = text, res.text
        if rev < self._published_rev.get(uid, 0):
            return  # 已有更新版本，丢弃滞后译文
        if uid in self._final_texts:
            return  # 已定稿，草稿译文不再上屏
        await self.publish({
            "type": "translation_partial", "id": uid, "rev": rev,
            "translation": res.text,
        })

    async def _translate(
        self, uid: int, text: str, epoch: int | None = None
    ) -> None:
        cur_epoch = self._epoch if epoch is None else epoch
        # 定稿原文与刚翻完的草稿原文一致 → 直接复用译文升级为定稿
        state = self._draft_mt_state.get(uid)
        reused: str | None = None
        if state and state["src"] == text and state["dst"]:
            reused = state["dst"]
        mt_wait_ms = 0.0
        if reused is not None:
            if cur_epoch != self._epoch:
                return
            self.mt.record_context(text, reused)
            res_text, res_ms = reused, 0.0
        else:
            if state and state["task"] is not None and not state["task"].done():
                state["task"].cancel()
            try:
                res = await self.mt.translate(
                    text,
                    target_lang=self.config.mt["target_lang"],
                    glossary=self._glossary(),
                    context=self.mt.snapshot_context(),
                    live=True,
                    record=True,
                    compiled_preset=self._compiled_preset(),
                )
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001
                if cur_epoch == self._epoch:
                    self.errors += 1
                    log.warning("mt failed: %r", exc)
                self._final_timing.pop(uid, None)
                return
            if cur_epoch != self._epoch:
                return
            res_text, res_ms = res.text, round(res.latency_ms, 1)
            mt_wait_ms = float(getattr(res, "wait_ms", 0.0))

        timing = self._final_timing.pop(uid, None)
        payload: dict[str, Any] = {
            "type": "translation",
            "id": uid,
            "translation": res_text,
            "mt_ms": res_ms,
        }
        if timing is not None:
            e2e_ms = max(0.0, (time.perf_counter() - timing["started_at"]) * 1000)
            payload["e2e_ms"] = round(e2e_ms, 1)
            self._metrics.record(
                LatencySample(
                    uid=uid,
                    vad_queue_ms=timing["vad_queue_ms"],
                    asr_wait_ms=timing["asr_wait_ms"],
                    asr_ms=timing["asr_ms"],
                    alias_ms=timing["alias_ms"],
                    mt_wait_ms=mt_wait_ms,
                    mt_ms=res_ms,
                    e2e_ms=e2e_ms,
                    ts=time.time(),
                )
            )

        for entry in self.recent:
            if entry["id"] == uid:
                entry["translation"] = res_text
                break
        await self.publish(payload)
