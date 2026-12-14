"""Create a desktop shortcut pointing at the packaged ``LiveSub-Hub.exe``.

Pure Win32: the shortcut is built by a temporary VBScript executed through
``wscript.exe`` (a GUI binary), so launching it never flashes a PowerShell or
CMD window.

Usage::

    .venv/Scripts/python.exe scripts/create_shortcut.py
    .venv/Scripts/python.exe scripts/create_shortcut.py --target dist/LiveSub-Hub/LiveSub-Hub.exe
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = ROOT / "dist" / "LiveSub-Hub" / "LiveSub-Hub.exe"

VBS_TEMPLATE = r"""
Set shell = WScript.CreateObject("WScript.Shell")
Set link = shell.CreateShortcut("%s")
link.TargetPath = "%s"
link.WorkingDirectory = "%s"
link.IconLocation = "%s, 0"
link.WindowStyle = 1
link.Description = "LiveSub-Hub 本地语音翻译中心"
link.Save
"""


def desktop_dir() -> Path:
    if sys.platform != "win32":
        raise SystemExit("shortcut creation is Windows-only")
    import ctypes

    CSIDL_DESKTOP = 0x0000
    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(0, CSIDL_DESKTOP, 0, 0, buffer)
    return Path(buffer.value)


def create(target: Path, name: str = "LiveSub-Hub.lnk") -> Path:
    if not target.exists():
        raise SystemExit(f"target exe not found: {target}")
    shortcut = desktop_dir() / name
    script = VBS_TEMPLATE % (
        str(shortcut),
        str(target),
        str(target.parent),
        str(target),
    )
    with tempfile.NamedTemporaryFile(
        "w", suffix=".vbs", delete=False, encoding="utf-8"
    ) as handle:
        handle.write(script)
        script_path = handle.name
    try:
        subprocess.run(
            ["wscript.exe", "//nologo", script_path],
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass
    return shortcut


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument("--name", default="LiveSub-Hub.lnk")
    args = parser.parse_args()
    shortcut = create(args.target, args.name)
    print(f"[shortcut] OK  {shortcut}  ->  {args.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
