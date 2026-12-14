"""Shared fixtures for LiveSub-Hub regression tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import load_config  # noqa: E402
from app.core.process_manager import ProcessManager  # noqa: E402
from app.server.api import AppContext, create_app  # noqa: E402
from app.services.asr_service import ASRService  # noqa: E402
from app.services.mt_service import MTService  # noqa: E402


@pytest.fixture()
def config():
    return load_config(ROOT / "config.example.yaml")


@pytest.fixture()
def ctx(config):
    """AppContext with real services but no engines started (no subprocess)."""
    from app.core.config import PresetManager

    presets = PresetManager(ROOT / "presets")
    processes = ProcessManager(config)
    context = AppContext(
        config=config,
        processes=processes,
        presets=presets,
        asr=ASRService(config, processes, presets),
        mt=MTService(config, processes),
    )
    yield context
    # release the httpx clients without touching engines
    import asyncio

    async def _close():
        await context.asr.close()
        await context.mt.close()
        if not processes._client.is_closed:
            await processes._client.aclose()

    asyncio.run(_close())


@pytest.fixture()
def app(ctx):
    return create_app(ctx)