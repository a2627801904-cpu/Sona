"""Streaming overhaul regressions: VAD progressive snapshots, single-slot
draft scheduling with rev-ordering + MT history isolation, preset save +
hot reload."""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest
import yaml

from app.audio.vad import DualTrackVAD, Segment
from app.core.config import PresetManager


# ---------------------------------------------------------------- VAD snapshots

def _make_vad(tmp_path, on_partial, interval=0.45):
    """DualTrackVAD with a stubbed Silero (always speech) — pure boundary logic."""
    vad = DualTrackVAD.__new__(DualTrackVAD)
    from collections import deque
    from scipy.signal import butter
    from app.audio.vad import VADStats

    vad.sample_rate = 16000
    vad.frame_samples = 512
    vad.frame_sec = 512 / 16000
    vad.threshold = 0.55
    vad.on_segment = lambda seg: None
    vad.on_partial = on_partial
    vad.partial_interval_sec = interval
    vad._partial_interval_frames = max(1, round(interval / vad.frame_sec))
    vad._utterance_id = 0
    vad._rev = 0
    vad._last_partial_len = 0
    vad._final_end_len = 0
    vad.pre_roll_frames = 8
    vad.min_speech_frames = 9
    vad.silence_frames = 14
    vad.max_segment_frames = 203
    vad.cut_window_frames = 25
    vad._sos = butter(4, [250, 3500], btype="bandpass", fs=16000, output="sos")
    vad._filter_state = np.zeros((vad._sos.shape[0], 2), dtype=np.float64)

    class _Stub:
        def probability(self, frame):
            return 0.9
    vad._silero = _Stub()
    vad._pre_roll = deque(maxlen=vad.pre_roll_frames)
    vad._buffer = []
    vad._silence_run = 0
    vad.in_speech = False
    vad.stats = VADStats()
    return vad


def test_vad_progressive_snapshots(tmp_path):
    got: list[Segment] = []
    vad = _make_vad(tmp_path, got.append, interval=0.45)
    vad._silero.probability = lambda frame: 0.9  # force speech
    frame = (np.ones(512, dtype=np.int16) * 1000)
    # 2s of speech → expect ~4 growing snapshots (0.45s cadence)
    for _ in range(int(2.0 / 0.032)):
        vad.process(frame)
    assert len(got) >= 3
    # same utterance id, strictly increasing rev, growing PCM
    assert len({s.id for s in got}) == 1
    assert all(s.rev == i + 1 for i, s in enumerate(got))
    assert all(not s.is_final for s in got)
    assert all(got[i].pcm.size < got[i + 1].pcm.size for i in range(len(got) - 1))
    # final closes the same id with a higher rev
    finals: list[Segment] = []
    vad.on_segment = finals.append
    vad._silero.probability = lambda frame: 0.0  # silence → final
    for _ in range(20):
        vad.process(frame)
    assert finals and finals[0].is_final
    assert finals[0].id == got[0].id
    assert finals[0].rev > got[-1].rev


def test_vad_cohere_interval(tmp_path):
    got: list[Segment] = []
    vad = _make_vad(tmp_path, got.append, interval=0.80)
    vad._silero.probability = lambda frame: 0.9
    frame = np.ones(512, dtype=np.int16) * 1000
    for _ in range(int(2.0 / 0.032)):
        vad.process(frame)
    # 0.8s cadence over 2s → 2 snapshots, fewer than the 0.45s cadence
    assert 1 <= len(got) <= 3


# ------------------------------------------------- pipeline slot / rev / history

class _FakeASR:
    def __init__(self):
        self.calls = []

    async def transcribe(self, pcm, mode=None, preset_name=None):
        from app.services.asr_service import ASRResult

        text = f"t{pcm.size}"
        self.calls.append(text)
        return ASRResult(text, "ja", 1.0)


class _FakeMT:
    def __init__(self):
        self.recorded = []
        self.context = []

    def snapshot_context(self):
        return list(self.context)

    def record_context(self, src, dst):
        self.recorded.append((src, dst))
        self.context.append((src, dst))

    async def translate(self, text, **kw):
        from app.services.mt_service import MTResult

        if kw.get("record"):
            self.record_context(text, f"zh:{text}")
        return MTResult(f"zh:{text}", 1.0)


def _pipeline(config, monkeypatch):
    from app.core.pipeline import LivePipeline
    from app.core.process_manager import ASRState

    class _P:
        asr_mode = "jp"
        asr_state = ASRState.READY
        mt_ready = True

    class _Presets:
        def exists(self, n): return True
        def names(self): return ["p"]
        def get(self, n): return {"glossary": [], "asr_keywords": []}

    events = []

    async def publish(ev):
        events.append(ev)

    cfg = config
    cfg._data["streaming"] = {"enabled": True, "draft_mt_interval": 0.0, "draft_mt_min_growth": 2}
    pipe = LivePipeline(cfg, _P(), _Presets(), _FakeASR(), _FakeMT(), publish)
    return pipe, events


