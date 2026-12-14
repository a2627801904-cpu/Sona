"""Capture /ws/subtitles events for N seconds and print them.

Usage:  python scripts/ws_capture.py [seconds] [base_url]
"""

from __future__ import annotations

import asyncio
import json
import sys
import time

import websockets

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
BASE = sys.argv[2] if len(sys.argv) > 2 else "ws://127.0.0.1:8000"


async def main() -> int:
    url = f"{BASE}/ws/subtitles"
    seen: dict[str, int] = {}
    deadline = time.time() + SECONDS
    async with websockets.connect(url) as ws:
        while time.time() < deadline:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=max(0.5, deadline - time.time()))
            except asyncio.TimeoutError:
                break
            event = json.loads(raw)
            kind = event.get("type", "?")
            seen[kind] = seen.get(kind, 0) + 1
            if kind == "subtitle":
                print(f"#{event['id']} [{event.get('lang')}] asr={event.get('asr_ms')}ms SRC {event['source']}")
            elif kind == "translation":
                print(f"#{event['id']} mt={event.get('mt_ms')}ms DST {event['translation']}")
            elif kind == "status":
                print(f"status asr={event.get('asr_state')} mode={event.get('asr_mode')}")
            elif kind == "clear":
                print("clear")
            else:
                print(kind)

    print(f"\nevent counts: {seen}")
    ok = seen.get("subtitle", 0) > 0 and seen.get("translation", 0) > 0
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
