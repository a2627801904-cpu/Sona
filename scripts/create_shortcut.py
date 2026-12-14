"""Create a Windows desktop shortcut launching 声映 Sona via .venv/Scripts/pythonw.exe.

Pure Win32: builds the shortcut through ``wscript.exe`` so launching never
flashes a console window.

Usage::

    .venv/Scripts/python.exe scripts/create_shortcut.py
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
DEFAULT_ICON = ROOT / "assets" / "app_icon.ico"

VBS_TEMPLATE = r"""
Set shell = WScript.CreateObject("WScript.Shell")
Set link = shell.CreateShortcut("%s")
link.TargetPath = "%s"
link.Arguments = "-m app.main"
link.WorkingDirectory = "%s"
link.IconLocation = "%s, 0"
link.WindowStyle = 1
link.Description = "声映 Sona · 声起字映，本地实时双语字幕"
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


def create(target: Path, name: str = "声映 Sona.lnk") -> Path:
    if not target.exists():
        raise SystemExit(f"pythonw not found: {target} (run install.bat first)")
    icon = DEFAULT_ICON if DEFAULT_ICON.exists() else target
    shortcut = desktop_dir() / name
    script = VBS_TEMPLATE % (
        str(shortcut),
        str(target),
        str(ROOT),
        str(icon),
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
    parser.add_argument("--target", type=Path, default=DEFAULT_PYTHONW)
    parser.add_argument("--name", default="声映 Sona.lnk")
    args = parser.parse_args()
    shortcut = create(args.target, args.name)
    print(f"[shortcut] OK  {shortcut}  ->  {args.target} -m app.main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
