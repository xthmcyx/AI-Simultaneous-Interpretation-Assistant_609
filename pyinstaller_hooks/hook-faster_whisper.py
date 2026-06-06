"""
PyInstaller hook for faster-whisper and ctranslate2.

faster-whisper uses ctranslate2 which bundles native .dll/.so files.
PyInstaller's default scanner doesn't detect these.
"""

from PyInstaller.utils.hooks import collect_submodules, collect_dynamic_libs

hiddenimports = collect_submodules("faster_whisper")
hiddenimports += collect_submodules("ctranslate2")

# Collect ctranslate2 native libraries
binaries = collect_dynamic_libs("ctranslate2")
