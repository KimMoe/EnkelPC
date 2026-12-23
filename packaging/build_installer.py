r"""One-command builder for EnkelPC: PyInstaller (onedir) + Inno Setup installer.

Usage (Windows):
    .venv\Scripts\python.exe packaging\build_installer.py

Outputs:
    dist\EnkelPC\EnkelPC.exe
    dist_installer\EnkelPC-Setup-<version>.exe
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import APP_VERSION  # noqa: E402

DIST_APP = ROOT / "dist" / "EnkelPC"
INSTALLER_DIR = ROOT / "dist_installer"
VOICE_NAME = "no_NO-talesyntese-medium.onnx"

ISCC_CANDIDATES = [
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
]


def fail(message: str) -> None:
    print(f"ERROR: {message}")
    raise SystemExit(1)


def find_iscc() -> Path | None:
    for candidate in ISCC_CANDIDATES:
        if str(candidate) and candidate.is_file():
            return candidate
    found = shutil.which("ISCC") or shutil.which("iscc")
    return Path(found) if found else None


def run(cmd: list[str]) -> None:
    print("> " + " ".join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        fail(f"Command failed with exit code {result.returncode}")


def verify_bundle() -> None:
    if not (DIST_APP / "EnkelPC.exe").is_file():
        fail("dist/EnkelPC/EnkelPC.exe was not created.")
    env_files = [p for p in DIST_APP.rglob("*") if p.is_file() and (p.name.lower() == ".env" or p.name.lower().startswith(".env."))]
    print(f".env files inside dist/EnkelPC: {len(env_files)}")
    if env_files:
        for p in env_files:
            print("  forbidden:", p)
        fail(".env must never be bundled.")
    user_data = [p for p in DIST_APP.rglob("*.json") if p.name.lower() in ("user_prefs.json", "pinned_shortcuts.json")]
    if user_data:
        fail("User data JSON files must never be bundled: " + ", ".join(str(p) for p in user_data))
    voices = list(DIST_APP.rglob(VOICE_NAME))
    print(f"{VOICE_NAME} bundled: {'yes' if voices else 'no'}" + (f" ({voices[0].relative_to(DIST_APP)})" if voices else ""))
    if not voices:
        fail("Norwegian Piper voice is missing from the bundle.")
    if not list(DIST_APP.rglob(VOICE_NAME + ".json")):
        fail("Norwegian Piper voice config (.onnx.json) is missing from the bundle.")
    espeak = [p for p in DIST_APP.rglob("espeak-ng-data") if p.is_dir()]
    print(f"espeak-ng-data bundled: {'yes' if espeak else 'no'}")
    if not espeak:
        fail("Piper espeak-ng-data is missing; Norwegian TTS would not work.")
    icons = list(DIST_APP.rglob("enkelpc.ico"))
    print(f"enkelpc.ico bundled: {'yes' if icons else 'no'}")
    if not icons:
        fail("App icon is missing from the bundle.")


def main() -> int:
    if sys.platform != "win32":
        print("Note: the installer step requires Windows + Inno Setup.")
    for required in (ROOT / "assets" / "enkelpc.ico", ROOT / "data" / "voices" / VOICE_NAME):
        if not required.is_file():
            fail(f"Missing required file: {required}")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        fail("PyInstaller is not installed. Run: python -m pip install pyinstaller")

    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "packaging" / "enkelpc.spec")])
    verify_bundle()

    iscc = find_iscc()
    if iscc is None:
        fail("Inno Setup 6 compiler (ISCC.exe) was not found.")
    run([str(iscc), f"/DMyAppVersion={APP_VERSION}", str(ROOT / "packaging" / "enkelpc.iss")])

    installer = INSTALLER_DIR / f"EnkelPC-Setup-{APP_VERSION}.exe"
    if not installer.is_file():
        fail(f"Installer was not created: {installer}")
    size_mb = installer.stat().st_size / (1024 * 1024)
    print(f"Installer: {installer} ({size_mb:.1f} MB)")
    print("BUILD OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
