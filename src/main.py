"""Application entry point."""

import sys
import os
import io

# ── Encoding fix: ensure stdout/stderr output doesn't crash ──
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name)
    if hasattr(_stream, "buffer") and _stream.encoding.lower() in ("gbk", "cp936", "cp1252"):
        _new_stream = io.TextIOWrapper(
            _stream.buffer, encoding="utf-8", errors="replace"
        )
        setattr(sys, _stream_name, _new_stream)


import argparse
from pathlib import Path
from src.utils.resources import get_app_dir, resolve_resource_dir, get_ssl_cert_dir


# ── HuggingFace cache: prefer local model files ──────────────────
def _ensure_hf_path():
    """Point HF_HOME at a local directory so Whisper models don't need downloading.

    Priority:  1. <exe_dir>/models        ← user drops model here, zero-download
               2. HF_HOME env var          ← already set by user
               3. D:/E: common caches      ← moved off C: for space
               4. default ~/.cache/huggingface
    """
    # Use a fast HuggingFace mirror for downloads if the user hasn't chosen one.
    # The official hub is slow/unreachable in some regions (e.g. behind the GFW),
    # which otherwise makes the first Whisper model download time out.
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

    if os.environ.get("HF_HOME"):
        return

    # Check if a *usable* model directory exists next to the .exe first
    local_models = resolve_resource_dir("models")
    if local_models:
        # Must contain at least one Whisper-like directory or .bin to be usable
        for child in local_models.iterdir():
            name = child.name.lower()
            if child.is_dir() and ("whisper" in name or "faster" in name or "hub" in name or "models--" in name):
                os.environ["HF_HOME"] = str(local_models)
                return
        # Also check for raw model files
        for child in local_models.iterdir():
            if child.suffix in (".bin",) or ("tokenizer" in child.name.lower() or "config" in child.name.lower()):
                os.environ["HF_HOME"] = str(local_models)
                return

    # Fall back to off-C:-drive candidates
    candidates = [
        Path("d:/huggingface_cache"),
        Path("d:/huggingface/hub"),
        Path("e:/huggingface_cache"),
        Path("e:/huggingface/hub"),
    ]
    for p in candidates:
        if p.is_dir():
            os.environ["HF_HOME"] = str(p)
            return


def _ensure_ssl_cert_file():
    """Point SSL_CERT_FILE at a pre-bundled or merged certificate bundle.

    The build script pre-copies certifi's cacert.pem to <app_dir>/ssl/.
    At runtime we only merge Windows system certs when needed (corporate
    proxy CA scenarios), and the merged result persists on disk so it's a
    one-time cost per machine.
    """
    if os.environ.get("SSL_CERT_FILE"):
        return

    try:
        import certifi
    except ImportError:
        return

    ssl_dir = get_ssl_cert_dir()
    bundled = ssl_dir / "cacert.pem"          # pre-placed by build.ps1
    merged = ssl_dir / "combined_cacert.pem"  # written on first run if win-certs needed

    # ── Fast path: bundled certifi file already works for most users ──
    if bundled.is_file():
        os.environ["SSL_CERT_FILE"] = str(bundled)
        return

    # ── Fall back to certifi's own path ──
    from_certifi = Path(certifi.where())
    if from_certifi.is_file():
        os.environ["SSL_CERT_FILE"] = str(from_certifi)
        return

    # ── Last resort: previously merged file ──
    if merged.is_file():
        os.environ["SSL_CERT_FILE"] = str(merged)


def _ensure_qt_plugin_path():
    """Point Qt at PyQt6's bundled platform plugins if not already set."""
    if os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH"):
        return

    # PyInstaller frozen: plugins collected into _MEIPASS/PyQt6/Qt6/plugins/platforms
    if getattr(sys, "frozen", False):
        mp = getattr(sys, "_MEIPASS", None)
        if mp:
            plugin_dir = Path(mp) / "PyQt6" / "Qt6" / "plugins" / "platforms"
            if plugin_dir.is_dir():
                os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugin_dir)
            return

    try:
        import PyQt6
        plugin_dir = Path(PyQt6.__file__).parent / "Qt6" / "plugins" / "platforms"
        if plugin_dir.is_dir():
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugin_dir)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(
        description="AI Simultaneous Interpretation Assistant"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to custom config file",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="Run in CLI mode (no GUI)",
    )
    parser.add_argument(
        "--source",
        choices=["mic", "system"],
        default="mic",
        help="Audio source (default: mic)",
    )
    args = parser.parse_args()

    if args.no_gui:
        print("CLI mode not yet implemented. Use GUI mode.")
        sys.exit(0)

    # Configure logging — in frozen mode writes to <exe_dir>/logs/
    import logging
    from src.utils.logger import setup_logging
    from src.config import config
    level_name = str(config.get("logging.level", "INFO")).upper()
    setup_logging(getattr(logging, level_name, logging.INFO))

    # Resolve Whisper model path — prefers local <exe_dir>/models/
    _ensure_hf_path()

    # Pre-load ctranslate2 native DLLs BEFORE any Qt6 import to avoid
    # segfault on Windows. When PyQt6/Qt6 DLLs load first, they alter the
    # DLL search path in a way that causes ctranslate2's native libraries
    # to crash. This doesn't affect macOS (.dylib uses different mechanism).
    # Must run BEFORE _ensure_qt_plugin_path() because that imports PyQt6.
    try:
        import ctranslate2  # noqa: F401
    except ImportError:
        pass  # ctranslate2 only needed for Whisper engine

    _ensure_qt_plugin_path()
    _ensure_ssl_cert_file()

    from PyQt6.QtWidgets import QApplication
    from src.gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("AI Simultaneous Interpretation Assistant")
    app.setOrganizationName("AI-SIA")

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
