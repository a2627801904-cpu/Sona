"""Global hotkeys through the native ``user32.RegisterHotKey`` API.

Low level keyboard hooks (``WH_KEYBOARD_LL``) are deliberately avoided: they
need elevated rights on some setups and are the kind of thing anti-cheat
software flags.  ``RegisterHotKey`` is an ordinary, documented Win32 call.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Any

log = logging.getLogger("livesub.hotkeys")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL

WM_HOTKEY = 0x0312

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MODIFIERS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
}

_NAMED_KEYS = {
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "space": 0x20, "esc": 0x1B, "tab": 0x09, "enter": 0x0D,
}


def parse_combo(text: str) -> tuple[int, int]:
    """``"Ctrl+Alt+T"`` -> ``(fsModifiers, virtualKey)``."""
    modifiers = 0
    key = 0
    for part in text.split("+"):
        token = part.strip().lower()
        if not token:
            continue
        if token in _MODIFIERS:
            modifiers |= _MODIFIERS[token]
        elif token in _NAMED_KEYS:
            key = _NAMED_KEYS[token]
        elif len(token) == 1:
            key = ord(token.upper())
        else:
            raise ValueError(f"无法识别的按键：{part}")
    if not key:
        raise ValueError(f"快捷键缺少主键：{text}")
    return modifiers | MOD_NOREPEAT, key


class HotkeyManager:
    def __init__(self, hwnd: int) -> None:
        self.hwnd = hwnd
        self._registered: dict[int, str] = {}

    def register(self, hotkey_id: int, combo: str) -> bool:
        try:
            modifiers, key = parse_combo(combo)
        except ValueError as exc:
            log.warning("快捷键 %s 无效：%s", combo, exc)
            return False

        if user32.RegisterHotKey(self.hwnd, hotkey_id, modifiers, key):
            self._registered[hotkey_id] = combo
            log.info("已注册全局快捷键 %s (id=%s)", combo, hotkey_id)
            return True

        log.warning(
            "注册全局快捷键 %s 失败（可能已被其他软件占用），错误码 %s",
            combo, ctypes.get_last_error(),
        )
        return False

    def unregister_all(self) -> None:
        for hotkey_id in list(self._registered):
            user32.UnregisterHotKey(self.hwnd, hotkey_id)
            log.info("已释放全局快捷键 %s", self._registered[hotkey_id])
        self._registered.clear()

    @property
    def registered(self) -> dict[int, str]:
        return dict(self._registered)


def read_wm_hotkey(message: Any) -> int | None:
    """Return the hotkey id when the message is WM_HOTKEY, else None."""
    try:
        msg = wintypes.MSG.from_address(int(message))
    except (TypeError, ValueError):
        return None
    if msg.message != WM_HOTKEY:
        return None
    return int(msg.wParam)
