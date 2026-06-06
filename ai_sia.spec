# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for AI Simultaneous Interpretation Assistant.

Build command:
    pyinstaller --clean ai_sia.spec

Output: dist/AI同声传译助手/
"""

import sys
import os
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────
ROOT = Path(__file__).parent  # SPECPATH
SRC = ROOT / "src"

# ── Determine if we bundle faster-whisper ──────────────────────
# Whisper is optional because the model files are large (1.5GB+).
# Users can install it separately with `pip install faster-whisper ctranslate2`.
_has_whisper = False
try:
    import faster_whisper  # noqa: F401
    _has_whisper = True
except ImportError:
    pass

_has_sapi = False
try:
    import win32com  # noqa: F401
    _has_sapi = True
except ImportError:
    pass

# ── Hidden imports ─────────────────────────────────────────────
# These are not auto-detected by PyInstaller's dependency scanner
# because they are imported dynamically or are sub-dependencies.
hiddenimports = [
    # ── asyncio & threading ──
    "asyncio",
    "asyncio.windows_events",      # Windows ProactorEventLoop
    "asyncio.selector_events",
    "concurrent.futures",
    "concurrent.futures.thread",
    # ── OpenAI / Anthropic ──
    "openai",
    "anthropic",
    "httpx",
    "httpcore",
    "h11",
    "h2",
    # ── WebSocket (iFlytek) ──
    "websocket",
    "websocket._core",
    "websocket._http",
    "websocket._socket",
    "websocket._app",
    # ── YAML ──
    "yaml",
    # ── edge-tts ──
    "edge_tts",
    "edge_tts.util",
    # ── PyQt6 essential ──
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtWidgets",
    "PyQt6.sip",
    # ── certifi ──
    "certifi",
    # ── cryptography (if available, for SSL cert merging) ──
]

# Add whisper imports if available
if _has_whisper:
    hiddenimports.extend([
        "faster_whisper",
        "ctranslate2",
        "tokenizers",
        "tiktoken",
    ])

if _has_sapi:
    hiddenimports.extend([
        "win32com",
        "win32com.client",
        "pythoncom",
    ])

# ── Data files ─────────────────────────────────────────────────
datas = [
    # Config files
    (str(ROOT / "config" / "default_config.yaml"), "config"),
    (str(ROOT / "config" / "prompts.yaml"), "config"),
]

# Include certifi's CA bundle
try:
    import certifi
    datas.append((certifi.where(), "certifi"))
except ImportError:
    pass

# ── Qt6 plugins ────────────────────────────────────────────────
try:
    import PyQt6
    qt6_dir = Path(PyQt6.__file__).parent / "Qt6"
    qt_plugins_src = qt6_dir / "plugins"

    if qt_plugins_src.is_dir():
        # platforms/ (qwindows.dll, qoffscreen.dll, etc.)
        platforms_dir = qt_plugins_src / "platforms"
        if platforms_dir.is_dir():
            for dll in platforms_dir.glob("*"):
                datas.append((str(dll), "PyQt6/Qt6/plugins/platforms"))

        # styles/ (qwindowsvistastyle.dll)
        styles_dir = qt_plugins_src / "styles"
        if styles_dir.is_dir():
            for dll in styles_dir.glob("*"):
                datas.append((str(dll), "PyQt6/Qt6/plugins/styles"))

        # imageformats/ (optional but avoids warnings)
        img_dir = qt_plugins_src / "imageformats"
        if img_dir.is_dir():
            for dll in img_dir.glob("*.dll"):
                datas.append((str(dll), "PyQt6/Qt6/plugins/imageformats"))

        # tls/ (for OpenSSL networking in Qt, e.g. qopensslbackend.dll)
        tls_dir = qt_plugins_src / "tls"
        if tls_dir.is_dir():
            for dll in tls_dir.glob("*.dll"):
                datas.append((str(dll), "PyQt6/Qt6/plugins/tls"))

        # sqldrivers/ (bare minimum — avoids warnings)
        sql_dir = qt_plugins_src / "sqldrivers"
        if sql_dir.is_dir():
            for dll in sql_dir.glob("*.dll"):
                datas.append((str(dll), "PyQt6/Qt6/plugins/sqldrivers"))
except ImportError:
    pass

# ── Collect PyAudio DLLs ───────────────────────────────────────
try:
    import pyaudio
    pyaudio_dir = Path(pyaudio.__file__).parent
    for dll in pyaudio_dir.glob("*.dll"):
        datas.append((str(dll), "."))
    for dll in pyaudio_dir.glob("*.pyd"):
        datas.append((str(dll), "."))
except ImportError:
    pass

# ── Collect pywin32 DLLs ───────────────────────────────────────
if _has_sapi:
    try:
        import win32api
        pywin32_system32 = Path(win32api.__file__).parent
        # PythonService.exe and pywintypes*.dll / pythoncom*.dll
        for pattern in ["pythoncom*.dll", "pywintypes*.dll"]:
            for dll in pywin32_system32.glob(pattern):
                datas.append((str(dll), "."))
    except Exception:
        pass

# ── The spec ────────────────────────────────────────────────────
a = Analysis(
    [str(SRC / "main.py")],
    pathex=[str(ROOT), str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(ROOT / "pyinstaller_hooks")],
    hooksconfig={},
    runtime_hooks=[str(ROOT / "pyinstaller_hooks" / "runtime_asyncio.py")],
    excludes=[
        # Exclude huge/unused packages
        "tkinter",
        "matplotlib",
        "pandas",
        "scipy",
        "PIL",
        "cv2",
        "numba",
        "jupyter",
        "IPython",
        "notebook",
        "sympy",
        "tensorflow",
        "torch",
        "sklearn",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AI同声传译助手",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,            # Compress with UPX if available
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,        # Windows GUI: no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,            # TODO: add .ico file path here
)
