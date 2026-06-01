# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Style Explorer Windows tray host (design §3, §15 M4).

Build:   pyinstaller style_explorer.spec --noconfirm
   or:   python scripts/build_exe.py

Output:  dist/StyleExplorer/StyleExplorer.exe   (one-dir, windowed, no console)

Why these choices
-----------------
* **One-dir** (``EXE`` + ``COLLECT``), not one-file: faster cold start (no
  per-launch self-extract to a temp dir) and a tray app that lives resident
  benefits from quick startup. Switch to one-file by folding the binaries into
  ``EXE(...)`` and dropping ``COLLECT`` if a single portable file is preferred
  (see BUILD.md).
* **console=False** -> a *windowed* app: double-click launches with no console
  window; the app lives entirely in the system tray.
* **datas** bundle ``app/templates`` and ``app/static`` (incl.
  ``app/static/vendor``) so Jinja2 (``Path(__file__).parent.parent/"templates"``)
  and StaticFiles (``Path(__file__).parent/"static"``) resolve when frozen. They
  are placed under ``app/templates`` and ``app/static`` to mirror the source
  package layout, since those ``__file__``-relative lookups expect ``app/`` to be
  the parent dir of both ``web/`` and ``main.py`` inside the frozen bundle.
* **hiddenimports** cover uvicorn's dynamically-selected loop/protocol/lifespan
  backends (PyInstaller can't see these — they're imported by string), plus the
  tray stack and the app's own dynamically-imported route modules.
"""
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

# ---------------------------------------------------------------------------
# Data files: ship templates + static (vendored JS/CSS) at the layout the app's
# __file__-relative path resolution expects under the frozen bundle.
# ---------------------------------------------------------------------------
datas = [
    ("app/templates", "app/templates"),
    ("app/static", "app/static"),
]

# ---------------------------------------------------------------------------
# Hidden imports.
# ---------------------------------------------------------------------------
hiddenimports = [
    # uvicorn picks these by string at runtime -> invisible to static analysis.
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.logging",
    # tray stack
    "pystray",
    "pystray._win32",
    "PIL",
    "PIL.Image",
    "PIL.ImageDraw",
    "PIL.ImageFont",
]

# The app imports its route modules + worker dynamically (inside create_app /
# lifespan). Pull in the whole app package + uvicorn so nothing is missed.
hiddenimports += collect_submodules("app")
hiddenimports += collect_submodules("uvicorn")

a = Analysis(
    ["app/tray.py"],
    pathex=["."],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Trim some heavy stuff the app never uses to shrink the bundle.
        "tkinter",
        "matplotlib",
        "pytest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,          # one-dir: binaries collected by COLLECT below
    name="StyleExplorer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,                  # windowed: no console window
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # icon="app/static/app.ico",    # optional: add a real .ico to brand the exe
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="StyleExplorer",
)
