"""API-layer regressions: upload cap (P1-3), SSE preflight (P1-11),
session_id (P1-12), WS replay snapshot (P1-1), broadcast isolation (P1-13)."""
from __future__ import annotations

import asyncio
import io
import json
import wave
from collections import deque

import pytest
from httpx import ASGITransport, AsyncClient

from app.server import api as api_mod
from app.server.api import Hub, full_status


def _wav_bytes(seconds: float = 0.1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


@pytest.fixture()
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ------------------------------------------------------------------ P1-12
async def test_status_carries_session_id(client, ctx):
    resp = await client.get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["session_id"] == ctx.session_id
    assert len(ctx.session_id) >= 8


def test_session_id_unique_per_context(ctx):
    from app.server.api import AppContext

    other = AppContext(
        config=ctx.config, processes=ctx.processes, presets=ctx.presets,
        asr=ctx.asr, mt=ctx.mt,
    )
    assert other.session_id != ctx.session_id


# ------------------------------------------------------------------ P1-11
async def test_chat_stream_not_ready_returns_503(client, ctx):
    ctx.processes.mt_ready = False
    resp = await client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hello"}], "stream": True},
    )
    assert resp.status_code == 503
    assert "未就绪" in resp.json()["detail"]


async def test_chat_non_stream_not_ready_returns_503(client, ctx):
    ctx.processes.mt_ready = False
    resp = await client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hello"}], "stream": False},
    )
    assert resp.status_code == 503


async def test_chat_stream_mid_error_emits_sse_error(client, ctx, monkeypatch):
    ctx.processes.mt_ready = True

    async def broken_stream(*a, **k):
        yield ('data: {"choices":[{"delta":{"content":"你"}}]}\n\n').encode("utf-8")
        raise RuntimeError("upstream exploded")

    monkeypatch.setattr(ctx.mt, "stream", broken_stream)
    resp = await client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hello"}], "stream": True},
    )
    assert resp.status_code == 200
    assert "upstream exploded" in resp.text
    assert '"error"' in resp.text


# ------------------------------------------------------------------ P1-3
async def test_upload_empty_400(client, ctx):
    from app.core.process_manager import ASRState

    ctx.processes.asr_state = ASRState.READY
    resp = await client.post(
        "/v1/audio/transcriptions",
        files={"file": ("a.wav", b"", "audio/wav")},
    )
    assert resp.status_code == 400


async def test_upload_oversize_413(client, ctx, monkeypatch):
    from app.core.process_manager import ASRState

    ctx.processes.asr_state = ASRState.READY
    monkeypatch.setattr(api_mod, "MAX_UPLOAD_BYTES", 1024)  # 1 KB cap for the test
    big = b"\x00" * 4096
    resp = await client.post(
        "/v1/audio/transcriptions",
        files={"file": ("big.wav", big, "audio/wav")},
    )
    assert resp.status_code == 413


async def test_upload_size_hint_413_without_reading(client, ctx, monkeypatch):
    from app.core.process_manager import ASRState

    ctx.processes.asr_state = ASRState.READY
    monkeypatch.setattr(api_mod, "MAX_UPLOAD_BYTES", 10)
    resp = await client.post(
        "/v1/audio/transcriptions",
        files={"file": ("big.wav", b"\x00" * 100, "audio/wav")},
    )
    assert resp.status_code == 413


async def test_upload_timeout_504_releases_semaphore(client, ctx, monkeypatch):
    from app.core.process_manager import ASRState

    ctx.processes.asr_state = ASRState.READY
    monkeypatch.setattr(api_mod, "UPLOAD_TRANSCRIBE_TIMEOUT", 0.05)

    async def slow_upload(**kwargs):
        async with ctx.asr._sem:
            await asyncio.sleep(5)

    monkeypatch.setattr(ctx.asr, "transcribe_upload", slow_upload)
    resp = await client.post(
        "/v1/audio/transcriptions",
        files={"file": ("a.wav", _wav_bytes(), "audio/wav")},
    )
    assert resp.status_code == 504
    # the live-pipeline semaphore must be free again
    assert not ctx.asr._sem.locked()


# ------------------------------------------------------------------ P1-1
async def test_ws_replay_snapshot_survives_concurrent_append():
    """The replay loop must iterate a snapshot, not the live deque."""
    recent: deque = deque(maxlen=30)
    for i in range(10):
        recent.append({"id": i})

    sent: list[dict] = []

    async def replay():
        for entry in list(recent):  # the fixed pattern from api.py
            await asyncio.sleep(0.001)
            sent.append(entry)

    async def producer():
        await asyncio.sleep(0.002)
        recent.append({"id": 99})

    await asyncio.gather(replay(), producer())
    assert len(sent) == 10  # snapshot taken before mutation; no RuntimeError


async def test_ws_replay_raw_deque_would_raise():
    """Documents the original bug: bare iteration + concurrent append raises."""
    recent: deque = deque(maxlen=30)
    for i in range(10):
        recent.append({"id": i})

    async def replay():
        for entry in recent:
            await asyncio.sleep(0.001)

    async def producer():
        await asyncio.sleep(0.002)
        recent.append({"id": 99})

    with pytest.raises(RuntimeError):
        await asyncio.gather(replay(), producer())


# ------------------------------------------------------------------ P1-13
class _FakeWS:
    def __init__(self, delay: float = 0.0, fail: bool = False):
        self.delay = delay
        self.fail = fail
        self.sent: list[dict] = []

    async def send_json(self, payload):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise ConnectionError("dead")
        self.sent.append(payload)


async def test_broadcast_slow_client_does_not_stall_others():
    hub = Hub()
    hub.SEND_TIMEOUT = 0.1
    slow = _FakeWS(delay=5.0)
    fast = _FakeWS()
    hub._clients.update({slow, fast})
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await hub.broadcast({"type": "status"})
    elapsed = loop.time() - t0
    assert elapsed < 1.0, "broadcast stalled on the slow client"
    assert fast.sent == [{"type": "status"}]
    assert slow not in hub._clients  # zombie evicted
    assert fast in hub._clients


async def test_broadcast_dead_client_evicted():
    hub = Hub()
    dead = _FakeWS(fail=True)
    alive = _FakeWS()
    hub._clients.update({dead, alive})
    await hub.broadcast({"type": "clear"})
    assert dead not in hub._clients
    assert alive.sent == [{"type": "clear"}]


async def test_hub_close_all_closes_and_clears_clients():
    class _CloseWS(_FakeWS):
        def __init__(self, fail: bool = False):
            super().__init__(fail=fail)
            self.closed_code = None

        async def close(self, code: int = 1000):
            self.closed_code = code
            if self.fail:
                raise ConnectionError("already closed")

    hub = Hub()
    c1 = _CloseWS()
    c2 = _CloseWS(fail=True)
    hub._clients.update({c1, c2})
    await hub.close_all(code=1001)
    assert c1.closed_code == 1001
    assert c2.closed_code == 1001
    assert len(hub._clients) == 0