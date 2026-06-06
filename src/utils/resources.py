"""Resource path resolution for both dev and PyInstaller frozen modes.

Priority order for every resource lookup:
  1. <exe_dir>/<path>          — user can drop files here to override
  2. sys._MEIPASS/<path>       — PyInstaller single-file extraction
  3. <project_root>/<path>     — dev mode from source

This keeps most content on disk next to the .exe so the app doesn't
need to download anything at runtime — fewer moving parts, fewer errors.
"""

import os
import sys
from pathlib import Path
from typing import Optional


def get_app_dir() -> Path:
    """Directory containing the running executable (frozen) or project root (dev).

    This is the single most important path: when the user extracts our zip,
    everything lives in or under this directory.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    else:
        # src/utils/resources.py  →  src/utils  →  src  →  project root
        return Path(__file__).parent.parent.parent


def get_bundled_dir() -> Optional[Path]:
    """PyInstaller's _MEIPASS extraction directory (only meaningful when frozen).

    In --onedir mode this is the directory alongside the .exe containing
    collected Python packages; in --onefile mode it's a temp directory.
    """
    if getattr(sys, "frozen", False):
        mp = getattr(sys, "_MEIPASS", None)
        if mp:
            return Path(mp)
    return None


def _project_root() -> Path:
    """Project root regardless of mode — for dev-time fallbacks only."""
    return Path(__file__).parent.parent.parent


# ── File lookup ──────────────────────────────────────────────────

def resolve_resource(relative_path: str) -> Optional[Path]:
    """Find a resource **file**, checking in priority order.

    Returns the first path that exists, or None.
    """
    app_dir = get_app_dir()
    bundled = get_bundled_dir()

    candidates = [app_dir]
    if bundled and bundled != app_dir:
        candidates.append(bundled)
    candidates.append(_project_root())

    for base in candidates:
        p = base / relative_path
        if p.is_file():
            return p
    return None


def resolve_resource_dir(relative_path: str) -> Optional[Path]:
    """Like resolve_resource but for directories."""
    app_dir = get_app_dir()
    bundled = get_bundled_dir()

    candidates = [app_dir]
    if bundled and bundled != app_dir:
        candidates.append(bundled)
    candidates.append(_project_root())

    for base in candidates:
        p = base / relative_path
        if p.is_dir():
            return p
    return None


# ── Specific resource helpers ────────────────────────────────────

def get_ssl_cert_dir() -> Path:
    """Ensure <app_dir>/ssl/ exists and return it.

    During build we pre-copy certifi's cacert.pem here.
    At runtime we *may* write a merged bundle into this dir if the
    Windows cert store merge is needed — but the common path is the
    pre-bundled file is already sufficient.
    """
    d = get_app_dir() / "ssl"
    d.mkdir(exist_ok=True)
    return d


def get_ssl_cert_file() -> Optional[Path]:
    """Return a pre-bundled or previously-merged SSL certificate bundle."""
    d = get_ssl_cert_dir()
    # Pre-bundled file (put there by build.ps1)
    bundled = d / "cacert.pem"
    if bundled.is_file():
        return bundled
    # Previously merged bundle from a prior run
    merged = d / "combined_cacert.pem"
    if merged.is_file():
        return merged
    return None


def get_models_dir() -> Optional[Path]:
    """Return a local directory that contains Whisper model files, if any."""
    for rel in ["models", "whisper_models"]:
        d = resolve_resource_dir(rel)
        if d:
            # Look for telltale files: huggingface cache directories
            # like "models--Systran--faster-whisper-*" or raw .bin files
            entries = list(d.iterdir())
            for e in entries:
                if e.is_dir() and ("whisper" in e.name.lower() or "faster" in e.name.lower()):
                    return d
                if e.suffix in (".bin", ".json", ".model") and "whisper" not in e.name.lower():
                    pass  # single model file, continue checking
            # Also check deeper (one level)
            for e in entries:
                if e.is_dir():
                    for sub in e.iterdir():
                        if sub.suffix in (".bin",) and "model" in sub.name.lower():
                            return d
    return None


def get_log_dir() -> Path:
    """Log directory: <app_dir>/logs when frozen, <project>/logs in dev.

    In frozen mode we write logs next to the .exe so users can find them.
    """
    if getattr(sys, "frozen", False):
        d = get_app_dir() / "logs"
    else:
        d = _project_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d
