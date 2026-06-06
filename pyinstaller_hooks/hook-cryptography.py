"""
PyInstaller hook for cryptography (used for SSL Windows cert merging).
"""

from PyInstaller.utils.hooks import collect_submodules

# cryptography uses dynamic loading heavily
hiddenimports = collect_submodules("cryptography")
hiddenimports += collect_submodules("cryptography.hazmat")
hiddenimports += collect_submodules("cryptography.hazmat.backends")
hiddenimports += collect_submodules("cryptography.hazmat.primitives")
