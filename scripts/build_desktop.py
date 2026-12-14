"""Build the standalone desktop app ``dist/LiveSub-Hub/LiveSub-Hub.exe``.

PyInstaller bundles the Python runtime, the ``app`` package and read-only
resources (static web assets, icons, the Silero VAD model) into the exe.
User-editable directories (``config.yaml``, ``presets/``, ``vendor/``,
``logs/``) live next to the exe and are mirrored after the build — ``vendor``
is hardlinked instead of copied so the 300 MB+ of engine binaries is never
duplicated.

Usage::

    .venv/Scripts/python.exe scripts/build_desktop.py
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
DIST = ROOT / "dist"
APP_DIR = DIST / "LiveSub-Hub"

ICON = ROOT / "assets" / "app_icon.ico"
STATIC = ROOT / "app" / "server" / "static"
VAD_MODEL_CANDIDATES = [
    ROOT / "models" / "silero_vad.onnx",
    Path("D:/work/models/silero_vad.onnx"),
]

MIRROR_FILES = ["config.yaml", "config.example.yaml"]
MIRROR_DIRS_HARDLINK = ["vendor", "presets"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean", action="store_true", help="rebuild from scratch")
    parser.add_argument("--no-mirror", action="store_true", help="skip post-build sync")
    return parser.parse_args()


def hardlink_tree(src: Path, dst: Path) -> None:
    """Mirror a directory using hardlinks, falling back to a real copy."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for root, _dirs, files in os.walk(src):
        rel = Path(root).relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            source = Path(root) / name
            target = target_dir / name
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)


def run_pyinstaller(clean: bool) -> None:
    add_data = [
        f"{STATIC};app/server/static",
        f"{ROOT / 'assets' / 'app_icon.ico'};assets",
    ]
    vad = next((p for p in VAD_MODEL_CANDIDATES if p.exists()), None)
    if vad is not None:
        add_data.append(f"{vad};.")
    else:
        print("[build] WARNING: silero_vad.onnx not found; VAD will need an absolute path")

    cmd = [
        str(VENV_PY),
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--name",
        "LiveSub-Hub",
        "--onedir",
        "--windowed",
        "--noconsole",
        "--paths",
        str(ROOT),
        "--icon",
        str(ICON),
        *sum([["--add-data", pair] for pair in add_data], []),
        "--collect-all",
        "onnxruntime",
        "--collect-submodules",
        "uvicorn",
        "--hidden-import",
        "multipart",
        "--hidden-import",
        "httptools",
        "--hidden-import",
        "websockets",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "tests",
        "--exclude-module",
        "scripts",
        "--exclude-module",
        "tkinter",
    ]
    if clean:
        cmd.append("--clean")
    cmd.append(str(ROOT / "app" / "main.py"))

    print("[build] running PyInstaller…")
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def mirror_editable_files() -> None:
    print("[build] syncing user-editable files next to the exe…")
    for name in MIRROR_FILES:
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, APP_DIR / name)
    for name in MIRROR_DIRS_HARDLINK:
        source = ROOT / name
        if source.is_dir():
            hardlink_tree(source, APP_DIR / name)
    logs = APP_DIR / "logs"
    logs.mkdir(parents=True, exist_ok=True)


def summary() -> None:
    exe = APP_DIR / "LiveSub-Hub.exe"
    if not exe.exists():
        print("[build] FAILED: exe missing", file=sys.stderr)
        raise SystemExit(1)
    total = sum(f.stat().st_size for f in APP_DIR.rglob("*") if f.is_file())
    print(f"[build] OK  {exe}")
    print(f"[build] total size {total / 1024 / 1024:.0f} MiB (hardlinked trees counted)")


def main() -> int:
    args = parse_args()
    if not VENV_PY.exists():
        print(f"[build] missing venv python: {VENV_PY}", file=sys.stderr)
        return 1
    if not ICON.exists():
        print(f"[build] missing icon, run scripts/make_icons.py first: {ICON}", file=sys.stderr)
        return 1
    run_pyinstaller(args.clean)
    if not args.no_mirror:
        mirror_editable_files()
    summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
