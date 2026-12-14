"""FastAPI LAN gateway.

One process serves everything the phone and third-party clients need:

* ``/ws/subtitles``            companion subtitle stream
* ``/api/translate``           minimal REST translation
* ``/v1/chat/completions``     OpenAI-compatible proxy (system role stripped)
* ``/v1/audio/transcriptions`` ASR proxy with optional one-step translation
* ``/api/*``                   status, hot-swap, preset, VAD and device control
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import qrcode
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.audio.capture import list_loopback_devices
from app.core.config import Config, PresetManager
from app.core.glossary import merge_quick_term
from app.core.paths import static_dir
from app.core.pipeline import LivePipeline
from app.core.process_manager import (
    EngineUnavailable,
    ProcessManager,
    SwitchInProgress,
)
from app.services.asr_service import ASRService
from app.services.mt_service import (
    MTService,
    apply_glossary_aliases,
    filter_glossary,
    is_chinese_target,
    looks_chinese,
)

log = logging.getLogger("livesub.api")

STATIC_DIR = static_dir()

# --------------------------------------------------------------------- context


@dataclass
class AppContext:
    config: Config
    processes: ProcessManager
    presets: PresetManager
    asr: ASRService
    mt: MTService
    pipeline: LivePipeline | None = None
    lan_ip: str = "127.0.0.1"
    port: int = 8000
    hub: "Hub" = field(default_factory=lambda: Hub())
    ui_sink: Callable[[dict[str, Any]], None] | None = None
    # P1-12: unique per gateway process; clients reset subtitle maps when it
    # changes (utterance ids restart from 1 after a PC restart).
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def auth_token(self) -> str:
        return (self.config.server.get("auth_token") or "").strip()

    @property
    def base_url(self) -> str:
        return f"http://{self.lan_ip}:{self.port}"

    # ------------------------------------------------------------- controls
    # Shared by the HTTP gateway and the desktop HUD so both stay in sync.

    def begin_switch(self, mode: str) -> asyncio.Task:
        task = self.processes.request_switch(mode)
        instant = bool(getattr(task, "_instant_switch", False))
        if self.pipeline is not None:
            self.pipeline.reset_stream_state(reset_vad=not instant)
            if instant:
                self.pipeline.sync_preset_with_mode()
                self.pipeline.sync_streaming_interval()
        asyncio.create_task(self._after_switch(task))
        return task

    async def _after_switch(self, task: asyncio.Task) -> None:
        try:
            await task
        except Exception:  # noqa: BLE001 - already recorded in the state machine
            log.exception("asr switch failed")
        finally:
            if self.pipeline is not None:
                self.pipeline.sync_preset_with_mode()
                self.pipeline.sync_streaming_interval()
            await self.broadcast_status()

    async def broadcast_status(self) -> dict[str, Any]:
        payload = full_status(self)
        await self.emit(payload)
        return payload

    async def emit(self, payload: dict[str, Any]) -> None:
        # session_id injected centrally so every WS event (incl. streaming
        # partials) carries it without touching each producer.
        if "type" in payload and "session_id" not in payload:
            payload = {**payload, "session_id": self.session_id}
        await self.hub.broadcast(payload)
        if self.ui_sink is not None:
            self.ui_sink(payload)

    async def set_paused(self, value: bool) -> dict[str, Any]:
        if self.pipeline is not None:
            self.pipeline.set_paused(value)
        return await self.broadcast_status()

    async def clear_subtitles(self) -> dict[str, Any]:
        if self.pipeline is not None:
            self.pipeline.reset_stream_state()
            self.pipeline.recent.clear()
        await self.emit({"type": "clear"})
        return await self.broadcast_status()

    async def set_streaming_enabled(self, value: bool) -> dict[str, Any]:
        if self.pipeline is not None:
            self.pipeline.set_streaming_enabled(value)
        return await self.broadcast_status()

    async def set_preset(self, name: str) -> dict[str, Any]:
        if self.pipeline is None:
            raise RuntimeError("live pipeline not running")
        self.pipeline.set_preset(name)
        return await self.broadcast_status()

    async def set_vad_threshold(self, value: float) -> dict[str, Any]:
        if self.pipeline is None:
            raise RuntimeError("live pipeline not running")
        self.pipeline.set_vad_threshold(min(0.95, max(0.05, float(value))))
        return await self.broadcast_status()

    async def set_audio_device(self, name: str) -> dict[str, Any]:
        if self.pipeline is None:
            raise RuntimeError("live pipeline not running")
        await self.pipeline.set_audio_device(name)
        return await self.broadcast_status()


class Hub:
    """Fan-out of pipeline and engine events to every connected phone."""

    SEND_TIMEOUT = 2.0  # P1-13: one slow/zombie client must not stall the rest

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()

    async def add(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)

    def remove(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    async def _send_one(self, ws: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await asyncio.wait_for(ws.send_json(payload), timeout=self.SEND_TIMEOUT)
        except Exception:  # noqa: BLE001 - dead or stuck socket: drop it
            self._clients.discard(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        clients = list(self._clients)
        if not clients:
            return
        # P1-13: concurrent sends with a per-client timeout instead of a
        # serial await chain that a single locked-screen phone could stall.
        await asyncio.gather(
            *(self._send_one(ws, payload) for ws in clients),
            return_exceptions=True,
        )

    async def close_all(self, code: int = 1001) -> None:
        """Close every active WebSocket immediately during shutdown."""
        clients = list(self._clients)
        self._clients.clear()
        if not clients:
            return

        async def _close_one(ws: WebSocket) -> None:
            try:
                await asyncio.wait_for(ws.close(code=code), timeout=1.0)
            except Exception:  # noqa: BLE001
                pass

        await asyncio.gather(
            *(_close_one(ws) for ws in clients),
            return_exceptions=True,
        )


def full_status(ctx: AppContext) -> dict[str, Any]:
    payload: dict[str, Any] = {"type": "status", **ctx.processes.status()}
    payload["pipeline"] = ctx.pipeline.status() if ctx.pipeline else None
    payload["lan_ip"] = ctx.lan_ip
    payload["port"] = ctx.port
    payload["base_url"] = ctx.base_url
    payload["auth_required"] = bool(ctx.auth_token)
    payload["presets"] = ctx.presets.list()
    payload["modes"] = list(ctx.config.asr["modes"].keys())
    payload["mode_models"] = {
        k: v["model"] for k, v in ctx.config.asr["modes"].items()
    }
    payload["session_id"] = ctx.session_id
    return payload


async def forward_event(ctx: AppContext, event: dict[str, Any]) -> None:
    """Engine state changes are re-broadcast as a full status snapshot."""
    if event.get("type") == "status":
        await ctx.emit(full_status(ctx))
    else:
        await ctx.emit(event)


# ----------------------------------------------------------------------- auth


def _authorized(ctx: AppContext, supplied: str) -> bool:
    expected = ctx.auth_token
    return not expected or supplied == expected


def _bearer(authorization: str | None) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


async def require_auth(
    request: Request,
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> None:
    ctx: AppContext = request.app.state.ctx
    if not _authorized(ctx, _bearer(authorization) or (token or "")):
        raise HTTPException(status_code=401, detail="unauthorized")


# ------------------------------------------------------- OpenAI chat adapter

_LANG_ALIASES = {
    "zh": "中文",
    "zh-cn": "中文",
    "zh-hans": "中文",
    "zh-tw": "中文",
    "chinese": "中文",
    "simplified chinese": "中文",
    "中文": "中文",
    "简体中文": "中文",
    "en": "English",
    "en-us": "English",
    "english": "English",
    "英文": "English",
    "英语": "English",
    "ja": "日本語",
    "jp": "日本語",
    "japanese": "日本語",
    "日文": "日本語",
    "日语": "日本語",
    "ko": "한국어",
    "korean": "한국어",
    "韩语": "한국어",
}

_TARGET_ZH = re.compile(r"(?:翻译成|翻译为|译成|译为|目标语言\s*[:：])\s*([^\s，,。;；:：!！?？]+)")
_TARGET_EN = re.compile(r"translate[^.\n]{0,40}?\b(?:into|to)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)", re.I)
_OFFICIAL_TAIL = re.compile(r"将以下文本翻译为[^\n]*[:：]\s*\n+(.+)\Z", re.DOTALL)


def _instruction_head(text: str) -> str:
    """P2-12: only an explicit leading instruction line may carry a
    target-language hint; prose being translated must never hijack the
    target language (e.g. an article *about* translating into English)."""
    if "\n\n" in text:
        head, rest = text.split("\n\n", 1)
        if head.rstrip().endswith(("：", ":")) and rest.strip():
            return head
    first = text.split("\n", 1)[0].strip()
    # A bare instruction line is short and *starts* with the directive itself
    # (optionally 请/把/将 + a short object), never with prose subjects like
    # "这篇文章介绍了如何把…翻译成…".
    if len(first) <= 40 and re.match(
        r"^(?:请\s*)?(?:(?:把|将)\s*[^，,。;；]{0,20})?(?:翻译成|翻译为|译成|译为)|^目标语言\s*[:：]|^translate\b",
        first,
        re.I,
    ):
        return first
    return ""


def normalize_lang(name: str) -> str:
    return _LANG_ALIASES.get(name.strip().lower(), name.strip())


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            item.get("text", "")
            for item in content
            if isinstance(item, dict) and item.get("type") in {"text", "input_text"}
        ]
        return "\n".join(p for p in parts if p)
    return ""


def extract_translation_request(
    messages: list[dict[str, Any]], default_target: str
) -> tuple[str, str]:
    """Turn an arbitrary OpenAI conversation into (text, target_language).

    The Hy-MT3 recipe forbids a ``system`` turn, so system messages are only
    mined for the target language and then dropped entirely.
    """
    system_texts: list[str] = []
    user_texts: list[str] = []
    for msg in messages:
        role = (msg.get("role") or "").lower()
        text = _content_to_text(msg.get("content"))
        if role == "system":
            system_texts.append(text)
        elif role == "user":
            user_texts.append(text)

    if not user_texts:
        raise HTTPException(status_code=400, detail="no user message to translate")

    text = user_texts[-1].strip()
    target = default_target
    # system prompts are pure instructions; user content only contributes its
    # leading instruction line (P2-12 anti-hijack).
    hints = system_texts + [_instruction_head(t) for t in user_texts]
    for hint in hints:
        match = _TARGET_ZH.search(hint) or _TARGET_EN.search(hint)
        if match:
            target = normalize_lang(match.group(1))
            break

    tail = _OFFICIAL_TAIL.search(text)
    if tail:
        text = tail.group(1).strip()
    elif "\n\n" in text:
        head, rest = text.split("\n\n", 1)
        if head.rstrip().endswith(("：", ":")) and rest.strip():
            text = rest.strip()

    if not text:
        raise HTTPException(status_code=400, detail="empty text to translate")
    return text, target


class ChatMessage(BaseModel):
    role: str
    content: Any = ""


class ChatCompletionRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage]
    stream: bool = False
    max_tokens: int | None = None
    temperature: float | None = None


class TranslateRequest(BaseModel):
    text: str
    target_lang: str | None = None
    source_lang: str | None = None
    preset: str | None = None
    use_context: bool = False


class ModeRequest(BaseModel):
    mode: str


class PresetRequest(BaseModel):
    preset: str


class PresetSaveRequest(BaseModel):
    name: str
    label: str | None = None
    # values may be str or list[str] (aliases); kept permissive for back-compat
    glossary: list[dict[str, Any]] = []
    asr_keywords: list[str] = []


class QuickAddTermRequest(BaseModel):
    preset: str | None = None
    source: str
    target: str
    alias: str | None = None
    asr_keyword: str | None = None


class VadRequest(BaseModel):
    threshold: float


class ControlRequest(BaseModel):
    paused: bool | None = None
    clear: bool | None = None
    streaming_enabled: bool | None = None


class DeviceRequest(BaseModel):
    device: str


# ------------------------------------------------------------------ helpers


def _glossary(ctx: AppContext, preset_name: str | None) -> list[tuple[str, str]]:
    if not preset_name or not ctx.presets.exists(preset_name):
        return []
    preset = ctx.presets.get(preset_name)
    return [(item["source"], item["target"]) for item in preset["glossary"]]


def _active_preset(ctx: AppContext) -> str:
    if ctx.pipeline is not None:
        return ctx.pipeline.preset_name
    mode_cfg = ctx.config.asr_mode(ctx.processes.asr_mode)
    return mode_cfg.get("preset") or ""


def _same_language(source: str | None, target: str) -> bool:
    if not source:
        return False
    return normalize_lang(source).lower() == normalize_lang(target).lower()


# -------------------------------------------------------------------- routes


# P1-3: hard cap for uploaded audio; read in chunks so an oversized body is
# rejected with 413 without ever being fully buffered in memory.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
UPLOAD_READ_CHUNK = 1024 * 1024
UPLOAD_READ_TIMEOUT = 30.0
# P1-3: bound the inference itself so a huge upload can never hold the shared
# ASR semaphore (and thus the live subtitle pipeline) hostage indefinitely.
UPLOAD_TRANSCRIBE_TIMEOUT = 120.0


async def _read_upload_capped(file: UploadFile) -> bytes:
    if file.size is not None and file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"audio file too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
        )
    chunks: list[bytes] = []
    total = 0
    while True:
        try:
            chunk = await asyncio.wait_for(
                file.read(UPLOAD_READ_CHUNK), timeout=UPLOAD_READ_TIMEOUT
            )
        except asyncio.TimeoutError as exc:
            raise HTTPException(status_code=408, detail="upload read timeout") from exc
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"audio file too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def create_app(ctx: AppContext) -> FastAPI:
    app = FastAPI(title="声映 Sona", version="0.2.0")
    app.state.ctx = ctx

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "icons" / "favicon.ico", media_type="image/x-icon")

    # --------------------------------------------------------- PWA assets

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> Response:
        path = STATIC_DIR / "manifest.webmanifest"
        return Response(
            content=path.read_text(encoding="utf-8"),
            media_type="application/manifest+json",
        )

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> Response:
        return Response(
            content=(STATIC_DIR / "sw.js").read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ------------------------------------------------------------- status

    @app.get("/api/status")
    async def status(_: None = Depends(require_auth)) -> dict[str, Any]:
        return full_status(ctx)

    @app.get("/api/info")
    async def info(_: None = Depends(require_auth)) -> dict[str, Any]:
        return {
            "base_url": ctx.base_url,
            "lan_ip": ctx.lan_ip,
            "port": ctx.port,
            "auth_required": bool(ctx.auth_token),
            "presets": ctx.presets.list(),
            "modes": list(ctx.config.asr["modes"].keys()),
        }

    @app.get("/api/qr.png")
    async def qr(_: None = Depends(require_auth)) -> Response:
        url = ctx.base_url + (f"/?token={ctx.auth_token}" if ctx.auth_token else "/")
        buf = io.BytesIO()
        qrcode.make(url).save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.get("/v1/models")
    async def models(_: None = Depends(require_auth)) -> dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {"id": "hy-mt3-1.8b", "object": "model", "owned_by": "livesub-hub"},
            ],
        }

    # --------------------------------------------------------- translation

    @app.post("/api/translate")
    async def translate(
        body: TranslateRequest, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        text = body.text.strip()
        target = normalize_lang(body.target_lang or ctx.config.mt["target_lang"])
        if not text:
            return {"text": "", "translation": "", "target_lang": target, "latency_ms": 0.0}

        if _same_language(body.source_lang, target) or (
            is_chinese_target(target) and looks_chinese(text)
        ):
            return {
                "text": text,
                "translation": text,
                "target_lang": target,
                "latency_ms": 0.0,
                "glossary_terms": 0,
                "note": "source already in target language",
            }

        preset_name = body.preset or _active_preset(ctx)
        glossary = _glossary(ctx, preset_name)
        result = await ctx.mt.translate(
            text,
            target_lang=target,
            glossary=glossary,
            context=ctx.mt.snapshot_context() if body.use_context else None,
            live=False,
        )
        return {
            "text": text,
            "translation": result.text,
            "target_lang": target,
            "preset": preset_name,
            "glossary_terms": len(filter_glossary(text, glossary, target)),
            "latency_ms": round(result.latency_ms, 1),
        }

    @app.post("/v1/chat/completions")
    async def chat_completions(
        body: ChatCompletionRequest, _: None = Depends(require_auth)
    ) -> Response:
        messages = [m.model_dump() for m in body.messages]
        text, target = extract_translation_request(messages, ctx.config.mt["target_lang"])
        preset_name = _active_preset(ctx)
        glossary = _glossary(ctx, preset_name)
        model_name = body.model or "hy-mt3-1.8b"

        if body.stream:
            # P1-11: fail with 503 *before* the 200 SSE headers are sent.
            try:
                ctx.mt.preflight()
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            upstream = ctx.mt.stream(
                text,
                target_lang=target,
                glossary=glossary,
                live=False,
                max_tokens=body.max_tokens,
            )

            async def sse_with_error() -> Any:
                try:
                    async for chunk in upstream:
                        yield chunk
                except Exception as exc:  # noqa: BLE001 - mid-stream upstream failure
                    # The upstream generator already ran its finally (gate
                    # released); surface a proper SSE error instead of a
                    # silently truncated 200 stream.
                    err = {"error": {"message": str(exc), "type": "upstream_error"}}
                    yield f"data: {json.dumps(err, ensure_ascii=False)}\n\n".encode("utf-8")

            return StreamingResponse(
                sse_with_error(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        try:
            result = await ctx.mt.translate(
                text,
                target_lang=target,
                glossary=glossary,
                live=False,
                max_tokens=body.max_tokens,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            {
                "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": model_name,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": result.text},
                        "finish_reason": "stop",
                    }
                ],
            }
        )

    # ------------------------------------------------------------- audio

    @app.post("/v1/audio/transcriptions")
    async def transcriptions(
        file: UploadFile = File(...),
        model: str | None = Form(default=None),
        language: str | None = Form(default=None),
        response_format: str | None = Form(default=None),
        translate_to: str | None = Form(default=None),
        preset: str | None = Form(default=None),
        _: None = Depends(require_auth),
    ) -> Response:
        content = await _read_upload_capped(file)
        if not content:
            raise HTTPException(status_code=400, detail="empty audio file")

        preset_name = preset or _active_preset(ctx)
        try:
            result = await asyncio.wait_for(
                ctx.asr.transcribe_upload(
                    filename=file.filename or "audio.wav",
                    content=content,
                    content_type=file.content_type or "application/octet-stream",
                    preset_name=preset_name,
                    language=language,
                    response_format=response_format,
                ),
                timeout=UPLOAD_TRANSCRIBE_TIMEOUT,
            )
        except asyncio.TimeoutError as exc:
            # wait_for cancels the coroutine; the ASR semaphore is released by
            # its async-with block, so live subtitles resume immediately.
            raise HTTPException(status_code=504, detail="audio transcription timeout") from exc
        except EngineUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        # ASR 后别名归一化（与直播 pipeline 同一规则），上传路径同样受益
        if result.text and preset_name and ctx.presets.exists(preset_name):
            result.text = apply_glossary_aliases(
                result.text, ctx.presets.get(preset_name)["glossary"]
            )

        if response_format == "text":
            return Response(content=result.text, media_type="text/plain")

        payload: dict[str, Any] = {
            "text": result.text,
            "language": result.language,
            "asr_ms": round(result.latency_ms, 1),
        }
        if result.rejected:
            payload["filtered"] = result.rejected

        if translate_to and result.text:
            target = normalize_lang(translate_to)
            glossary = _glossary(ctx, preset_name)
            if is_chinese_target(target) and looks_chinese(result.text):
                payload["translation"] = result.text
            else:
                mt = await ctx.mt.translate(
                    result.text, target_lang=target, glossary=glossary, live=False
                )
                payload["translation"] = mt.text
                payload["mt_ms"] = round(mt.latency_ms, 1)
            payload["target_lang"] = target

        return JSONResponse(payload)

    # ------------------------------------------------------ control routes

    @app.post("/api/asr/mode")
    async def set_asr_mode(
        body: ModeRequest, _: None = Depends(require_auth)
    ) -> Response:
        try:
            task = ctx.begin_switch(body.mode)
        except SwitchInProgress as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=f"unknown mode: {body.mode}") from exc
        except ValueError:
            return JSONResponse({"ok": True, "noop": True, **full_status(ctx)})

        instant = bool(getattr(task, "_instant_switch", False))
        if instant:
            return JSONResponse(
                status_code=200,
                content={"ok": True, "switching": False, "instant": True, **full_status(ctx)},
            )
        return JSONResponse(
            status_code=202,
            content={"ok": True, "switching": True, "instant": False, **full_status(ctx)},
        )

    @app.post("/api/control")
    async def control(body: ControlRequest, _: None = Depends(require_auth)) -> dict[str, Any]:
        if body.clear:
            return await ctx.clear_subtitles()
        if body.paused is not None:
            return await ctx.set_paused(body.paused)
        if body.streaming_enabled is not None:
            return await ctx.set_streaming_enabled(body.streaming_enabled)
        return await ctx.broadcast_status()

    @app.post("/api/preset")
    async def set_preset(
        body: PresetRequest, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            return await ctx.set_preset(body.preset)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/preset/{name}")
    async def get_preset(
        name: str, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        if not ctx.presets.exists(name):
            raise HTTPException(status_code=404, detail=f"unknown preset: {name}")
        p = ctx.presets.get(name)
        return {
            "name": p["name"],
            "label": p["label"],
            "glossary": list(p["glossary"]),
            "asr_keywords": list(p["asr_keywords"]),
            "lint": ctx.presets.lint(name),
        }

    @app.post("/api/preset/quick_add")
    async def quick_add_term(
        body: QuickAddTermRequest, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        preset_name = (body.preset or _active_preset(ctx)).strip()
        if not preset_name or not ctx.presets.exists(preset_name):
            raise HTTPException(status_code=400, detail=f"unknown preset: {preset_name}")
        cur = ctx.presets.get(preset_name)
        try:
            glossary, keywords = merge_quick_term(
                list(cur["glossary"]),
                list(cur["asr_keywords"]),
                body.source,
                body.target,
                alias=body.alias,
                asr_keyword=body.asr_keyword,
            )
            ctx.presets.save(preset_name, glossary, keywords)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"写入失败: {exc}") from exc
        status = await ctx.broadcast_status()
        return {
            "ok": True,
            "preset": preset_name,
            "lint": ctx.presets.lint(preset_name),
            **status,
        }

    @app.post("/api/preset/save")
    async def save_preset(
        body: PresetSaveRequest, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        """Visual editor endpoint: atomic write + in-memory hot reload."""
        try:
            ctx.presets.save(body.name, body.glossary, body.asr_keywords, body.label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"写入失败: {exc}") from exc
        status = await ctx.broadcast_status()
        return {"ok": True, "lint": ctx.presets.lint(body.name), **status}

    @app.post("/api/vad")
    async def set_vad(body: VadRequest, _: None = Depends(require_auth)) -> dict[str, Any]:
        try:
            return await ctx.set_vad_threshold(body.threshold)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/audio/devices")
    async def audio_devices(_: None = Depends(require_auth)) -> dict[str, Any]:
        return {
            "devices": list_loopback_devices(),
            "selected": ctx.config.audio.get("device", "") or "",
        }

    @app.post("/api/audio/device")
    async def set_audio_device(
        body: DeviceRequest, _: None = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            return await ctx.set_audio_device(body.device)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # --------------------------------------------------------- websocket

    @app.websocket("/ws/subtitles")
    async def ws_subtitles(
        websocket: WebSocket,
        token: str | None = Query(default=None),
    ) -> None:
        if not _authorized(ctx, token or _bearer(websocket.headers.get("authorization"))):
            await websocket.close(code=4401)
            return

        await ctx.hub.add(websocket)
        try:
            await websocket.send_json(full_status(ctx))
            if ctx.pipeline is not None:
                # P1-1: snapshot before iterating — the ASR loop may append to
                # the deque while we await each send (RuntimeError otherwise).
                for entry in list(ctx.pipeline.recent):
                    await websocket.send_json({"type": "subtitle", **entry})
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            log.debug("websocket closed unexpectedly", exc_info=True)
        finally:
            ctx.hub.remove(websocket)

    return app
