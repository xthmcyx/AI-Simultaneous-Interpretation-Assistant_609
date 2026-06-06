"""
PyInstaller hook for PyQt6 — ensures all Qt6 plugin DLLs are collected.

PyInstaller's default Qt6 hook often misses:
- platforms/qwindows.dll
- styles/qwindowsvistastyle.dll
- tls/qopensslbackend.dll
"""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Collect all PyQt6 submodules (dynamic imports in Qt framework)
hiddenimports = collect_submodules("PyQt6")

# Collect Qt6 plugin data files (platforms, styles, etc.)
datas = collect_data_files("PyQt6", subdir="Qt6", include_py_files=False)
