"""Entry point for EnkelPC."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import Any

from config.paths import get_app_home, get_bundle_root, is_frozen

APP_ROOT = get_bundle_root()
APP_USER_MODEL_ID = "EnkelPC.Desktop.App"


def ensure_std_streams() -> None:
    """Under pythonw.exe sys.stdout/sys.stderr are None; give them a safe sink."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:  # noqa: BLE001
        pass


def get_icon_path() -> Path | None:
    for name in ("enkelpc.ico", "enkelpc.png"):
        candidate = APP_ROOT / "assets" / name
        if candidate.exists():
            return candidate
    return None


def install_exception_hook(window_ref: Any) -> None:
    """Log uncaught exceptions and calmly offer a bug report instead of a silent crash."""
    import traceback

    def _hook(exc_type, exc, tb) -> None:  # noqa: ANN001
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            from config.settings import get_logger

            get_logger().error("Uncaught exception:\n%s", text)
        except Exception:  # noqa: BLE001
            pass
        if os.environ.get("ENKELPC_HEADLESS_TESTS") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            if QApplication.instance() is None:
                return
            window = window_ref() if callable(window_ref) else window_ref
            box = QMessageBox(window)
            box.setWindowTitle("EnkelPC")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText("Oi, noe gikk litt galt i EnkelPC. Det er ikke din feil, og du kan fortsette som vanlig.")
            box.setInformativeText("Vil du lage en feilrapport, så den som hjelper deg kan rette feilen?")
            yes = box.addButton("Lag feilrapport", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Nei takk", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is yes and window is not None:
                window.open_bug_report_dialog(text)
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = _hook


def main() -> int:
    ensure_std_streams()
    # Source mode: work relative to the repo. Frozen mode: work in the writable per-user folder.
    os.chdir(get_app_home() if is_frozen() else APP_ROOT)
    set_windows_app_id()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from config.settings import get_logger, load_env
    from ui.main_window import MainWindow

    load_env()
    get_logger().info("EnkelPC starting (executable: %s, frozen: %s)", sys.executable, is_frozen())
    app = QApplication(sys.argv)
    app.setApplicationName("EnkelPC")
    icon_path = get_icon_path()
    icon = QIcon(str(icon_path)) if icon_path else None
    if icon is not None:
        app.setWindowIcon(icon)
    window = MainWindow()
    install_exception_hook(lambda: window)
    if icon is not None:
        window.setWindowIcon(icon)
    window.show()
    window.maybe_show_onboarding()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
