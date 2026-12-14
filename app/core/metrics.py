"""Lightweight per-stage latency ring buffer for live observability."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any


@dataclass
class LatencySample:
    uid: int
    vad_queue_ms: float
    asr_wait_ms: float
    asr_ms: float
    alias_ms: float
    mt_wait_ms: float
    mt_ms: float
    e2e_ms: float
    ts: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.uid,
            "vad_queue_ms": round(self.vad_queue_ms, 1),
            "asr_wait_ms": round(self.asr_wait_ms, 1),
            "asr_ms": round(self.asr_ms, 1),
            "alias_ms": round(self.alias_ms, 1),
            "mt_wait_ms": round(self.mt_wait_ms, 1),
            "mt_ms": round(self.mt_ms, 1),
            "e2e_ms": round(self.e2e_ms, 1),
            "ts": round(self.ts, 3),
        }


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    val = sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac
    return round(val, 1)


class LatencyTracker:
    """Bounded ring buffer keeping the most recent 50 finalized utterances."""

    def __init__(self, maxlen: int = 50) -> None:
        self._samples: deque[LatencySample] = deque(maxlen=maxlen)

    def record(self, sample: LatencySample) -> None:
        self._samples.append(sample)

    def clear(self) -> None:
        self._samples.clear()

    def summary(self) -> dict[str, Any]:
        n = len(self._samples)
        if n == 0:
            return {
                "samples": 0,
                "p50_e2e_ms": 0.0,
                "p95_e2e_ms": 0.0,
                "p50_asr_ms": 0.0,
                "p50_mt_ms": 0.0,
                "last": None,
            }
        e2es = sorted(s.e2e_ms for s in self._samples)
        asrs = sorted(s.asr_ms for s in self._samples)
        mts = sorted(s.mt_ms for s in self._samples)
        return {
            "samples": n,
            "p50_e2e_ms": _percentile(e2es, 0.50),
            "p95_e2e_ms": _percentile(e2es, 0.95),
            "p50_asr_ms": _percentile(asrs, 0.50),
            "p50_mt_ms": _percentile(mts, 0.50),
            "last": self._samples[-1].to_dict(),
        }