async def test_single_slot_overwrite_and_stale_drop(config, monkeypatch):
    pipe, events = _pipeline(config, monkeypatch)
    pipe._loop = asyncio.get_running_loop()
    pipe._partial_event = asyncio.Event()
    pcm = np.ones(512, dtype=np.int16)
    # three drafts arrive before any consumption → only newest survives
    for rev in (1, 2, 3):
        pipe._enqueue_segment(Segment(7, rev, False, pcm * rev))
    assert pipe._latest_partial is not None and pipe._latest_partial.rev == 3
    # stale rev after publish is dropped
    pipe._published_rev[7] = 3
    pipe._enqueue_segment(Segment(7, 2, False, pcm))
    assert pipe._latest_partial.rev == 3
    # final invalidates the pending draft and queues
    pipe._enqueue_segment(Segment(7, 4, True, pcm))
    assert pipe._latest_partial is None
    assert pipe._asr_queue.qsize() == 1


async def test_draft_mt_never_records_history(config, monkeypatch):
    pipe, events = _pipeline(config, monkeypatch)
    pipe._loop = asyncio.get_running_loop()
    pipe._partial_event = asyncio.Event()
    # draft translate path
    pipe._maybe_draft_translate(1, 1, "hello")
    await asyncio.sleep(0.05)
    assert pipe.mt.recorded == []  # 硬约束：草稿不写历史
    partials = [e for e in events if e["type"] == "translation_partial"]
    assert partials and partials[0]["translation"] == "zh:hello"
    # final with identical text reuses the draft translation AND records once
    pipe._final_texts[1] = "hello"
    await pipe._translate(1, "hello")
    assert pipe.mt.recorded == [("hello", "zh:hello")]
    finals = [e for e in events if e["type"] == "translation"]
    assert finals and finals[0]["translation"] == "zh:hello"
    assert finals[0]["mt_ms"] == 0.0  # reused, no second engine call


# ------------------------------------------------------- preset save + reload

def test_preset_save_atomic_and_hot_reload(tmp_path):
    presets = PresetManager(tmp_path)
    (tmp_path / "game.yaml").write_text(yaml.safe_dump({
        "name": "game", "label": "游戏", "description": "keep me",
        "default_target_lang": "中文",
        "asr_keywords": ["実況=じっきょう"],
        "glossary": [{"source": "rotate", "target": "轮换"}],
    }, allow_unicode=True), encoding="utf-8")
    presets.reload()
    path = presets.save(
        "game",
        [{"source": "buff", "target": "加强"}, {"source": " ", "target": "x"}],
        ["推し=おし", "  "],
    )
    # atomic write landed, blank rows dropped, metadata preserved
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert raw["description"] == "keep me"
    assert raw["glossary"] == [{"source": "buff", "target": "加强"}]
    assert raw["asr_keywords"] == ["推し=おし"]
    assert not (tmp_path / "game.yaml.tmp").exists()
    # in-memory cache hot-reloaded → next sentence uses the new terms
    assert presets.get("game")["glossary"][0]["source"] == "buff"
    assert presets.get("game")["asr_keywords"] == ["推し=おし"]
    # unsafe names rejected
    with pytest.raises(ValueError):
        presets.save("../evil", [], [])


def test_preset_delete(tmp_path):
    presets = PresetManager(tmp_path)
    for n in ("a", "b"):
        presets.save(n, [{"source": "x", "target": "y"}], [])
    assert presets.count() == 2
    presets.delete("a")
    assert not (tmp_path / "a.yaml").exists()
    assert not presets.exists("a") and presets.exists("b")
    # last preset protected
    with pytest.raises(ValueError):
        presets.delete("b")
    # unknown / unsafe rejected
    with pytest.raises(ValueError):
        presets.delete("nope")
    with pytest.raises(ValueError):
        presets.delete("../b")

def test_force_cut_allocates_new_utterance(tmp_path):
    """Regression: after a 6s force-cut the tail MUST get a fresh utterance id.

    Old bug: tail kept the same id; the HUD locked that row at the first
    final (rev=1<<30) and rejected every tail draft — streaming died after
    ~2 lines of continuous speech.
    """
    parts: list[Segment] = []
    finals: list[Segment] = []
    vad = _make_vad(tmp_path, parts.append, interval=0.45)
    vad.on_segment = finals.append
    vad._silero.probability = lambda frame: 0.9  # 连续说话不停顿
    frame = np.ones(512, dtype=np.int16) * 1000
    # 15s 连续语音 → 至少 2 次 6s 强切
    for _ in range(int(15 / 0.032)):
        vad.process(frame)
    assert vad.stats.forced_cuts >= 2
    # 每个 final 的 id 互不相同（尾段是新句）
    final_ids = [s.id for s in finals]
    assert len(final_ids) == len(set(final_ids)), final_ids
    # 强切后的草稿 id 跟随新句，且 rev 从 1 重新计
    for i, fin in enumerate(finals[:-1]):
        tail_parts = [p for p in parts if p.id == finals[i + 1].id]
        assert tail_parts, "尾段没有草稿"
        assert tail_parts[0].rev == 1
        assert all(p.id != fin.id for p in tail_parts)
