"""Build the Style Explorer Windows tray .exe via PyInstaller (design §3, §15 M4).

Usage (from the project root, with the venv active):

    .venv\\Scripts\\python.exe scripts\\build_exe.py

This is a thin wrapper around ``pyinstaller style_explorer.spec --noconfirm``.
Output lands in ``dist/StyleExplorer/`` (one-dir, windowed, no console). See
BUILD.md for the full build + validation checklist.

Build dependencies (install once into the venv):

    .venv\\Scripts\\python.exe -m pip install pyinstaller pystray
"""
from __future__ import annotations

import sys
from pathlib import Path

# Resolve the spec relative to the project root (this file lives in scripts/).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SPEC = _PROJECT_ROOT / "style_explorer.spec"


def main() -> int:
    if not _SPEC.exists():
        print(f"ERROR: spec not found at {_SPEC}", file=sys.stderr)
        return 1

    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print(
            "ERROR: PyInstaller is not installed in this environment.\n"
            "  Install it with:  python -m pip install pyinstaller pystray",
            file=sys.stderr,
        )
        return 1

    print(f"Building Style Explorer from {_SPEC.name} ...")
    print("Output will land in:  dist/StyleExplorer/StyleExplorer.exe")
    # PyInstaller resolves relative paths in the spec against the CWD, so run from
    # the project root.
    import os

    os.chdir(_PROJECT_ROOT)
    pyi.run([str(_SPEC), "--noconfirm"])
    print("\nDone. See dist/StyleExplorer/ — double-click StyleExplorer.exe to run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
