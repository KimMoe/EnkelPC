"""Background workers and calm confirmation dialog for «Se etter oppdatering»."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from platform_layer.updater import UpdateCheckResult, check_github_release, download_update_installer
from ui.theme import build_stylesheet


class UpdateCheckWorker(QThread):
    finished_check = Signal(object)

    def __init__(self, repo: str, current_version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._repo = repo
        self._current_version = current_version

    def run(self) -> None:
        try:
            result = check_github_release(self._repo, self._current_version)
        except Exception:  # noqa: BLE001
            from platform_layer.updater import MSG_OFFLINE

            result = UpdateCheckResult(ok=False, message_no=MSG_OFFLINE)
        self.finished_check.emit(result)


class UpdateDownloadWorker(QThread):
    finished_download = Signal(bool, str)

    def __init__(self, download_url: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._url = download_url

    def run(self) -> None:
        try:
            path: Path = download_update_installer(self._url)
            self.finished_download.emit(True, str(path))
        except Exception as exc:  # noqa: BLE001
            from platform_layer.updater import MSG_DOWNLOAD_FAILED

            message = str(exc) if isinstance(exc, RuntimeError) else MSG_DOWNLOAD_FAILED
            self.finished_download.emit(False, message)


class UpdateConfirmDialog(QDialog):
    """Ask calmly whether to download and install the new version."""

    def __init__(self, latest_version: str, prefs: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        prefs = prefs or {}
        self.setWindowTitle("Oppdatering av EnkelPC")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(build_stylesheet(str(prefs.get("theme", "light")), bool(prefs.get("large_text", False))))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(14)
        title = QLabel(f"Ny versjon {latest_version} er klar!")
        title.setObjectName("SectionTitle")
        lay.addWidget(title)
        text = QLabel(
            "Vil du laste ned og installere oppdateringen nå? "
            "Alle innstillinger og snarveier bevares. EnkelPC lukkes mens oppdateringen installeres."
        )
        text.setWordWrap(True)
        lay.addWidget(text)
        row = QHBoxLayout()
        row.addStretch(1)
        self.later_btn = QPushButton("Ikke nå")
        self.later_btn.clicked.connect(self.reject)
        self.install_btn = QPushButton("Ja, oppdater nå")
        self.install_btn.setObjectName("PrimaryButton")
        self.install_btn.setDefault(True)
        self.install_btn.clicked.connect(self.accept)
        row.addWidget(self.later_btn)
        row.addWidget(self.install_btn)
        lay.addLayout(row)
