"""Create a Windows desktop shortcut launching 声映 Sona without a console window.

Pure Win32: builds the shortcut through ``wscript.exe`` and prefers the native GUI
``sona.exe`` launcher (falling back to a verified GUI ``pythonw.exe`` or hidden
``launch_silent.vbs``) so launching never flashes a console window.

Usage::

    .venv/Scripts/python.exe scripts/create_shortcut.py
"""

from __future__ import annotations

import argparse
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SONA_EXE = ROOT / "sona.exe"
DEFAULT_PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
DEFAULT_SILENT_VBS = ROOT / "launch_silent.vbs"
DEFAULT_ICON = ROOT / "assets" / "app_icon.ico"

VBS_TEMPLATE = r"""
Set shell = WScript.CreateObject("WScript.Shell")
Set link = shell.CreateShortcut("%s")
link.TargetPath = "%s"
link.Arguments = "%s"
link.WorkingDirectory = "%s"
link.IconLocation = "%s, 0"
link.WindowStyle = 1
link.Description = "声映 Sona · 声起字映，本地实时双语字幕"
link.Save
"""

SILENT_LAUNCH_VBS = """Option Explicit
Dim shell, env, rootDir, pyExe, cmd
rootDir = "%s"
pyExe = "%s"
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = rootDir
Set env = shell.Environment("PROCESS")
env("PYTHONUTF8") = "1"
env("PYTHONIOENCODING") = "utf-8"
cmd = Chr(34) & pyExe & Chr(34) & " -m app.main"
shell.Run cmd, 0, False
"""


def _is_gui_pe(path: Path) -> bool:
    """Return True if *path* is a Windows PE with Subsystem == 2 (GUI)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(1024)
        if len(head) < 0x40 or head[:2] != b"MZ":
            return False
        pe_offset = struct.unpack_from("<I", head, 0x3C)[0]
        if pe_offset + 94 > len(head):
            with open(path, "rb") as handle:
                handle.seek(pe_offset + 24 + 68)
                sub = struct.unpack("<H", handle.read(2))[0]
        else:
            sub = struct.unpack_from("<H", head, pe_offset + 24 + 68)[0]
        return sub == 2
    except OSError:
        return False


def _ensure_silent_vbs() -> Path:
    py_exe = ROOT / ".venv" / "Scripts" / "python.exe"
    content = SILENT_LAUNCH_VBS % (str(ROOT).replace('"', '""'), str(py_exe).replace('"', '""'))
    DEFAULT_SILENT_VBS.write_text(content, encoding="utf-16")
    return DEFAULT_SILENT_VBS


def _resolve_default_launch() -> tuple[Path, str]:
    if DEFAULT_SONA_EXE.exists() and _is_gui_pe(DEFAULT_SONA_EXE):
        return DEFAULT_SONA_EXE, ""
    if DEFAULT_PYTHONW.exists() and _is_gui_pe(DEFAULT_PYTHONW):
        return DEFAULT_PYTHONW, "-m app.main"
    py_exe = ROOT / ".venv" / "Scripts" / "python.exe"
    if not py_exe.exists():
        raise SystemExit(f"launcher not found under {ROOT} (run install.exe or install.bat first)")
    vbs = _ensure_silent_vbs()
    wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
    vbs_arg = str(vbs).replace('"', '""')
    return wscript, f'//nologo ""{vbs_arg}""'


def _special_folder(csidl: int) -> Path:
    if sys.platform != "win32":
        raise SystemExit("shortcut creation is Windows-only")
    import ctypes

    buffer = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(0, csidl, 0, 0, buffer)
    return Path(buffer.value)


def desktop_dir() -> Path:
    return _special_folder(0x0000)  # CSIDL_DESKTOP


def start_menu_dir() -> Path:
    return _special_folder(0x0002)  # CSIDL_PROGRAMS


def _write_shortcut(shortcut: Path, target: Path, arguments: str = "") -> Path:
    icon = DEFAULT_ICON if DEFAULT_ICON.exists() else target
    script = VBS_TEMPLATE % (
        str(shortcut),
        str(target),
        arguments,
        str(ROOT),
        str(icon),
    )
    with tempfile.NamedTemporaryFile(
        "w", suffix=".vbs", delete=False, encoding="utf-16"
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


def create(
    target: Path,
    name: str = "声映 Sona.lnk",
    directory: Path | None = None,
    arguments: str = "",
) -> Path:
    if not target.exists():
        raise SystemExit(f"launcher not found: {target} (run install.bat first)")
    if not name.lower().endswith(".lnk"):
        name += ".lnk"
    dest_dir = directory or desktop_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    return _write_shortcut(dest_dir / name, target, arguments)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument("--name", default="声映 Sona.lnk")
    parser.add_argument("--no-desktop", action="store_true", help="skip Desktop shortcut")
    parser.add_argument("--start-menu", action="store_true", help="also create Start Menu shortcut")
    args = parser.parse_args()

    if args.target is not None:
        target = args.target
        arguments = "" if target.name.lower() == "sona.exe" else "-m app.main"
    else:
        target, arguments = _resolve_default_launch()

    created: list[Path] = []
    if not args.no_desktop:
        created.append(create(target, args.name, desktop_dir(), arguments))
    if args.start_menu:
        created.append(create(target, args.name, start_menu_dir(), arguments))
    for sc in created:
        suffix = f" {arguments}" if arguments else ""
        print(f"[shortcut] OK  {sc}  ->  {target}{suffix}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
