"""
PyInstaller hook for edge-tts — collects submodules and data files.
"""

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

hiddenimports = collect_submodules("edge_tts")
datas = collect_data_files("edge_tts")
