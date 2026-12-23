"""Path helpers that separate read-only bundled files from writable user data.

Source mode (running python main.py):
    bundle root = user data root = the repository folder (<repo>/data and <repo>/.env).

Frozen mode (PyInstaller EnkelPC.exe):
    bundle root = sys._MEIPASS (<install dir>/_internal), read-only bundled assets,
        config JSON files and the bundled Norwegian Piper voice.
    user data   = %LOCALAPPDATA%/EnkelPC/data (prefs, log, pinned shortcuts, bug reports).
    .env file   = %LOCALAPPDATA%/EnkelPC/.env (AI key and webhook entered in Settings).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "EnkelPC"


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller (or similar) frozen executable."""
    return bool(getattr(sys, "frozen", False))


def get_bundle_root() -> Path:
    """Return the folder that holds read-only bundled files (assets, config, bundled voices)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_app_home() -> Path:
    """Return the writable per-user application folder (repo root in source mode)."""
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = (Path(base) if base else Path.home()) / APP_DIR_NAME
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return root
    return get_bundle_root()


def get_user_data_dir() -> Path:
    """Return the writable data folder (created if missing)."""
    data_dir = get_app_home() / "data"
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return data_dir


def get_env_file_path() -> Path:
    """Return the .env file that stores the AI key, webhook and update repo."""
    return get_app_home() / ".env"


def get_install_dir() -> Path:
    """Return the folder that contains the running program (exe folder when frozen)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return get_bundle_root()


def find_voice_dirs() -> list[Path]:
    """Return candidate Piper voice folders, user data first, then bundled voices."""
    candidates = [get_user_data_dir() / "voices", get_bundle_root() / "data" / "voices"]
    unique: list[Path] = []
    for candidate in candidates:
        if candidate not in unique:
            unique.append(candidate)
    return unique
