"""Desktop shortcut helpers (console-free pythonw.exe launcher for EnkelPC)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from config.paths import is_frozen

SHORTCUT_NAME = "EnkelPC.lnk"
SHORTCUT_DESCRIPTION = "EnkelPC \u2013 Enkel hjelp p\u00e5 PC-en"

# Paths are passed via environment variables so no string escaping is needed.
_PS_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:ENKELPC_LNK);"
    "$s.TargetPath=$env:ENKELPC_TARGET;"
    "$s.Arguments=$env:ENKELPC_ARGS;"
    "$s.WorkingDirectory=$env:ENKELPC_WORKDIR;"
    "$s.IconLocation=$env:ENKELPC_ICON;"
    "$s.Description=$env:ENKELPC_DESC;"
    "$s.Save()"
)


def resolve_pythonw_executable(app_root: Path) -> Path:
    venv_pythonw = Path(app_root) / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pythonw.exists():
        return venv_pythonw
    sibling = Path(sys.executable).with_name("pythonw.exe")
    if sibling.exists():
        return sibling
    return Path(sys.executable)


def get_desktop_shortcut_path(desktop_dir: Path) -> Path:
    return Path(desktop_dir) / SHORTCUT_NAME


def build_shortcut_spec(app_root: Path, desktop_dir: Path) -> dict[str, str]:
    """Return the environment values used to create the shortcut."""
    app_root = Path(app_root)
    if is_frozen():
        # Installed version: the shortcut starts EnkelPC.exe directly (no console, no arguments).
        exe = Path(sys.executable).resolve()
        target, args, workdir = str(exe), "", str(exe.parent)
        icon = str(exe) + ",0"
    else:
        target = str(resolve_pythonw_executable(app_root))
        args = '"' + str(app_root / "main.py") + '"'
        workdir = str(app_root)
        icon = str(app_root / "assets" / "enkelpc.ico") + ",0"
    return {
        "ENKELPC_LNK": str(get_desktop_shortcut_path(desktop_dir)),
        "ENKELPC_TARGET": target,
        "ENKELPC_ARGS": args,
        "ENKELPC_WORKDIR": workdir,
        "ENKELPC_ICON": icon,
        "ENKELPC_DESC": SHORTCUT_DESCRIPTION,
    }


def build_shortcut_command() -> list[str]:
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS_SCRIPT]


def create_desktop_shortcut_windows(app_root: Path, desktop_dir: Path) -> tuple[bool, str]:
    spec = build_shortcut_spec(app_root, desktop_dir)
    env = dict(os.environ)
    env.update(spec)
    try:
        Path(desktop_dir).mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            build_shortcut_command(), env=env, capture_output=True, text=True, timeout=30, creationflags=flags
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"Kunne ikke lage snarvei: {exc}"
    lnk = Path(spec["ENKELPC_LNK"])
    if result.returncode != 0 or not lnk.exists():
        return False, "Jeg klarte dessverre ikke \u00e5 lage snarveien p\u00e5 skrivebordet."
    return True, "Ferdig! Du finner n\u00e5 EnkelPC-ikonet p\u00e5 skrivebordet."
