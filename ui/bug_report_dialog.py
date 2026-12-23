"""Elderly-friendly «Send feilrapport» dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from platform_layer.bug_report import (
    build_bug_report,
    build_mailto_url,
    get_bug_report_webhook_url,
    save_bug_report,
    send_bug_report_webhook,
)
from ui.theme import build_stylesheet

INTRO = (
    "Opplevde du noe rart eller en feil? Skriv gjerne en kort linje om hva du prøvde å gjøre (valgfritt). "
    "EnkelPC tar automatisk med teknisk logg — helt uten passord, API-nøkler eller personlige filer."
)
COPIED_MSG = "Kopiert! Nå kan du trykke Ctrl + V i en melding eller e-post."


class WebhookSendWorker(QThread):
    """Sends the report in the background so the GUI never freezes."""

    send_done = Signal(bool, str)

    def __init__(self, report_text: str, webhook_url: str, user_note: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._report = report_text
        self._url = webhook_url
        self._note = user_note

    def run(self) -> None:
        try:
            ok, msg = send_bug_report_webhook(self._report, self._url, user_note=self._note)
        except Exception:  # noqa: BLE001
            from platform_layer.bug_report import WEBHOOK_FAIL_MSG

            ok, msg = False, WEBHOOK_FAIL_MSG
        self.send_done.emit(ok, msg)


def _worker_running(worker) -> bool:  # noqa: ANN001
    if worker is None:
        return False
    try:
        return shiboken6.isValid(worker) and bool(worker.isRunning())
    except RuntimeError:
        return False


class BugReportDialog(QDialog):
    def __init__(
        self,
        app_root: Path,
        backend: Any = None,
        prefs: dict[str, Any] | None = None,
        error_traceback: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_root = Path(app_root)
        self.backend = backend
        self.error_traceback = error_traceback or ""
        self.reports_dir = self.app_root / "data" / "feilrapporter"
        self.saved_path: Path | None = None
        self.webhook_url = get_bug_report_webhook_url()
        self._send_worker: WebhookSendWorker | None = None
        prefs = prefs or {}
        self.setWindowTitle("Send feilrapport")
        self.setMinimumSize(720, 600)
        self.setStyleSheet(build_stylesheet(str(prefs.get("theme", "light")), bool(prefs.get("large_text", False))))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        title = QLabel("Send feilrapport")
        title.setObjectName("SectionTitle")
        lay.addWidget(title)
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        lay.addWidget(intro)

        lay.addWidget(QLabel("Hva prøvde du å gjøre? (valgfritt)"))
        self.note_edit = QPlainTextEdit()
        self.note_edit.setPlaceholderText("For eksempel: Jeg trykket på «Rydd plass», og så skjedde ingenting.")
        self.note_edit.setFixedHeight(80)
        self.note_edit.textChanged.connect(self.refresh_preview)
        lay.addWidget(self.note_edit)

        lbl = QLabel("Dette blir med i rapporten:")
        lbl.setObjectName("MutedText")
        lay.addWidget(lbl)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.preview.setFont(mono)
        lay.addWidget(self.preview, 1)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        lay.addWidget(self.status_label)

        row = QHBoxLayout()
        self.send_btn = QPushButton("Send feilrapport nå")
        self.send_btn.setObjectName("PrimaryButton")
        self.send_btn.clicked.connect(self.send_now)
        self.copy_btn = QPushButton("Kopier feilrapport")
        self.copy_btn.clicked.connect(self.copy_report)
        if self.webhook_url:
            self.send_btn.setDefault(True)
        else:
            self.copy_btn.setObjectName("PrimaryButton")
            self.copy_btn.setDefault(True)
        self.email_btn = QPushButton("Åpne i e-postprogram")
        self.email_btn.clicked.connect(self.open_in_email)
        self.folder_btn = QPushButton("Åpne rapportmappe" if self.webhook_url else "Åpne mappen med rapportfilen")
        self.folder_btn.clicked.connect(self.open_folder)
        self.close_btn = QPushButton("Lukk")
        self.close_btn.clicked.connect(self.reject)
        if self.webhook_url:
            buttons = (self.send_btn, self.copy_btn, self.folder_btn)
        else:
            buttons = (self.copy_btn, self.email_btn, self.folder_btn)
        for b in buttons:
            row.addWidget(b)
        self.send_btn.setVisible(bool(self.webhook_url))
        self.email_btn.setVisible(not self.webhook_url)
        row.addStretch(1)
        row.addWidget(self.close_btn)
        lay.addLayout(row)
        self.refresh_preview()

    def report_text(self) -> str:
        return build_bug_report(self.app_root, self.note_edit.toPlainText(), self.error_traceback)

    def refresh_preview(self) -> None:
        self.preview.setPlainText(self.report_text())

    def _show_status(self, text: str, ok: bool = True) -> None:
        color = "#1e7d32" if ok else "#b3261e"
        self.status_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.status_label.setText(text)

    def save(self) -> Path | None:
        text = self.report_text()
        try:
            self.saved_path = save_bug_report(text, self.reports_dir)
        except OSError:
            self.saved_path = None
        return self.saved_path

    def send_now(self) -> None:
        if not self.webhook_url or _worker_running(self._send_worker):
            return
        self.save()
        self.send_btn.setEnabled(False)
        self.status_label.setStyleSheet("")
        self.status_label.setText("Sender feilrapport…")
        worker = WebhookSendWorker(self.report_text(), self.webhook_url, self.note_edit.toPlainText(), parent=self)
        worker.send_done.connect(self._on_send_done)
        worker.finished.connect(lambda w=worker: self._clear_send_worker(w))
        self._send_worker = worker
        worker.start()

    def _clear_send_worker(self, worker) -> None:  # noqa: ANN001
        if self._send_worker is worker:
            self._send_worker = None
        worker.deleteLater()

    def _on_send_done(self, ok: bool, msg: str) -> None:
        self._show_status(msg, ok=ok)
        if not ok:
            self.send_btn.setEnabled(True)

    def done(self, result: int) -> None:  # noqa: D401
        if _worker_running(self._send_worker):
            self._send_worker.wait(16000)
        super().done(result)

    def copy_report(self) -> None:
        self.save()
        QApplication.clipboard().setText(self.report_text())
        self._show_status(COPIED_MSG)

    def open_in_email(self) -> None:
        path = self.save()
        url = build_mailto_url(self.report_text(), path)
        ok = False
        try:
            if self.backend is not None and hasattr(self.backend, "open_url"):
                ok = bool(getattr(self.backend.open_url(url), "ok", True))
            else:
                ok = QDesktopServices.openUrl(QUrl(url))
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            self._show_status("E-postprogrammet ble åpnet med rapporten. Skriv inn mottaker og trykk Send.")
        else:
            self._show_status("Fant ikke noe e-postprogram. Trykk «Kopier feilrapport» og lim inn i en melding i stedet.", ok=False)

    def open_folder(self) -> None:
        self.save()
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        try:
            if self.backend is not None and hasattr(self.backend, "open_folder"):
                self.backend.open_folder(self.reports_dir, "Feilrapporter")
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.reports_dir)))
            self._show_status("Mappen med rapportfilen er åpnet.")
        except Exception:  # noqa: BLE001
            self._show_status("Kunne ikke åpne mappen.", ok=False)
