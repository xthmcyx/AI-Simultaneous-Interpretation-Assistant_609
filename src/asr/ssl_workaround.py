"""SSL workaround for downloading models on systems with broken CA bundles.

Patches httpx, ssl, urllib3, and requests modules in-place so that
huggingface_hub can download models.
"""

import os
import ssl


def apply_ssl_workaround():
    """Patch HTTP libraries to skip SSL verification."""
    ssl._create_default_https_context = ssl._create_unverified_context
    os.environ.setdefault("HF_HUB_DISABLE_SSL_VERIFY", "1")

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
