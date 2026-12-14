"""P1-15 / P2-1 / P2-5 regressions: kill idempotency & atomic UI state save."""
from __future__ import annotations

import json
import threading

from app.core.process_manager import _Engine, JobObject
from app.ui.settings import UiState


class _FakeProc:
    def __init__(self):
        self.pid = 4242
        self._polled = 0

    def poll(self):
        self._polled += 1
        return 0  # pretend already dead -> no taskkill needed

    def wait(self, timeout=None):
        return 0


def test_engine_kill_idempotent_and_thread_safe(monkeypatch):
    eng = _Engine("test", "127.0.0.1", 9, JobObject())
    eng.proc = _FakeProc()
    calls = []
    monkeypatch.setattr(
        "app.core.process_manager._kill_tree", lambda pid: calls.append(pid)
    )
    errors = []

    def kill_many():
        try:
            for _ in range(20):
                eng.kill()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=kill_many) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert eng.proc is None
    # proc already dead -> taskkill never invoked; no double-kill races
    assert calls == []


def test_engine_kill_none_safe():
    eng = _Engine("test", "127.0.0.1", 9, JobObject())
    eng.kill()  # no proc -> must not raise
    eng.kill()


def test_job_object_close_idempotent():
    job = JobObject()
    job.close()
    job.close()  # second close must not double-free the handle


def test_ui_state_atomic_save(tmp_path):
    state = UiState(str(tmp_path / "ui_state.json"))
    state.set("font_size", 30)
    state.set("x", 123)
    # final file is valid JSON and no temp litter remains
    data = json.loads((tmp_path / "ui_state.json").read_text(encoding="utf-8"))
    assert data["font_size"] == 30 and data["x"] == 123
    assert not (tmp_path / "ui_state.json.tmp").exists()


def test_ui_state_reload_roundtrip(tmp_path):
    path = tmp_path / "ui_state.json"
    s1 = UiState(str(path))
    s1.set("background_opacity", 0.0)
    s1.set("max_lines", 3)
    s2 = UiState(str(path))
    assert s2.get("background_opacity") == 0.0
    assert s2.get("max_lines") == 3


def test_ui_state_corrupt_file_falls_back(tmp_path):
    path = tmp_path / "ui_state.json"
    path.write_text("{truncated", encoding="utf-8")
    s = UiState(str(path))
    assert s.get("width") == 780  # defaults restored, no crash