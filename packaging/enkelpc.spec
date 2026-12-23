# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for EnkelPC (onedir, windowed, no console).

Bundles: assets/, config/*.json, demo_files/, data/voices/no_NO-talesyntese-medium.onnx(+.json),
and the Piper TTS package data (espeak-ng-data etc.).
NEVER bundles .env or user data (*.json prefs, logs, bug reports).
"""

import importlib.util
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

SPEC_DIR = Path(SPECPATH).resolve()  # noqa: F821
ROOT = SPEC_DIR.parent

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "config" / "catalog.json"), "config"),
    (str(ROOT / "config" / "routines.json"), "config"),
    (str(ROOT / "data" / "voices" / "no_NO-talesyntese-medium.onnx"), "data/voices"),
    (str(ROOT / "data" / "voices" / "no_NO-talesyntese-medium.onnx.json"), "data/voices"),
]
if (ROOT / "demo_files").is_dir():
    datas.append((str(ROOT / "demo_files"), "demo_files"))

binaries = []
hiddenimports = []
for package in ("piper_tts", "piper", "onnxruntime"):
    if importlib.util.find_spec(package) is None:
        continue
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    # Skip the unused "piper" shim if it only re-exports piper_tts and has no data.
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

hiddenimports += ["piper_tts.voice", "piper_tts.espeakbridge"]

a = Analysis(  # noqa: F821
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore"],
    noarchive=False,
)

# Safety net: drop any .env or user data JSON that a hook might have pulled in.
def _forbidden(dest_name: str) -> bool:
    name = dest_name.replace("\\", "/")
    base = name.rsplit("/", 1)[-1].lower()
    if base == ".env" or base.startswith(".env."):
        return True
    return name.lower() in ("data/user_prefs.json", "data/pinned_shortcuts.json", "data/routines.json")

a.datas = [entry for entry in a.datas if not _forbidden(entry[0])]

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EnkelPC",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "enkelpc.ico"),
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EnkelPC",
)
