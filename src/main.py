"""Application entry point."""

import sys
import os
import io

# ── Encoding fix: ensure stdout/stderr output doesn't crash ──
# Chinese device names contain non-GBK characters on Windows.
# Wrap stdout/stderr in UTF-8 with error replacement.
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name)
    if hasattr(_stream, "buffer") and _stream.encoding.lower() in ("gbk", "cp936", "cp1252"):
        _new_stream = io.TextIOWrapper(
            _stream.buffer, encoding="utf-8", errors="replace"
        )
        setattr(sys, _stream_name, _new_stream)


import argparse
from pathlib import Path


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
