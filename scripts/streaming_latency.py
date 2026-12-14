"""Measure streaming latencies with a real test WAV through the real engines.

Boots the gateway headless (dev mode), feeds tests/assets/ja_vtuber.wav via
FileCapture, records WS events, prints first-draft-source / first-draft-
translation / final latencies relative to speech start.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx
import websockets

from app.core.config import load_config
from app.main import build_context, shutdown

WAV = Path(__file__).resolve().parent.parent / "tests" / "assets" / "ja_vtuber.wav"


async def main() -> int:
    config = load_config()
    ctx = build_context(config, with_pipeline=True, cli=False)
    events: list[tuple[float, dict]] = []
    t0 = time.monotonic()

    async def publish(ev):
        events.append((time.monotonic() - t0, ev))
        await ctx.emit(ev)

    ctx.pipeline.publish = publish
    await ctx.processes.start()
    await ctx.pipeline.start(audio_file=str(WAV))
    print(f"[latency] engines ready at {time.monotonic()-t0:.1f}s; feeding {WAV.name}", flush=True)
    speech_start = time.monotonic() - t0

    # wait for first final translation (or 40s cap)
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if any(e["type"] == "translation" for _, e in events):
            await asyncio.sleep(1.0)  # let stragglers land
            break
        await asyncio.sleep(0.2)

    await ctx.pipeline.stop()
    await shutdown(ctx)

    def first(kind):
        for t, e in events:
            if e["type"] == kind:
                return t - speech_start, e
        return None, None

    t_src, e_src = first("subtitle_partial")
    t_dst, e_dst = first("translation_partial")
    t_fin, e_fin = first("subtitle")
    t_tr, e_tr = first("translation")
    print("\n===== 流式延迟实测（相对音频喂入起点）=====")
    print(f"首条草稿原文延迟: {t_src*1000:.0f} ms" if t_src is not None else "首条草稿原文: 未出现")
    if e_src: print(f"  文本: {e_src.get('text','')[:40]}")
    print(f"首条草稿译文延迟: {t_dst*1000:.0f} ms" if t_dst is not None else "首条草稿译文: 未出现")
    if e_dst: print(f"  文本: {e_dst.get('translation','')[:40]}")
    print(f"定稿原文延迟:     {t_fin*1000:.0f} ms" if t_fin is not None else "定稿原文: 未出现")
    print(f"定稿译文延迟:     {t_tr*1000:.0f} ms" if t_tr is not None else "定稿译文: 未出现")
    n_part = sum(1 for _, e in events if e["type"] == "subtitle_partial")
    n_final = sum(1 for _, e in events if e["type"] == "subtitle")
    print(f"草稿事件 {n_part} 条 / 定稿 {n_final} 条")
    ok = t_src is not None and t_fin is not None and t_src < t_fin
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))