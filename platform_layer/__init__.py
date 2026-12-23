"""Platform backend auto-selection (Windows 11 vs MockBackend)."""

from __future__ import annotations

import os
import sys

from platform_layer.base import PlatformBackend
from platform_layer.mock_backend import MockBackend


def create_backend(force_mock: bool = False) -> PlatformBackend:
    """Return WindowsBackend on win32 unless mock mode is explicitly requested."""
    if force_mock or os.environ.get("ENKELPC_MOCK", "").strip() == "1":
        return MockBackend()
    if sys.platform == "win32":
        from platform_layer.windows_backend import WindowsBackend

        return WindowsBackend()
    return MockBackend()
