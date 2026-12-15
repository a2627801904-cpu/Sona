"""Build the standalone modern GUI installer ``install.exe`` and launcher ``sona.exe``.

Zero external installer frameworks required: compiles ``installer/SonaInstaller.cs``
and ``installer/SonaLauncher.cs`` with the Windows built-in C# compiler (``csc.exe``),
embedding ``assets/app_icon.ico`` and the Per-Monitor V2 HiDPI manifest into lightweight
native GUI binaries.

Usage::

    .venv/Scripts/python.exe scripts/build_installer.py
"""

from __future__ import annotations

import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER_SRC = ROOT / "installer" / "SonaInstaller.cs"
LAUNCHER_SRC = ROOT / "installer" / "SonaLauncher.cs"
MANIFEST = ROOT / "installer" / "app.manifest"
ICON = ROOT / "assets" / "app_icon.ico"
INSTALLER_OUT = ROOT / "install.exe"
LAUNCHER_OUT = ROOT / "sona.exe"

CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
WPF_LIB = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\WPF")


def _pe_subsystem(exe: Path) -> int:
    data = exe.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    return struct.unpack_from("<H", data, pe + 24 + 68)[0]


def _compile(src: Path, out: Path, references: list[str], extra_args: list[str] | None = None) -> int:
    if not src.exists():
        print(f"[installer] missing source: {src}", file=sys.stderr)
        return 1
    cmd = [
        str(CSC),
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/utf8output",
        f"/out:{out}",
        *(extra_args or []),
        *references,
    ]
    if ICON.exists():
        cmd.append(f"/win32icon:{ICON}")
    if MANIFEST.exists():
        cmd.append(f"/win32manifest:{MANIFEST}")
    cmd.append(str(src))

    print(f"[installer] compiling {out.name}…")
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        return proc.returncode

    subsystem = _pe_subsystem(out)
    if subsystem != 2:
        print(f"[installer] ERROR: {out.name} PE subsystem={subsystem}, expected 2 (GUI)", file=sys.stderr)
        return 1
    size_kb = out.stat().st_size / 1024.0
    print(f"[installer] OK  {out}  ({size_kb:.1f} KB, subsystem={subsystem})")
    return 0


def main() -> int:
    if sys.platform != "win32":
        print("[installer] Windows-only build script", file=sys.stderr)
        return 1
    if not CSC.exists():
        print(f"[installer] missing .NET Framework csc.exe: {CSC}", file=sys.stderr)
        return 1

    rc = _compile(
        INSTALLER_SRC,
        INSTALLER_OUT,
        references=[
            "/r:PresentationCore.dll",
            "/r:PresentationFramework.dll",
            "/r:WindowsBase.dll",
            "/r:System.Xaml.dll",
            "/r:System.Windows.Forms.dll",
            "/r:System.Drawing.dll",
            "/r:System.IO.Compression.FileSystem.dll",
        ],
        extra_args=[f"/lib:{WPF_LIB}"],
    )
    if rc != 0:
        return rc

    return _compile(
        LAUNCHER_SRC,
        LAUNCHER_OUT,
        references=["/r:System.Windows.Forms.dll"],
    )


if __name__ == "__main__":
    raise SystemExit(main())
