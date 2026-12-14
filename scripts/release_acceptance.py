"""End-to-end runtime acceptance against the source (.venv) launch.

1. Launch ``.venv/Scripts/python.exe -m app.main`` (headless gateway for
   determinism, then desktop mode for the graceful-exit check).
2. Hold an ACTIVE /ws/subtitles connection, trigger quit, assert clean exit
   within ~3s and zero leftover engine processes / listening ports.
3. Auth coverage: 401 without token, query-token and Bearer both accepted,
   WS auth enforced.

Usage: .venv/Scripts/python.exe scripts/release_acceptance.py
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / ".venv" / "Scripts" / "python.exe"
BASE = "http://127.0.0.1:8000"
WS = "ws://127.0.0.1:8000/ws/subtitles"

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""), flush=True)


def _run_text(cmd: list[str]) -> str:
    out = subprocess.run(
        cmd, capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    return out.decode("utf-8", errors="replace") if out else ""


def engine_procs() -> list[str]:
    out = _run_text(["tasklist", "/FO", "CSV", "/NH"])
    hits = []
    for line in out.splitlines():
        low = line.lower()
        if "speech.exe" in low or "llama-server.exe" in low:
            hits.append(line.split(",")[0].strip('"'))
    return hits


def port_listening(port: int) -> bool:
    out = _run_text(["netstat", "-ano", "-p", "TCP"])
    for line in out.splitlines():
        if f":{port} " in line and "LISTENING" in line:
            return True
    return False


async def wait_ready(client: httpx.AsyncClient, timeout: float = 240.0, token: str = "") -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    while time.monotonic() < deadline:
        try:
            last = (await client.get(f"{BASE}/api/status", headers=headers)).json()
            if last.get("asr_state") == "ready" and last.get("mt_ready"):
                return last
            if last.get("asr_state") == "error":
                raise RuntimeError(f"ASR error: {last.get('asr_error')}")
        except httpx.HTTPError:
            pass
        await asyncio.sleep(1.0)
    raise RuntimeError(f"engines not ready in {timeout}s: {last}")


def find_hud_hwnd() -> int:
    user32 = ctypes.windll.user32
    return user32.FindWindowW(None, "声映 Sona") or user32.FindWindowW(None, "LiveSub-Hub HUD")


async def phase_headless() -> None:
    """auth-off boot, session_id, WS snapshot/replay/broadcast."""
    env = dict(os.environ)
    env.pop("LIVESUB_AUTH_TOKEN", None)
    proc = subprocess.Popen(
        [str(PY), "-m", "app.main", "--headless"], cwd=str(ROOT), env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            st = await wait_ready(client)
            check("app boots to ready (headless)", True, f"mode={st['asr_mode']} session={st.get('session_id')}")
            check("status carries session_id", bool(st.get("session_id")))

            # WS snapshot + replay while active
            async with websockets.connect(WS) as ws:
                first = json.loads(await asyncio.wait_for(ws.recv(), 10))
                check("WS initial status has session_id", first.get("type") == "status" and bool(first.get("session_id")))
                await client.post(f"{BASE}/api/control", json={"clear": True})
                got_clear = False
                for _ in range(5):
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
                    if msg.get("type") == "clear":
                        got_clear = True
                        break
                check("WS broadcast clear received", got_clear)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
    await asyncio.sleep(1.0)
    check("headless exit leaves no engines", not engine_procs(), str(engine_procs()))


async def phase_auth_on() -> None:
    env = dict(os.environ)
    env["LIVESUB_AUTH_TOKEN"] = "acceptance-secret"
    proc = subprocess.Popen(
        [str(PY), "-m", "app.main", "--headless"], cwd=str(ROOT), env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            await wait_ready(client, token="acceptance-secret")
            r = await client.get(f"{BASE}/api/status")
            check("auth-on without token -> 401", r.status_code == 401, str(r.status_code))
            r = await client.get(f"{BASE}/api/status?token=acceptance-secret")
            check("auth-on query-token status", r.status_code == 200)
            r = await client.get(f"{BASE}/api/status", headers={"Authorization": "Bearer acceptance-secret"})
            check("auth-on header-token status", r.status_code == 200)
            # WS auth
            try:
                async with websockets.connect(WS) as ws:
                    await asyncio.wait_for(ws.recv(), 5)
                check("WS without token rejected", False, "connected without token")
            except Exception as exc:
                check("WS without token rejected", True, type(exc).__name__)
            async with websockets.connect(WS + "?token=acceptance-secret") as ws:
                first = json.loads(await asyncio.wait_for(ws.recv(), 10))
                check("WS with token accepted", first.get("type") == "status")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
    await asyncio.sleep(1.0)
    check("auth-on exit leaves no engines", not engine_procs(), str(engine_procs()))


async def phase_desktop_graceful_exit() -> None:
    """Desktop mode: hold an active WS, close the HUD window, assert the
    process exits cleanly within ~3s (graceful shutdown=2s) with zero leftovers."""
    env = dict(os.environ)
    env.pop("LIVESUB_AUTH_TOKEN", None)
    proc = subprocess.Popen(
        [str(PY), "-m", "app.main"], cwd=str(ROOT), env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=10.0) as client:
            await wait_ready(client)
            check("desktop app boots to ready", True)
            async with websockets.connect(WS) as ws:
                first = json.loads(await asyncio.wait_for(ws.recv(), 10))
                check("active WS established before quit", first.get("type") == "status")
                # keep the socket open & reading so it is genuinely active
                async def drain():
                    try:
                        while True:
                            await asyncio.wait_for(ws.recv(), 30)
                    except Exception:
                        pass
                drainer = asyncio.create_task(drain())

                hwnd = find_hud_hwnd()
                check("HUD window found", hwnd != 0, f"hwnd={hwnd}")
                t0 = time.monotonic()
                if hwnd:
                    ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                else:
                    proc.terminate()
                # wait for process exit
                exited = False
                while time.monotonic() - t0 < 12:
                    if proc.poll() is not None:
                        exited = True
                        break
                    await asyncio.sleep(0.1)
                elapsed = time.monotonic() - t0
                drainer.cancel()
                check("desktop exits with active WS", exited, f"{elapsed:.2f}s")
                check("graceful exit within 3s", exited and elapsed <= 3.5, f"{elapsed:.2f}s")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    await asyncio.sleep(1.5)
    leftovers = engine_procs()
    check("no leftover engine/hub processes", not leftovers, str(leftovers))
    ports = [p for p in (8000, 8081, 8082) if port_listening(p)]
    check("ports 8000/8081/8082 released", not ports, str(ports))


async def main() -> int:
    if not PY.exists():
        print("venv python missing (run install.bat first)"); return 1
    await phase_headless()
    await phase_auth_on()
    await phase_desktop_graceful_exit()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for name, _, detail in failed:
        print(f"  FAILED: {name} :: {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))