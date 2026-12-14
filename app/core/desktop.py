"""Desktop runtime hardening for PyInstaller ``--windowed`` builds.

* ``sys.stdout`` / ``sys.stderr`` are ``None`` without a console, which breaks
  ``print()`` and any logger with a ``StreamHandler`` — they are redirected to
  ``logs/app.log`` (or a null sink when the log dir is not writable).
* A named mutex makes a second ``LiveSub-Hub.exe`` click notify instead of
  double-starting the engines.
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

from app.core.paths import APP_ROOT

log = logging.getLogger("livesub.desktop")

MUTEX_NAME = "Global\\LiveSub-Hub-0A3F9E"


class NullWriter:
    """Stream sink that discards everything, for fully locked-down systems."""

    def write(self, _data: str) -> int:
        return len(_data)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def fileno(self) -> int:
        raise OSError("no underlying file descriptor")


def _log_file() -> Path | None:
    try:
        directory = APP_ROOT / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        handle = open(directory / "app.log", "a", encoding="utf-8", buffering=1)
        handle.write(f"\n===== LiveSub-Hub session {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        return handle
    except OSError:
        return None


def redirect_stdio() -> None:
    """Give windowed builds real stdout/stderr streams before anything logs."""
    if getattr(sys, "frozen", False):
        if sys.stdout is None or sys.stderr is None:
            target: Any = _log_file()
            if target is None:
                target = NullWriter()
            if sys.stdout is None:
                sys.stdout = target
            if sys.stderr is None:
                sys.stderr = target
            logging.getLogger().handlers.clear()
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
            )
            logging.getLogger().addHandler(handler)
    elif hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def grab_single_instance() -> bool:
    """Return True when this is the first LiveSub-Hub process.

    On Windows a named mutex is used; on other platforms there is nothing to
    grab, so the call always succeeds.
    """
    if sys.platform != "win32":
        return True
    import ctypes

    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True  # cannot enforce; prefer to run over blocking the user
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    # Intentionally leak the handle: the mutex must live as long as we do.
    setattr(grab_single_instance, "_handle", handle)
    return True


def notify_second_instance() -> None:
    """Tell the user why the second window did not open."""
    if sys.platform != "win32":
        return
    import ctypes

    MB_OK = 0x00000000
    MB_ICONINFORMATION = 0x00000040
    ctypes.windll.user32.MessageBoxW(
        0,
        "LiveSub-Hub 已经在运行中。\n如看不到悬浮窗，请右键托盘图标选择"
        "「重置悬浮窗位置到屏幕中央」。",
        "LiveSub-Hub",
        MB_OK | MB_ICONINFORMATION,
    )
