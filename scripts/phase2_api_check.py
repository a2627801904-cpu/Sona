"""Phase 2 acceptance checks against a running LiveSub-Hub gateway.

Usage:  python scripts/phase2_api_check.py [base_url]

Every client here uses ``trust_env=False`` so the system proxy can never be
involved; the same rule the gateway itself follows.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
WS_BASE = BASE.replace("http://", "ws://").replace("https://", "wss://")
ASSETS = Path(__file__).resolve().parent.parent / "tests" / "assets"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""), flush=True)


async def main() -> None:
    async with httpx.AsyncClient(trust_env=False, timeout=120.0) as client:
        # ------------------------------------------------------------ status
        status = (await client.get(f"{BASE}/api/status")).json()
        check(
            "GET /api/status",
            status["asr_state"] == "ready" and status["mt_ready"],
            f"asr_state={status['asr_state']} mode={status['asr_mode']} device={status['device_used']} mt={status['mt_ready']}",
        )
        if status.get("device_warning"):
            check("device warning", False, status["device_warning"])

        # -------------------------------------------------------- translate
        cases = [
            ("en->zh", "Rotate to the objective and hold the flank.", "中文"),
            ("ja->zh", "今日の配信では実況をします", "中文"),
            ("zh->en", "我们先去占领目标点", "English"),
            ("ja->en", "こんにちは、元気ですか", "English"),
        ]
        for label, text, target in cases:
            resp = await client.post(
                f"{BASE}/api/translate",
                json={"text": text, "target_lang": target, "preset": "default_gaming"},
            )
            body = resp.json()
            translation = body.get("translation", "")
            check(
                f"POST /api/translate {label}",
                resp.status_code == 200
                and bool(translation)
                and translation.strip() != text.strip(),
                f"{translation} ({body.get('latency_ms')} ms, terms={body.get('glossary_terms')})",
            )

        glossary = await client.post(
            f"{BASE}/api/translate",
            json={
                "text": "We need to rotate to the objective and respawn fast.",
                "target_lang": "中文",
                "preset": "fps_en",
            },
        )
        gtext = glossary.json().get("translation", "")
        check(
            "glossary takes effect (fps_en)",
            any(term in gtext for term in ("轮换", "目标点", "复活")),
            gtext,
        )

        # ------------------------------------------- chat completions proxy
        messages = [
            {"role": "system", "content": "You are a professional translator. Translate into 中文."},
            {"role": "user", "content": "The enemy is flanking from the left, push now."},
        ]
        resp = await client.post(
            f"{BASE}/v1/chat/completions",
            json={"model": "gpt-4o-mini", "messages": messages, "stream": False},
        )
        body = resp.json()
        content = body["choices"][0]["message"]["content"] if resp.status_code == 200 else ""
        check(
            "POST /v1/chat/completions stream=false (system stripped)",
            resp.status_code == 200 and bool(content),
            f"{content} | model={body.get('model')}",
        )

        deltas: list[str] = []
        async with client.stream(
            "POST",
            f"{BASE}/v1/chat/completions",
            json={"model": "gpt-4o-mini", "messages": messages, "stream": True},
        ) as sresp:
            async for line in sresp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                payload = line[6:]
                if payload.strip() == "[DONE]":
                    break
                chunk = json.loads(payload)
                piece = chunk["choices"][0].get("delta", {}).get("content")
                if piece:
                    deltas.append(piece)
        streamed = "".join(deltas)
        check(
            "POST /v1/chat/completions stream=true (system stripped)",
            bool(streamed),
            streamed,
        )

        # ------------------------------------------------------ transcribe
        # Each model only handles its own language, so only the matching asset
        # is transcribed before the hot swap below.
        mode = status["asr_mode"]
        for wav in (("ja_vtuber.wav",) if mode.startswith("ja") else ("en_fps.wav",)):
            path = ASSETS / wav
            if not path.exists():
                check(f"transcribe {wav}", False, "asset missing")
                continue
            files = {"file": (wav, path.read_bytes(), "audio/wav")}
            resp = await client.post(f"{BASE}/v1/audio/transcriptions", files=files)
            body = resp.json()
            check(
                f"POST /v1/audio/transcriptions {wav} ({mode})",
                resp.status_code == 200 and bool(body.get("text")),
                f"{body.get('text')} ({body.get('asr_ms')} ms, filtered={body.get('filtered')})",
            )

        path = ASSETS / "ja_vtuber.wav"
        resp = await client.post(
            f"{BASE}/v1/audio/transcriptions",
            files={"file": ("ja_vtuber.wav", path.read_bytes(), "audio/wav")},
            data={"translate_to": "zh"},
        )
        body = resp.json()
        check(
            "transcriptions + translate_to=zh",
            resp.status_code == 200 and bool(body.get("text")) and bool(body.get("translation")),
            f"{body.get('text')} -> {body.get('translation')} (asr {body.get('asr_ms')} ms / mt {body.get('mt_ms')} ms)",
        )

        # -------------------------------------------------------- websocket
        events: list[dict] = []
        ws_ok = False
        try:
            async with websockets.connect(f"{WS_BASE}/ws/subtitles") as ws:
                ws_ok = True
                deadline = time.time() + 4
                while time.time() < deadline:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=4)
                    except asyncio.TimeoutError:
                        break
                    events.append(json.loads(raw))
        except Exception as exc:  # noqa: BLE001
            check("WS /ws/subtitles", False, repr(exc))

        if ws_ok:
            kinds = [e.get("type") for e in events]
            check(
                "WS /ws/subtitles initial snapshot",
                "status" in kinds,
                f"events={kinds}",
            )

            await client.post(f"{BASE}/api/control", json={"clear": True})
            got_clear = False
            async with websockets.connect(f"{WS_BASE}/ws/subtitles") as ws:
                await ws.recv()
                await client.post(f"{BASE}/api/control", json={"clear": True})
                for _ in range(5):
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=3)
                    except asyncio.TimeoutError:
                        break
                    if json.loads(raw).get("type") == "clear":
                        got_clear = True
                        break
            check("WS broadcast of control events", got_clear)

        # --------------------------------------------------------- hot swap
        first = await client.post(f"{BASE}/api/asr/mode", json={"mode": "en"})
        second = await client.post(f"{BASE}/api/asr/mode", json={"mode": "ja"})
        check(
            "hot swap accepted + duplicate rejected with 409",
            first.status_code == 202 and second.status_code == 409,
            f"first={first.status_code} second={second.status_code} {second.text[:80]}",
        )

        started = time.time()
        switched = False
        while time.time() - started < 90:
            st = (await client.get(f"{BASE}/api/status")).json()
            if st["asr_state"] == "ready" and st["asr_mode"] == "en":
                switched = True
                break
            if st["asr_state"] == "error":
                break
            await asyncio.sleep(1)
        st = (await client.get(f"{BASE}/api/status")).json()
        check(
            "hot swap completes to ready/en",
            switched,
            f"took {time.time() - started:.1f}s state={st['asr_state']} mode={st['asr_mode']}",
        )

        path = ASSETS / "en_fps.wav"
        resp = await client.post(
            f"{BASE}/v1/audio/transcriptions",
            files={"file": ("en_fps.wav", path.read_bytes(), "audio/wav")},
            data={"translate_to": "zh"},
        )
        body = resp.json()
        check(
            "transcribe after switch (cohere/clean/en)",
            resp.status_code == 200 and bool(body.get("text")),
            f"{body.get('text')} -> {body.get('translation')}",
        )

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for name, _, detail in failed:
        print(f"  FAILED: {name} :: {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
