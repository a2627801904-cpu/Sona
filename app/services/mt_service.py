"""Hy-MT3-1.8B translation client.

The prompt is assembled strictly per the official Hy-MT3 recipe: a single
``user`` message, optional terminology block, optional short context, and the
official instruction line.  No ``system`` role is ever sent.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, AsyncIterator, Iterable

import httpx

from app.core.config import Config
from app.core.glossary import CompiledPreset
from app.core.process_manager import ProcessManager

log = logging.getLogger("livesub.mt")

MAX_GLOSSARY_TERMS = 16
MAX_TERM_LEN = 48
MAX_CONTEXT_CHARS = 90

_KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")


def looks_chinese(text: str) -> bool:
    """True when the text is Chinese (Han characters, no kana)."""
    return not _KANA.search(text) and bool(re.search(r"[\u4e00-\u9fff]", text))


def is_chinese_target(target_lang: str) -> bool:
    return target_lang.strip().lower() in {"中文", "zh", "zh-cn", "chinese", "简体中文"}


@dataclass
class MTResult:
    text: str
    latency_ms: float
    wait_ms: float = 0.0


def _term_matches(src: str, lowered_text: str) -> bool:
    """Word-boundary match for pure-ASCII terms; substring match for CJK.

    P2-11 fix: ``buff`` must not fire inside ``buffer``. CJK terms have no
    word boundaries, so substring matching stays correct for them.
    """
    term = src.lower()
    if not term:
        return False
    if term.isascii():
        return re.search(r"(?<![0-9a-z])" + re.escape(term) + r"(?![0-9a-z])", lowered_text) is not None
    return term in lowered_text


def filter_glossary(
    text: str,
    glossary: Iterable[tuple[str, str]] | None,
    target_lang: str = "",
) -> list[tuple[str, str]]:
    """Keep the terms that occur in the text and point the requested way.

    A preset term whose target is Chinese must never be injected into an
    English or Japanese request, otherwise Hy-MT3 mixes directions.
    """
    lowered = text.lower()
    want_chinese = is_chinese_target(target_lang) if target_lang else True
    matched: list[tuple[str, str]] = []
    for src, dst in glossary or []:
        if not _term_matches(src, lowered):
            continue
        if not want_chinese and looks_chinese(dst):
            continue
        matched.append((src, dst))
    return matched[:MAX_GLOSSARY_TERMS]


def build_prompt(
    text: str,
    target_lang: str,
    glossary: Iterable[tuple[str, str]] | None = None,
    context: Iterable[tuple[str, str]] | None = None,
    compiled_preset: CompiledPreset | None = None,
) -> str:
    """Official Hy-MT3 prompt: terminology + context + instruction, one user turn."""
    parts: list[str] = []

    if compiled_preset is not None:
        terms = compiled_preset.filter_terms(text, target_lang, MAX_GLOSSARY_TERMS)
    else:
        terms = filter_glossary(text, glossary, target_lang)
    if terms:
        lines = "\n".join(
            f"{src[:MAX_TERM_LEN]} 翻译成 {dst[:MAX_TERM_LEN]}" for src, dst in terms
        )
        parts.append("参考下面的翻译：\n" + lines)

    turns = list(context or [])
    if turns:
        lines = "\n".join(
            f"{src[:MAX_CONTEXT_CHARS]} -> {dst[:MAX_CONTEXT_CHARS]}" for src, dst in turns
        )
        parts.append("参考上文语境（只用于消歧，不要重复翻译）：\n" + lines)

    parts.append(
        f"将以下文本翻译为{target_lang}，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
    )
    return "\n".join(parts)


def clean_output(raw: str) -> str:
    return re.sub(r"\s+", " ", raw).strip()


def apply_glossary_aliases(text: str, glossary_items: Iterable[Any]) -> str:
    """Normalise mis-heard ASR spellings back to the canonical ``source``.

    Cohere accepts no hotwords, so a mis-heard proper noun ("Cartesia" for
    Cartethyia) would both display wrong and miss the glossary injection.
    Each glossary item may carry optional ``aliases``; a hit is rewritten to
    ``source`` BEFORE the subtitle is shown / translated (draft & final alike).

    Matching: ASCII aliases use case-insensitive whole-word boundaries
    (``buff`` never fires inside ``buffer``); CJK aliases use exact substring.
    Longest alias first so a short alias cannot truncate a longer one.
    Items without ``aliases`` (old YAML) are skipped — fully backward compatible.
    """
    if not text:
        return text
    pairs: list[tuple[str, str]] = []
    for item in glossary_items or []:
        try:
            source = str(item["source"])
            aliases = item.get("aliases") or []
        except (KeyError, TypeError, AttributeError):
            continue
        for alias in aliases:
            alias = str(alias).strip()
            if alias and alias != source:
                pairs.append((alias, source))
    if not pairs:
        return text
    pairs.sort(key=lambda p: len(p[0]), reverse=True)
    lowered = text.lower()
    # collect non-overlapping spans on the ORIGINAL text, longest-first
    spans: list[tuple[int, int, str]] = []
    for alias, source in pairs:
        if alias.isascii():
            pattern = re.compile(
                r"(?<![0-9a-z])" + re.escape(alias) + r"(?![0-9a-z])", re.IGNORECASE
            )
            it = pattern.finditer(text)
        else:
            it = re.finditer(re.escape(alias), text)
        for m in it:
            s, e = m.span()
            if any(not (e <= s0 or s >= e0) for s0, e0, _ in spans):
                continue  # already covered by a longer alias
            spans.append((s, e, source))
    if not spans:
        return text
    spans.sort(key=lambda t: t[0])
    out: list[str] = []
    pos = 0
    for s, e, source in spans:
        out.append(text[pos:s])
        out.append(source)
        pos = e
    out.append(text[pos:])
    return "".join(out)


class PriorityGate:
    """Bounded concurrency where live requests always win over other traffic."""

    def __init__(self, limit: int) -> None:
        self._limit = max(1, limit)
        self._active = 0
        self._live: deque[asyncio.Future] = deque()
        self._other: deque[asyncio.Future] = deque()

    async def acquire(self, live: bool) -> None:
        if self._active < self._limit and not self._live:
            self._active += 1
            return
        fut = asyncio.get_running_loop().create_future()
        queue = self._live if live else self._other
        queue.append(fut)
        try:
            await fut
        except asyncio.CancelledError:
            if fut in queue:
                queue.remove(fut)
            elif fut.done() and not fut.cancelled():
                # P0-2 fix: _wake() already granted a slot (_active += 1) before
                # set_result; if we are cancelled after the grant but before
                # resuming, the slot must be returned or the gate leaks forever.
                self.release()
            raise

    def release(self) -> None:
        self._active = max(0, self._active - 1)
        self._wake()

    def _wake(self) -> None:
        while self._active < self._limit:
            if self._live:
                fut = self._live.popleft()
            elif self._other:
                fut = self._other.popleft()
            else:
                return
            if fut.cancelled():
                continue
            self._active += 1
            fut.set_result(None)

    @property
    def active(self) -> int:
        return self._active

    @property
    def waiting_other(self) -> int:
        return len(self._other)


class MTService:
    def __init__(self, config: Config, processes: ProcessManager) -> None:
        self.config = config
        self.processes = processes
        # Local engines must never go through the system proxy.
        self._client = httpx.AsyncClient(trust_env=False, timeout=120.0)
        self._gate = PriorityGate(int(config.mt["parallel"]))
        self._context: deque[tuple[str, str]] = deque(
            maxlen=int(config.mt.get("context_turns", 3))
        )

    # ------------------------------------------------------------------ context

    def snapshot_context(self) -> list[tuple[str, str]]:
        return list(self._context)

    def record_context(self, source: str, translation: str) -> None:
        self._context.append((source, translation))

    # ------------------------------------------------------------------ plumbing

    @property
    def url(self) -> str:
        return f"{self.processes._mt.base_url}/v1/chat/completions"  # noqa: SLF001

    def _body(self, prompt: str, max_tokens: int, stream: bool) -> dict[str, Any]:
        mt = self.config.mt
        return {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": mt["temperature"],
            "top_p": mt["top_p"],
            "top_k": mt["top_k"],
            "repeat_penalty": mt["repeat_penalty"],
            "max_tokens": max_tokens,
            "stream": stream,
        }

    def _require_ready(self) -> None:
        if not self.processes.mt_ready:
            raise RuntimeError(f"翻译服务未就绪：{self.processes.mt_error or '未启动'}")

    def preflight(self) -> None:
        """Public readiness check so routes can fail with 503 *before*
        returning a StreamingResponse (P1-11)."""
        self._require_ready()

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------ api

    async def translate(
        self,
        text: str,
        target_lang: str | None = None,
        glossary: Iterable[tuple[str, str]] | None = None,
        context: Iterable[tuple[str, str]] | None = None,
        live: bool = False,
        max_tokens: int | None = None,
        record: bool = False,
        compiled_preset: CompiledPreset | None = None,
    ) -> MTResult:
        self._require_ready()
        target = target_lang or self.config.mt["target_lang"]
        if not text.strip():
            return MTResult("", 0.0)

        prompt = build_prompt(text, target, glossary, context, compiled_preset=compiled_preset)
        tokens = max_tokens or (
            self.config.mt["max_tokens_live"] if live else self.config.mt["max_tokens_api"]
        )

        wait_start = time.perf_counter()
        await self._gate.acquire(live)
        wait_ms = (time.perf_counter() - wait_start) * 1000
        try:
            started = time.perf_counter()
            resp = await self._client.post(self.url, json=self._body(prompt, tokens, False))
            latency = (time.perf_counter() - started) * 1000
        finally:
            self._gate.release()

        if resp.status_code != 200:
            raise RuntimeError(f"MT HTTP {resp.status_code}: {resp.text[:300]}")

        out = clean_output(resp.json()["choices"][0]["message"]["content"])
        if record and out:
            self.record_context(text, out)
        return MTResult(out, latency, wait_ms=wait_ms)

    async def stream(
        self,
        text: str,
        target_lang: str | None = None,
        glossary: Iterable[tuple[str, str]] | None = None,
        context: Iterable[tuple[str, str]] | None = None,
        live: bool = False,
        max_tokens: int | None = None,
        compiled_preset: CompiledPreset | None = None,
    ) -> AsyncIterator[bytes]:
        """Stream the raw SSE bytes produced by llama-server."""
        self._require_ready()
        target = target_lang or self.config.mt["target_lang"]
        prompt = build_prompt(text, target, glossary, context, compiled_preset=compiled_preset)
        tokens = max_tokens or self.config.mt["max_tokens_api"]

        await self._gate.acquire(live)
        try:
            async with self._client.stream(
                "POST", self.url, json=self._body(prompt, tokens, True)
            ) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", "ignore")
                    raise RuntimeError(f"MT HTTP {resp.status_code}: {body[:300]}")
                async for chunk in resp.aiter_raw():
                    yield chunk
        finally:
            self._gate.release()
