"""M1 regressions: instant same-model switch, pipeline epoch cancellation,
ASR priority isolation, engine watchdog, CompiledPreset/lint, LatencyTracker,
and P2 path/capture guards."""
from __future__ import annotations

import asyncio
import queue
import wave
from pathlib import Path

import httpx
import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from app.audio.capture import FileCapture
from app.core.config import PresetManager
from app.core.glossary import compile_preset, expand_haas_keywords, lint_preset
from app.core.metrics import LatencySample, LatencyTracker
from app.core.paths import vad_model_path
from app.core.pipeline import LivePipeline
from app.core.process_manager import ASRState
from app.services.asr_service import ASRService
from app.services.mt_service import MTResult, apply_glossary_aliases, filter_glossary


class _AliveProc:
    pid = 9999

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


class _DeadProc:
    pid = 8888

    def poll(self):
        return 1

    def wait(self, timeout=None):
        return 1


# ------------------------------------------------ 1 & 2: Instant vs Slow Switch


async def test_same_model_instant_switch_http_and_pipeline(app, ctx, monkeypatch):
    ctx.processes.asr_mode = "en"
    ctx.processes.asr_state = ASRState.READY
    ctx.processes._asr.proc = _AliveProc()
    ctx.pipeline = LivePipeline(
        ctx.config, ctx.processes, ctx.presets, ctx.asr, ctx.mt, ctx.emit
    )
    ctx.pipeline.sync_preset_with_mode()

    killed = []
    monkeypatch.setattr(ctx.processes._asr, "kill", lambda: killed.append(True))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        st = (await client.get("/api/status")).json()
        assert "mode_models" in st
        assert st["mode_models"]["en"] == st["mode_models"]["mixed"]

        resp = await client.post("/api/asr/mode", json={"mode": "mixed"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["instant"] is True
        assert body["switching"] is False
        assert body["asr_mode"] == "mixed"
        assert body["asr_state"] == "ready"
        assert body["pipeline"]["preset"] == ctx.config.asr_mode("mixed")["preset"]
        assert killed == []

    await asyncio.sleep(0)
    await ctx.pipeline.stop()


async def test_cross_model_switch_enters_switching(ctx, monkeypatch):
    ctx.processes.asr_mode = "ja"
    ctx.processes.asr_state = ASRState.READY
    ctx.processes._asr.proc = _AliveProc()

    called = []

    async def fake_do_switch(mode):
        called.append(mode)
        ctx.processes.asr_mode = mode
        ctx.processes.asr_state = ASRState.READY

    monkeypatch.setattr(ctx.processes, "_do_switch", fake_do_switch)
    task = ctx.processes.request_switch("en")
    assert getattr(task, "_instant_switch", False) is False
    assert ctx.processes.asr_state == ASRState.SWITCHING
    await task
    assert called == ["en"]
    assert ctx.processes.asr_state == ASRState.READY


# ------------------------------------------------ 3: Pipeline Epoch Cancellation


async def test_pipeline_epoch_reset_cancels_inflight_mt_and_drops_late(config):
    class _P:
        asr_mode = "en"
        asr_state = ASRState.READY
        mt_ready = True

    class _Presets:
        def exists(self, n):
            return False

        def names(self):
            return []

    started = asyncio.Event()
    cancelled = False

    class _SlowMT:
        def __init__(self):
            self.recorded = []

        def snapshot_context(self):
            return []

        def record_context(self, s, d):
            self.recorded.append((s, d))

        async def translate(self, text, **kw):
            nonlocal cancelled
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled = True
                raise
            return MTResult("late", 1.0)

    events = []

    async def publish(ev):
        events.append(ev)

    mt = _SlowMT()
    pipe = LivePipeline(config, _P(), _Presets(), None, mt, publish)
    task = pipe._track_mt_task(pipe._translate(1, "hello", epoch=pipe._epoch))
    await started.wait()

    old_epoch = pipe._epoch
    pipe.reset_stream_state()
    assert pipe._epoch == old_epoch + 1
    await asyncio.sleep(0.05)

    assert cancelled is True
    assert task.done()
    assert mt.recorded == []
    assert [e for e in events if e.get("type") == "translation"] == []
    await pipe.stop()


# ------------------------------------------------ 4: ASR Priority Isolation


async def test_asr_live_preempts_upload_and_partial_busy_skip(ctx, monkeypatch):
    ctx.processes.asr_state = ASRState.READY
    order: list[str] = []
    upload_started = asyncio.Event()
    release_first = asyncio.Event()

    async def fake_post(url, data=None, files=None):
        fname = files["file"][0]
        if fname == "upload.wav":
            order.append("upload1_start")
            upload_started.set()
            await release_first.wait()
            order.append("upload1_done")
            return httpx.Response(200, json={"text": "uploaded"})
        order.append(fname)
        return httpx.Response(200, json={"text": f"text:{fname}"})

    monkeypatch.setattr(ctx.asr._client, "post", fake_post)
    pcm = np.ones(512, dtype=np.int16)

    # Hold the gate with a queued upload, then enqueue a second upload & a live final
    upload1 = asyncio.create_task(
        ctx.asr.transcribe_upload("upload.wav", b"123", "audio/wav")
    )
    await upload_started.wait()

    # While engine is active, partial draft skips immediately without blocking
    partial = await ctx.asr.transcribe(pcm, is_final=False)
    assert partial.rejected == "busy-skip"
    assert partial.text == ""

    # Queue another upload and a live final while upload1 still holds the gate
    upload2 = asyncio.create_task(
        ctx.asr.transcribe_upload("upload2.wav", b"456", "audio/wav")
    )
    live_final = asyncio.create_task(ctx.asr.transcribe(pcm, is_final=True))
    await asyncio.sleep(0.02)

    release_first.set()
    res1, res2, res_live = await asyncio.gather(upload1, upload2, live_final)
    assert res1.text == "uploaded"
    assert res_live.text == "text:segment.wav"
    assert res2.text == "text:upload2.wav"
    # live_final must execute immediately after upload1_done and before upload2
    assert order == ["upload1_start", "upload1_done", "segment.wav", "upload2.wav"]
    assert not ctx.asr._sem.locked()


# ------------------------------------------------ 5: Watchdog Crash & Stop


async def test_watchdog_detects_crash_recovers_and_stops_cleanly(ctx, monkeypatch):
    events = []

    async def on_ev(ev):
        events.append(ev)

    ctx.processes.on_event = on_ev
    ctx.processes.asr_state = ASRState.READY
    ctx.processes._asr.proc = _DeadProc()

    restarted = []

    async def fake_start_asr(mode):
        restarted.append(mode)
        ctx.processes._asr.proc = _AliveProc()

    async def fake_stop_asr():
        ctx.processes._asr.proc = None

    monkeypatch.setattr(ctx.processes, "_start_asr", fake_start_asr)
    monkeypatch.setattr(ctx.processes, "_stop_asr", fake_stop_asr)

    # Speed up sleep in watchdog & backoff for test determinism
    orig_sleep = asyncio.sleep

    async def fast_sleep(_sec):
        await orig_sleep(0.01)

    monkeypatch.setattr("app.core.process_manager.asyncio.sleep", fast_sleep)

    ctx.processes._stopping = False
    wd = asyncio.create_task(ctx.processes._watchdog_loop())
    ctx.processes._watchdog_task = wd

    for _ in range(30):
        if restarted:
            break
        await orig_sleep(0.01)

    assert restarted == [ctx.processes.asr_mode]
    assert ctx.processes.asr_restarts == 1
    assert ctx.processes.asr_state == ASRState.READY
    assert any(e.get("asr_state") == "error" for e in events)
    assert events[-1].get("asr_state") == "ready"

    await ctx.processes.stop()
    assert ctx.processes._watchdog_task is None
    assert ctx.processes.asr_state == ASRState.STOPPED


# ------------------------------------------------ 6: CompiledPreset & Lint


def test_compiled_preset_parity_and_lint(tmp_path):
    raw = {
        "name": "demo",
        "asr_keywords": ["実況=じっきょう,とつ", "未知词=みちる"],
        "glossary": [
            {"source": "Cartethyia", "target": "卡提希娅", "aliases": ["Cartesia", "ct"]},
            {"source": "実況", "target": "实况"},
            {"source": "buff", "target": "加强"},
            {"source": "BUFF", "target": "增强"},
        ],
    }
    compiled = compile_preset(raw)

    # Haas keyword expansion parity
    assert compiled.haas_keywords_str == "実況=じっきょう,実況=とつ,未知词=みちる"
    assert expand_haas_keywords(raw["asr_keywords"]) == compiled.haas_keywords_str

    # Alias normalization parity with mt_service.apply_glossary_aliases
    sample = "Cartesia and buffer and ct"
    assert compiled.apply_aliases(sample) == apply_glossary_aliases(sample, raw["glossary"])
    assert compiled.apply_aliases(sample) == "Cartethyia and buffer and Cartethyia"

    # Term filtering parity with mt_service.filter_glossary
    pairs = [(g["source"], g["target"]) for g in raw["glossary"]]
    assert compiled.filter_terms("Cartethyia buff 実況", "中文") == filter_glossary(
        "Cartethyia buff 実況", pairs, "中文"
    )
    assert compiled.filter_terms("check buffer", "中文") == []
    assert compiled.filter_terms("Cartethyia", "English") == []

    # Lint diagnostics
    codes = {issue.code for issue in lint_preset(raw["glossary"], raw["asr_keywords"])}
    assert codes == {"orphan_keyword", "short_reading", "short_alias", "dup_source"}

    # PresetManager integration
    pm = PresetManager(tmp_path)
    pm.save("demo", raw["glossary"], raw["asr_keywords"])
    assert pm.compiled("demo").haas_keywords_str == compiled.haas_keywords_str
    assert len(pm.lint("demo")) == 4
    assert pm.list()[0]["lint_warnings"] == 4


# ------------------------------------------------ 7: LatencyTracker


def test_latency_tracker_and_pipeline_status(config):
    tracker = LatencyTracker(maxlen=5)
    assert tracker.summary()["samples"] == 0
    for i, e2e in enumerate((100.0, 200.0, 300.0, 400.0, 500.0), start=1):
        tracker.record(LatencySample(i, 5.0, 1.0, 150.0, 0.2, 1.0, 200.0, e2e, float(i)))
    summary = tracker.summary()
    assert summary["samples"] == 5
    assert summary["p50_e2e_ms"] == 300.0
    assert summary["p95_e2e_ms"] == 480.0
    assert summary["last"]["id"] == 5

    class _P:
        asr_mode = "ja"
        asr_state = ASRState.READY
        mt_ready = True

    class _Presets:
        def exists(self, n):
            return False

        def names(self):
            return []

    async def publish(_ev):
        pass

    pipe = LivePipeline(config, _P(), _Presets(), None, None, publish)
    st = pipe.status()
    assert "latency" in st and st["latency"]["samples"] == 0
    assert "streaming_enabled" in st


# ------------------------------------------------ 8: P2 Path & Capture Fixes


def test_vad_model_path_missing_raises_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.paths.RESOURCE_ROOT", tmp_path / "missing_res")
    monkeypatch.setattr("app.core.paths.APP_ROOT", tmp_path / "missing_app")
    with pytest.raises(FileNotFoundError, match="silero_vad.onnx"):
        vad_model_path(str(tmp_path / "nope.onnx"))


def test_file_capture_flushes_tail_and_rejects_non_pcm16(config, tmp_path):
    # 16-bit WAV with 600 samples (< 2 * 512) must emit 2 frames (tail padded)
    wav16 = tmp_path / "tail.wav"
    with wave.open(str(wav16), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.ones(600, dtype=np.int16) * 100).tobytes())

    q16: queue.Queue = queue.Queue()
    cap = FileCapture(config, wav16, q16)
    cap._run()
    assert q16.qsize() == 2

    # 24-bit WAV must raise ValueError explicitly instead of corrupting samples
    wav24 = tmp_path / "bad24.wav"
    with wave.open(str(wav24), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00\x00" * 512)

    q24: queue.Queue = queue.Queue()
    cap24 = FileCapture(config, wav24, q24)
    with pytest.raises(ValueError, match="16-bit PCM WAV"):
        cap24._run()


# ------------------------------------------------ 9: M3 Preset Read & Quick-Add


async def test_api_preset_get_and_quick_add_merge(app, ctx, tmp_path):
    pm = PresetManager(tmp_path)
    pm.save(
        "demo",
        [{"source": "Cartethyia", "target": "卡提希娅", "aliases": ["Cartesia"]}],
        ["吟霖=いんりん"],
        label="Demo",
    )
    ctx.presets = pm

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r404 = await client.get("/api/preset/nonexistent")
        assert r404.status_code == 404

        r_get = await client.get("/api/preset/demo")
        assert r_get.status_code == 200
        body = r_get.json()
        assert body["name"] == "demo"
        assert len(body["glossary"]) == 1
        assert len(body["lint"]) == 1  # orphan 吟霖=いんりん

        # Merge new alias into existing source + add Haas keyword
        r_merge = await client.post(
            "/api/preset/quick_add",
            json={
                "preset": "demo",
                "source": "Cartethyia",
                "target": "卡提希娅",
                "alias": "Kartethyia, Cartesia",
                "asr_keyword": "吟霖=いんりん",
            },
        )
        assert r_merge.status_code == 200
        assert r_merge.json()["ok"] is True
        aliases = pm.get("demo")["glossary"][0]["aliases"]
        assert aliases == ["Cartesia", "Kartethyia"]

        # Append brand-new term
        r_new = await client.post(
            "/api/preset/quick_add",
            json={
                "preset": "demo",
                "source": "吟霖",
                "target": "吟霖",
                "alias": "",
            },
        )
        assert r_new.status_code == 200
        assert r_new.json()["lint"] == []  # orphan resolved!
        assert len(pm.get("demo")["glossary"]) == 2
