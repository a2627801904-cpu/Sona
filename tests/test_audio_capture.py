"""Audio-layer boundary regressions (P2-4 device storm, resampler continuity)."""
from __future__ import annotations

import numpy as np

from app.audio.capture import _Resampler, LoopbackCapture


def test_resampler_48k_to_16k_length_and_continuity():
    r = _Resampler(48000, 16000)
    t = np.arange(48000) / 48000.0
    sig = (0.4 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    out = []
    for block in np.array_split(sig, len(sig) // 4096):
        out.append(r.process(block))
    merged = np.concatenate(out)
    # 1s @48k -> ~16000 samples (block-edge pre-roll keeps it bounded)
    assert 15900 <= len(merged) <= 16100
    # spectral sanity: dominant frequency still ~440 Hz
    spec = np.abs(np.fft.rfft(merged))
    freqs = np.fft.rfftfreq(len(merged), 1 / 16000)
    peak = freqs[int(np.argmax(spec))]
    assert abs(peak - 440) < 10


def test_resampler_44100_no_crash():
    r = _Resampler(44100, 16000)
    total = 0
    for _ in range(50):
        total += len(r.process(np.zeros(4096, dtype=np.float32)))
    assert total > 0


def test_resampler_same_rate_passthrough():
    r = _Resampler(16000, 16000)
    block = np.ones(512, dtype=np.float32)
    assert np.array_equal(r.process(block), block)


def test_pick_device_exception_does_not_propagate(monkeypatch):
    """P2-4: a device-enumeration storm must return None, not kill the thread."""
    cap = LoopbackCapture.__new__(LoopbackCapture)
    cap.device_name = ""

    def boom():
        raise OSError("no audio devices")

    monkeypatch.setattr("app.audio.capture.list_loopback_devices", boom)
    assert cap._pick_device() is None  # no exception escapes


def test_pick_device_empty_list(monkeypatch):
    cap = LoopbackCapture.__new__(LoopbackCapture)
    cap.device_name = "whatever"
    monkeypatch.setattr("app.audio.capture.list_loopback_devices", lambda: [])
    assert cap._pick_device() is None