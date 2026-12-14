"""Build the standalone modern GUI installer ``install.exe`` using Windows built-in .NET WPF.

Zero external installer frameworks required: compiles ``installer/SonaInstaller.cs``
with the Windows built-in C# compiler (``csc.exe``), embedding ``assets/app_icon.ico``
and the Per-Monitor V2 HiDPI manifest into a lightweight native ``install.exe``.

Usage::

    .venv/Scripts/python.exe scripts/build_installer.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "installer" / "SonaInstaller.cs"
MANIFEST = ROOT / "installer" / "app.manifest"
ICON = ROOT / "assets" / "app_icon.ico"
OUT = ROOT / "install.exe"

CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")
WPF_LIB = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\WPF")


def main() -> int:
    if sys.platform != "win32":
        print("[installer] Windows-only build script", file=sys.stderr)
        return 1
    if not CSC.exists():
        print(f"[installer] missing .NET Framework csc.exe: {CSC}", file=sys.stderr)
        return 1
    if not SRC.exists():
        print(f"[installer] missing source: {SRC}", file=sys.stderr)
        return 1

    cmd = [
        str(CSC),
        "/nologo",
        "/optimize+",
        "/target:winexe",
        "/utf8output",
        f"/out:{OUT}",
        f"/lib:{WPF_LIB}",
        "/r:PresentationCore.dll",
        "/r:PresentationFramework.dll",
        "/r:WindowsBase.dll",
        "/r:System.Xaml.dll",
        "/r:System.Windows.Forms.dll",
        "/r:System.Drawing.dll",
    ]
    if ICON.exists():
        cmd.append(f"/win32icon:{ICON}")
    if MANIFEST.exists():
        cmd.append(f"/win32manifest:{MANIFEST}")
    cmd.append(str(SRC))

    print("[installer] compiling install.exe via .NET WPF…")
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        return proc.returncode

    size_kb = OUT.stat().st_size / 1024.0
    print(f"[installer] OK  {OUT}  ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
