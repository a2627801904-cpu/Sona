"""speech.cpp ASR client.

Parameter rules below are the ones verified against speech.cpp 0.15.0 in the
phase 1 smoke test; they are deliberately strict because the two models accept
different arguments and reject anything they do not know.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import wave
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np

from app.core.config import Config, PresetManager
from app.core.glossary import expand_haas_keywords
from app.core.process_manager import ProcessManager
from app.services.mt_service import PriorityGate

log = logging.getLogger("livesub.asr")

_WORD_RE = re.compile(r"[0-9A-Za-z\u3040-\u30ff\u4e00-\u9fff]")
_LEADING_LANG = re.compile(r"^\s*language\s+[A-Za-z\-]+\s*[:：]?\s*", re.IGNORECASE)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass
class ASRResult:
    text: str
    language: str
    latency_ms: float
    raw: str = ""
    rejected: str = ""
    wait_ms: float = 0.0


def clean_text(raw: str) -> str:
    text = raw.strip()
    text = _THINK.sub("", text)
    text = text.replace("<asr_text>", "").replace("</asr_text>", "")
    text = _LEADING_LANG.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _is_periodic(text: str, min_repeats: int = 6, max_period: int = 8) -> bool:
    compact = re.sub(r"\s+", "", text)
    n = len(compact)
    for period in range(1, max_period + 1):
        repeats = n // period
        if repeats >= min_repeats and compact[:period] * repeats == compact[: period * repeats]:
            return True
    return False


def repetition_reason(text: str) -> str:
    """Return a reason when the text looks like a hallucination, else ""."""
    if not text:
        return "empty"
    if not _WORD_RE.search(text):
        return "punctuation-only"

    tokens = text.split()
    if len(tokens) >= 6:
        run = 1
        for i in range(1, len(tokens)):
            if tokens[i] == tokens[i - 1] and len(tokens[i]) <= 16:
                run += 1
                if run >= 6:
                    return "token-repeat"
            else:
                run = 1

    if _is_periodic(text):
        return "periodic-repeat"
    return ""


def pcm_to_wav(pcm16: np.ndarray | bytes, sample_rate: int = 16000) -> bytes:
    data = pcm16.tobytes() if isinstance(pcm16, np.ndarray) else pcm16
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(data)
    return buf.getvalue()


class ASRService:
    def __init__(
        self,
        config: Config,
        processes: ProcessManager,
        presets: PresetManager,
    ) -> None:
        self.config = config
        self.processes = processes
        self.presets = presets
        # Local engines must never go through the system proxy.
        self._client = httpx.AsyncClient(trust_env=False, timeout=60.0)
        # Keep _sem for upload serialization & existing test hooks; _gate arbitrates
        # live subtitles ahead of background uploads on the single Vulkan engine.
        self._sem = asyncio.Semaphore(1)
        self._gate = PriorityGate(1)

    async def close(self) -> None:
        await self._client.aclose()

    def _build_fields(
        self, mode_cfg: Any, preset_name: str | None
    ) -> dict[str, Any]:
        fields: dict[str, Any] = {"model": mode_cfg["http_model"]}

        language = mode_cfg.get("language") or "auto"
        fields["language"] = language

        transcript_mode = mode_cfg.get("transcript_mode") or ""
        if transcript_mode:
            fields["transcript_mode"] = transcript_mode

        # Only Haas accepts keywords; sending it to Cohere is an error.
        # speech.cpp v0.15.0 black-box verified: the HTTP form field is
        # ``keywords[]`` but the value must be ONE comma-separated string —
        # repeated keywords[] fields (httpx list encoding) are silently
        # ignored by the server. Bare ``keywords`` is rejected with 400.
        if mode_cfg.get("use_keywords") and preset_name:
            if hasattr(self.presets, "compiled"):
                kw_str = self.presets.compiled(preset_name).haas_keywords_str
            else:
                preset = self.presets.get(preset_name)
                kw_str = expand_haas_keywords(preset["asr_keywords"])
            if kw_str:
                fields["keywords[]"] = kw_str

        if self.config.asr.get("noise_reduction"):
            fields["noise_reduction"] = "true"

        # chunking_strategy stays off: the local dual-track VAD already segments.
        return fields

    async def transcribe(
        self,
        pcm16: np.ndarray | bytes,
        mode: str | None = None,
        preset_name: str | None = None,
        sample_rate: int = 16000,
        is_final: bool = True,
    ) -> ASRResult:
        self.processes.require_asr_ready()
        mode_key = mode or self.processes.asr_mode
        mode_cfg = self.config.asr_mode(mode_key)
        preset_name = preset_name or mode_cfg.get("preset")

        if not is_final and self._gate.active > 0:
            return ASRResult("", mode_cfg.get("language", "auto"), 0.0, "", "busy-skip")

        fields = self._build_fields(mode_cfg, preset_name)
        wav = pcm_to_wav(pcm16, sample_rate)
        url = f"{self.processes._asr.base_url}/v1/audio/transcriptions"  # noqa: SLF001

        wait_start = time.perf_counter()
        await self._gate.acquire(live=True)
        wait_ms = (time.perf_counter() - wait_start) * 1000
        try:
            started = time.perf_counter()
            resp = await self._client.post(
                url,
                data=fields,
                files={"file": ("segment.wav", wav, "audio/wav")},
            )
            latency = (time.perf_counter() - started) * 1000
        finally:
            self._gate.release()

        if resp.status_code != 200:
            raise RuntimeError(f"ASR HTTP {resp.status_code}: {resp.text[:300]}")

        payload = resp.json()
        raw = payload.get("text", "")
        text = clean_text(raw)
        reason = repetition_reason(text)
        if reason:
            log.debug("asr rejected (%s): %r", reason, text[:120])
            return ASRResult(
                "", mode_cfg.get("language", "auto"), latency, raw, reason, wait_ms=wait_ms
            )

        return ASRResult(
            text, mode_cfg.get("language", "auto"), latency, raw, wait_ms=wait_ms
        )

    async def transcribe_segment(
        self,
        pcm16: np.ndarray | bytes,
        mode: str | None = None,
        preset_name: str | None = None,
        is_final: bool = True,
        sample_rate: int = 16000,
    ) -> ASRResult:
        return await self.transcribe(
            pcm16,
            mode=mode,
            preset_name=preset_name,
            sample_rate=sample_rate,
            is_final=is_final,
        )

    async def transcribe_upload(
        self,
        filename: str,
        content: bytes,
        content_type: str,
        mode: str | None = None,
        preset_name: str | None = None,
        language: str | None = None,
        response_format: str | None = None,
    ) -> ASRResult:
        """Forward an already encoded audio file, keeping the frozen parameters."""
        self.processes.require_asr_ready()
        mode_key = mode or self.processes.asr_mode
        mode_cfg = self.config.asr_mode(mode_key)
        preset_name = preset_name or mode_cfg.get("preset")

        fields = self._build_fields(mode_cfg, preset_name)
        if language:
            fields["language"] = language
        if response_format and response_format != "json":
            fields["response_format"] = response_format

        url = f"{self.processes._asr.base_url}/v1/audio/transcriptions"  # noqa: SLF001
        async with self._sem:
            wait_start = time.perf_counter()
            await self._gate.acquire(live=False)
            wait_ms = (time.perf_counter() - wait_start) * 1000
            try:
                started = time.perf_counter()
                resp = await self._client.post(
                    url,
                    data=fields,
                    files={"file": (filename, content, content_type)},
                )
                latency = (time.perf_counter() - started) * 1000
            finally:
                self._gate.release()

        if resp.status_code != 200:
            raise RuntimeError(f"ASR HTTP {resp.status_code}: {resp.text[:300]}")

        if response_format == "text":
            text = clean_text(resp.text)
        else:
            text = clean_text(resp.json().get("text", ""))

        reason = repetition_reason(text)
        if reason:
            log.debug("asr upload rejected (%s): %r", reason, text[:120])
            return ASRResult("", fields["language"], latency, text, reason, wait_ms=wait_ms)
        return ASRResult(text, fields["language"], latency, text, wait_ms=wait_ms)
