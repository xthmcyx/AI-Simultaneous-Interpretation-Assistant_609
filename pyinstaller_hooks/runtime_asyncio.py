"""
PyInstaller runtime hook: ensure asyncio uses the correct Windows event loop.

Without this, asyncio may crash in frozen apps on Windows because the
default SelectorEventLoop doesn't support subprocess/pipe operations
used by edge-tts.
"""

import sys
import asyncio

if sys.platform == "win32":
    try:
        # Force ProactorEventLoop on Windows — required for edge-tts subprocess
        loop = asyncio.ProactorEventLoop()
        asyncio.set_event_loop(loop)
    except Exception:
        pass
