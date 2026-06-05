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
        setattr(sys, _stream_name,
                io.TextIOWrapper(_stream.buffer, encoding="utf-8", errors="replace"))
        getattr(sys, _stream_name).encoding = "utf-8"

# ── SSL Workaround for Windows ─────────────────────────────────
# HuggingFace Hub (used by faster-whisper) uses httpx for HTTPS.
# On some Windows systems the CA bundle is incomplete, causing
# CERTIFICATE_VERIFY_FAILED errors when downloading Whisper models.
#
# Usage:
#   $env:HF_HUB_DISABLE_SSL_VERIFY=1    (PowerShell)
#   python -m src.main --no-ssl-verify  (CLI flag)

def _apply_ssl_global_patch():
    """Patch all HTTP library layers to skip SSL verification.

    MUST be called before any downloads occur. Patches:
    1. Python ssl module (built-in)
    2. httpx.Client/AsyncClient (used by huggingface_hub >= 1.0)
    3. huggingface_hub's own client factory (used internally)
    4. urllib3 / requests (used by other packages)
    """
    if os.environ.get("HF_HUB_DISABLE_SSL_VERIFY", "").lower() not in ("1", "true"):
        return False

    # ── 1. Python stdlib SSL ─────────────────────────────────
    import ssl
    ssl._create_default_https_context = ssl._create_unverified_context

    # ── 2. httpx monkey-patch ────────────────────────────────
    try:
        import httpx
        _orig_client_init = httpx.Client.__init__
        def _patched_client_init(self, *args, **kwargs):
            kwargs.setdefault("verify", False)
            _orig_client_init(self, *args, **kwargs)
        httpx.Client.__init__ = _patched_client_init

        _orig_async_init = httpx.AsyncClient.__init__
        def _patched_async_init(self, *args, **kwargs):
            kwargs.setdefault("verify", False)
            _orig_async_init(self, *args, **kwargs)
        httpx.AsyncClient.__init__ = _patched_async_init
    except ImportError:
        pass

    # ── 3. urllib3 (requests, boto3, etc.) ────────────────────
    try:
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass
    try:
        import requests
        requests.packages.urllib3.disable_warnings(
            requests.packages.urllib3.exceptions.InsecureRequestWarning
        )
    except Exception:
        pass

    # ── 4. Environment variables ──────────────────────────────
    os.environ.setdefault("CURL_CA_BUNDLE", "")
    os.environ.setdefault("REQUESTS_CA_BUNDLE", "")
    os.environ.setdefault("SSL_CERT_FILE", "")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    return True


def _pin_hf_client_factory():
    """Register a custom httpx client factory AND thread initialization hook.

    huggingface_hub v1.x uses ThreadPoolExecutor via tqdm.contrib.concurrent.
    The global client factory set via set_client_factory() is NOT inherited by
    worker threads. We monkey-patch ThreadPoolExecutor to ensure our unverified
    client factory is re-registered in every worker before it runs any task.
    """
    try:
        from huggingface_hub.utils._http import set_client_factory
        import httpx

        def _unverified_client_factory() -> httpx.Client:
            return httpx.Client(verify=False, follow_redirects=True)

        set_client_factory(_unverified_client_factory)

        # Also ensure ssl._create_default_https_context is patched for worker threads
        import concurrent.futures
        _orig_init = concurrent.futures.ThreadPoolExecutor.__init__
        def _patched_tpe_init(self, *args, **kwargs):
            kwargs.setdefault("initializer", _ensure_ssl_unverified)
            _orig_init(self, *args, **kwargs)
        concurrent.futures.ThreadPoolExecutor.__init__ = _patched_tpe_init

    except ImportError:
        pass


def _ensure_ssl_unverified():
    """Thread initializer: ensures SSL verification is disabled in every thread."""
    import os, ssl
    ssl._create_default_https_context = ssl._create_unverified_context
    os.environ.setdefault("HF_HUB_DISABLE_SSL_VERIFY", "1")
    # Re-register the client factory in this thread's local context
    try:
        from huggingface_hub.utils._http import set_client_factory, _CLIENT_LOCK
        import httpx

        def _thread_client_factory():
            return httpx.Client(verify=False, follow_redirects=True)

        # Force replacement even if already set
        with _CLIENT_LOCK:
            # pylint: disable=protected-access
            from huggingface_hub.utils._http import _GLOBAL_CLIENT, _GLOBAL_CLIENT_FACTORY
            _GLOBAL_CLIENT_FACTORY[0] = _thread_client_factory
            if _GLOBAL_CLIENT:
                try:
                    _GLOBAL_CLIENT.close()
                except Exception:
                    pass
                _GLOBAL_CLIENT = None
    except Exception:
        pass


# Apply patches at import time (before ANY other imports that might
# trigger HuggingFace downloads)
SSL_PATCHED = _apply_ssl_global_patch()
if SSL_PATCHED:
    _pin_hf_client_factory()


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
    parser.add_argument(
        "--no-ssl-verify",
        action="store_true",
        help="Disable SSL certificate verification (for downloading models)",
    )
    args = parser.parse_args()

    # --no-ssl-verify flag re-enables the patch
    if args.no_ssl_verify and not SSL_PATCHED:
        os.environ["HF_HUB_DISABLE_SSL_VERIFY"] = "1"
        _apply_ssl_global_patch()
        _pin_hf_client_factory()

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
