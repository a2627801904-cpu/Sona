"""Verify that the shutdown path releases both engines completely.

This is the code uvicorn runs in its ``finally`` block after Ctrl+C, so it is
exercised directly instead of relying on console signal delivery.
"""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys



sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from app.core.config import load_config  # noqa: E402
from app.main import build_context, shutdown  # noqa: E402


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def engine_pids() -> list[str]:
    pids: list[str] = []
    for image in ("speech.exe", "llama-server.exe"):
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {image}"],
            capture_output=True,
            text=True,
            check=False,
        )
        pids += [line.split()[1] for line in out.stdout.splitlines() if line.startswith(image)]
    return pids


async def main() -> int:
    config = load_config()
    ctx = build_context(config, with_pipeline=False, cli=False)

    await ctx.processes.start()
    alive = [ctx.processes._asr.alive, ctx.processes._mt.alive]  # noqa: SLF001
    print(f"engines started: asr={alive[0]} mt={alive[1]} pids={engine_pids()}")

    await shutdown(ctx)

    still_open = [p for p in (8081, 8082) if port_open(p)]
    leftover = engine_pids()
    print(f"ports still open: {still_open or 'none'}")
    print(f"leftover engine pids: {leftover or 'none'}")

    ok = not still_open and not leftover
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
