"""Regression: engine child env must fit the Windows 32767-char block limit.

An oversized inherited environment (agent shells inject huge variables)
corrupts llama-server's heap at startup (0xC0000374). _child_env() must drop
the largest non-essential variables while keeping system essentials.
"""
from __future__ import annotations

import os

import pytest

from app.core import process_manager as pm


def _block_size(env: dict[str, str]) -> int:
    return sum(len(k) + len(v) + 2 for k, v in env.items()) + 2


def test_small_env_unchanged(monkeypatch):
    monkeypatch.setattr(os, "environ", {"PATH": "x", "SYSTEMROOT": r"C:\Windows"})
    if os.name != "nt":
        pytest.skip("windows-only guard")
    env = pm._child_env()
    assert env == {"PATH": "x", "SYSTEMROOT": r"C:\Windows"}


def test_oversized_env_trimmed(monkeypatch):
    if os.name != "nt":
        pytest.skip("windows-only guard")
    fake = {
        "SYSTEMROOT": r"C:\Windows",
        "PATH": r"C:\Windows\system32",
        "TEMP": r"C:\Temp",
        "HUGE_AGENT_VAR": "x" * 40000,
        "ANOTHER_BIG": "y" * 5000,
    }
    monkeypatch.setattr(os, "environ", fake)
    env = pm._child_env()
    assert _block_size(env) <= 32000
    assert "HUGE_AGENT_VAR" not in env
    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["PATH"] == r"C:\Windows\system32"
    assert env["TEMP"] == r"C:\Temp"


def test_essentials_never_dropped(monkeypatch):
    if os.name != "nt":
        pytest.skip("windows-only guard")
    fake = {k: "z" * 3000 for k in ("SYSTEMROOT", "PATH", "TEMP", "COMSPEC")}
    fake["JUNK"] = "j" * 30000
    monkeypatch.setattr(os, "environ", fake)
    env = pm._child_env()
    for k in ("SYSTEMROOT", "PATH", "TEMP", "COMSPEC"):
        assert k in env
    assert "JUNK" not in env


def test_speech_model_dir_preserved(monkeypatch):
    if os.name != "nt":
        pytest.skip("windows-only guard")
    fake = {"SYSTEMROOT": r"C:\Windows", "SPEECH_MODEL_DIR": "D:/models", "BIG": "b" * 40000}
    monkeypatch.setattr(os, "environ", fake)
    env = pm._child_env()
    assert env["SPEECH_MODEL_DIR"] == "D:/models"
    assert "BIG" not in env