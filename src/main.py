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


def _ensure_ssl_cert_file():
    """Create a combined CA bundle (certifi + Windows system root certs).

    Python on Windows ships without a system CA certificate bundle (unlike
    macOS where the OS-level keychain is used). Additionally, tools like
    SteamTools / Watt Toolkit install MITM proxy CAs into the Windows
    certificate store that certifi does not include. Without a merged
    bundle, any HTTPS request — including huggingface_hub downloading
    the Whisper model — fails with SSL: CERTIFICATE_VERIFY_FAILED.
    """
    if os.environ.get("SSL_CERT_FILE"):
        return
    try:
        import ssl

        system_pem = None
        if sys.platform == "win32":
            import tempfile
            try:
                from cryptography import x509
                from cryptography.hazmat.primitives import serialization

                pem_entries: list[bytes] = []
                for der, _enc, trust in ssl.enum_certificates("ROOT"):
                    if trust and der:
                        try:
                            cert = x509.load_der_x509_certificate(der)
                            pem_entries.append(
                                cert.public_bytes(serialization.Encoding.PEM)
                            )
                        except Exception:
                            pass

                if pem_entries:
                    fd, system_pem = tempfile.mkstemp(
                        suffix=".pem", prefix="wincerts_"
                    )
                    os.close(fd)
                    with open(system_pem, "wb") as f:
                        for pem in pem_entries:
                            f.write(pem)
            except ImportError:
                # cryptography not installed — skip Windows root CAs
                pass
            except Exception:
                system_pem = None

        import certifi

        combined = certifi.where()
        if system_pem and os.path.isfile(system_pem):
            import tempfile
            fd, combined = tempfile.mkstemp(
                suffix=".pem", prefix="combined_certs_"
            )
            os.close(fd)
            with open(certifi.where(), "rb") as src, open(combined, "wb") as dst:
                dst.write(src.read())
                dst.write(b"\n")
                dst.write(open(system_pem, "rb").read())
            try:
                os.unlink(system_pem)
            except Exception:
                pass

        if os.path.isfile(combined):
            os.environ["SSL_CERT_FILE"] = combined
    except ImportError:
        pass


def _ensure_qt_plugin_path():
    """Point Qt at PyQt6's bundled platform plugins if not already set.

    On macOS with Anaconda, Qt often fails to locate the 'cocoa' platform
    plugin ("Could not find the Qt platform plugin"), because the plugin
    path isn't exported. Set it from the installed PyQt6 package so the GUI
    starts without a manual `export QT_QPA_PLATFORM_PLUGIN_PATH=...`.
    """
    if os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH"):
        return
    try:
        import PyQt6
        plugin_dir = (
            Path(PyQt6.__file__).parent / "Qt6" / "plugins" / "platforms"
        )
        if plugin_dir.is_dir():
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugin_dir)
    except Exception:
        pass  # If PyQt6 isn't importable, the real import below will report it.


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

    # Configure logging (console + logs/app_YYYYMMDD.log) so ASR/translation
    # activity is visible. Without this the app ran with no diagnostics.
    import logging
    from src.utils.logger import setup_logging
    from src.config import config
    level_name = str(config.get("logging.level", "INFO")).upper()
    setup_logging(getattr(logging, level_name, logging.INFO))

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
