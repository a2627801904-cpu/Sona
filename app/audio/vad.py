"""Game-stream oriented dual-track VAD.

Track A (monitoring): 250-3500 Hz Butterworth band-pass -> Silero VAD on CPU.
                      It only decides where speech starts and ends.
Track B (ASR):        the untouched 16 kHz PCM is buffered and sliced by the
                      boundaries track A found, so the recogniser still sees
                      the original audio.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import onnxruntime as ort
from scipy.signal import butter, sosfilt

log = logging.getLogger("livesub.vad")


class SileroVAD:
    """CPU Silero VAD (onnxruntime), zero VRAM.

    The v5 ONNX graph expects every 512-sample chunk to be prefixed with the
    last 64 samples of the previous chunk; without that context it returns a
    constant ~0.03 for any audio.
    """

    CONTEXT = 64

    def __init__(self, model_path: Path, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)
        self._sr = np.array(sample_rate, dtype=np.int64)

    def reset(self) -> None:
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(self.CONTEXT, dtype=np.float32)

    def probability(self, frame: np.ndarray) -> float:
        samples = frame.reshape(-1).astype(np.float32)
        window = np.concatenate([self.context, samples]).reshape(1, -1)
        out, self.state = self.session.run(
            None,
            {"input": window, "state": self.state, "sr": self._sr},
        )
        self.context = samples[-self.CONTEXT :].copy()
        return float(out[0][0])


@dataclass
class VADStats:
    frames: int = 0
    segments: int = 0
    dropped_short: int = 0
    forced_cuts: int = 0
    last_prob: float = 0.0
    extra: dict = field(default_factory=dict)


@dataclass
class Segment:
    """One VAD slice. Partials are growing snapshots of the SAME utterance
    (same id, increasing rev); the final slice closes it (is_final=True)."""

    id: int
    rev: int
    is_final: bool
    pcm: np.ndarray


class DualTrackVAD:
    def __init__(
        self,
        model_path: Path,
        sample_rate: int = 16000,
        frame_samples: int = 512,
        pre_roll_sec: float = 0.25,
        threshold: float = 0.55,
        min_speech_sec: float = 0.30,
        silence_timeout_sec: float = 0.50,
        max_segment_sec: float = 6.0,
        force_cut_window_sec: float = 0.8,
        bandpass_low_hz: float = 250.0,
        bandpass_high_hz: float = 3500.0,
        on_segment: Callable[[np.ndarray], None] | None = None,
        on_partial: Callable[[Segment], None] | None = None,
        partial_interval_sec: float = 0.45,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.frame_sec = frame_samples / sample_rate
        self.threshold = threshold
        self.on_segment = on_segment
        self.on_partial = on_partial
        self.partial_interval_sec = float(partial_interval_sec)
        self._partial_interval_frames = max(1, round(self.partial_interval_sec / self.frame_sec))
        self._utterance_id = 0
        self._rev = 0
        self._last_partial_len = 0
        self._final_end_len = 0  # frames already emitted as final (force-cut)

        self.pre_roll_frames = max(1, round(pre_roll_sec / self.frame_sec))
        self.min_speech_frames = max(1, round(min_speech_sec / self.frame_sec))
        self.silence_frames = max(1, round(silence_timeout_sec / self.frame_sec))
        self.max_segment_frames = max(2, round(max_segment_sec / self.frame_sec))
        self.cut_window_frames = max(2, round(force_cut_window_sec / self.frame_sec))

        self._sos = butter(
            4, [bandpass_low_hz, bandpass_high_hz], btype="bandpass",
            fs=sample_rate, output="sos",
        )
        self._filter_state = np.zeros((self._sos.shape[0], 2), dtype=np.float64)
        self._silero = SileroVAD(model_path, sample_rate)

        self._pre_roll: deque[tuple[np.ndarray, np.ndarray, bool]] = deque(
            maxlen=self.pre_roll_frames
        )
        # entries are (raw int16 frame, band-passed float frame, is_speech)
        self._buffer: list[tuple[np.ndarray, np.ndarray, bool]] = []
        self._silence_run = 0
        self.in_speech = False
        self.stats = VADStats()

    # ------------------------------------------------------------------ tuning

    def set_threshold(self, value: float) -> None:
        self.threshold = min(0.95, max(0.05, float(value)))
        log.info("vad threshold -> %.2f", self.threshold)

    def set_partial_interval(self, seconds: float) -> None:
        self.partial_interval_sec = max(0.2, float(seconds))
        self._partial_interval_frames = max(1, round(self.partial_interval_sec / self.frame_sec))

    def reset(self) -> None:
        self._pre_roll.clear()
        self._buffer.clear()
        self._silence_run = 0
        self.in_speech = False
        self._rev = 0
        self._last_partial_len = 0
        self._final_end_len = 0
        self._filter_state = np.zeros((self._sos.shape[0], 2), dtype=np.float64)
        self._silero.reset()

    # ------------------------------------------------------------------ core

    def _emit(self, entries: list[tuple[np.ndarray, np.ndarray, bool]]) -> None:
        if not entries:
            return
        pcm = np.concatenate([e[0] for e in entries])
        self.stats.segments += 1
        if self.on_segment is not None:
            if self.on_partial is not None:
                # streaming consumers need the utterance identity on finals too
                self._rev += 1
                self.on_segment(Segment(self._utterance_id, self._rev, True, pcm))
            else:
                self.on_segment(pcm)

    def _maybe_partial(self) -> None:
        """Emit a growing snapshot of the current utterance every interval.

        After a force-cut the snapshot only covers the frames not yet emitted
        as final, so the draft always belongs to the still-open tail segment.
        """
        if self.on_partial is None or not self._buffer:
            return
        grown = len(self._buffer) - max(self._last_partial_len, self._final_end_len)
        if grown < self._partial_interval_frames:
            return
        pcm = np.concatenate([e[0] for e in self._buffer[self._final_end_len :]])
        self._rev += 1
        self._last_partial_len = len(self._buffer)
        self.on_partial(Segment(self._utterance_id, self._rev, False, pcm))

    def _speech_frames(self, entries: list[tuple[np.ndarray, np.ndarray, bool]]) -> int:
        return sum(1 for e in entries if e[2])

    def _force_cut(self) -> None:
        """Split at the quietest frame of the last ``force_cut_window_sec``."""
        window = self._buffer[-self.cut_window_frames :]
        if len(window) < 2:
            self._emit(self._buffer)
            self._buffer = []
            self._final_end_len = 0
            self._last_partial_len = 0
            self._new_utterance()
            return
        rms = [float(np.sqrt(np.mean(e[1].astype(np.float64) ** 2))) for e in window]
        offset = len(self._buffer) - len(window)
        cut = offset + int(np.argmin(rms))
        cut = max(1, min(cut, len(self._buffer) - 1))
        self._emit(self._buffer[:cut])
        self._buffer = self._buffer[cut:]
        # BUG FIX: the tail is a NEW utterance — keeping the old id made the
        # HUD/Web lock the row at the first final (rev=1<<30) and reject every
        # subsequent draft of the tail, killing streaming after ~2 lines.
        self._new_utterance()
        self.stats.forced_cuts += 1

    def _new_utterance(self) -> None:
        """Allocate a fresh utterance identity for the still-open tail."""
        self._utterance_id += 1
        self._rev = 0
        self._final_end_len = 0
        self._last_partial_len = 0

    def process(self, frame: np.ndarray) -> None:
        """Feed one 16 kHz mono int16 frame of ``frame_samples`` samples."""
        self.stats.frames += 1

        raw = frame.astype(np.int16, copy=False)
        samples = raw.astype(np.float32) / 32768.0
        filtered, self._filter_state = sosfilt(
            self._sos, samples, zi=self._filter_state
        )
        filtered = filtered.astype(np.float32)

        prob = self._silero.probability(filtered)
        self.stats.last_prob = prob
        is_speech = prob >= self.threshold

        if not self.in_speech:
            self._pre_roll.append((raw, filtered, is_speech))
            if is_speech:
                self.in_speech = True
                self._utterance_id += 1
                self._rev = 0
                self._last_partial_len = 0
                self._final_end_len = 0
                self._buffer = list(self._pre_roll)
                self._pre_roll.clear()
                self._silence_run = 0
            return

        self._buffer.append((raw, filtered, is_speech))
        self._silence_run = 0 if is_speech else self._silence_run + 1

        if self._silence_run >= self.silence_frames:
            if self._speech_frames(self._buffer) >= self.min_speech_frames:
                self._emit(self._buffer)
            else:
                self.stats.dropped_short += 1
            self._buffer = []
            self._silence_run = 0
            self.in_speech = False
            return

        if len(self._buffer) >= self.max_segment_frames:
            self._force_cut()
            return

        self._maybe_partial()
