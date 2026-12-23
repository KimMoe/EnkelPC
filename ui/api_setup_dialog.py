"""«AI-nøkkel og feilrapport» dialog: enter Gemini key, Discord webhook and update repo in-app."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config.env_store import load_env_status, save_env_values
from config.settings import DEFAULT_UPDATE_GITHUB_REPO
from config.paths import get_env_file_path
from ui.theme import build_stylesheet

SAVED_PLACEHOLDER = "Lagret ✓ (la stå tomt for å beholde)"
SAVED_MSG = "Lagret! Innstillingene gjelder med en gang."

INTRO = (
    "Her legger den som hjelper deg inn AI-nøkkelen og adressen for feilrapporter. "
    "Det som allerede er lagret, vises aldri. La feltet stå tomt for å beholde det som er lagret."
)


class ApiSetupDialog(QDialog):
    """Masked inputs for secrets; saving writes the .env file and updates os.environ."""

    settings_saved = Signal()

    def __init__(
        self,
        env_path: Path | None = None,
        prefs: dict | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.env_path = Path(env_path) if env_path is not None else get_env_file_path()
        prefs = prefs or {}
        self.setWindowTitle("AI-nøkkel og feilrapport")
        self.setModal(True)
        self.setMinimumWidth(620)
        self.setStyleSheet(build_stylesheet(str(prefs.get("theme", "light")), bool(prefs.get("large_text", False))))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(14)

        title = QLabel("AI-nøkkel og feilrapport")
        title.setObjectName("SectionTitle")
        lay.addWidget(title)

        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        intro.setObjectName("MutedText")
        lay.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.gemini_edit = QLineEdit()
        self.gemini_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_edit.setMinimumHeight(38)
        form.addRow("Gemini API-nøkkel:", self.gemini_edit)

        self.webhook_edit = QLineEdit()
        self.webhook_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.webhook_edit.setMinimumHeight(38)
        form.addRow("Discord feilrapport-webhook:", self.webhook_edit)

        self.repo_edit = QLineEdit()
        self.repo_edit.setPlaceholderText(f"{DEFAULT_UPDATE_GITHUB_REPO} (standard – la stå tomt)")
        self.repo_edit.setMinimumHeight(38)
        form.addRow("GitHub-repo for oppdateringer:", self.repo_edit)
        lay.addLayout(form)

        self.show_cb_row = QHBoxLayout()
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("MutedText")
        lay.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Lukk")
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton("Lagre")
        self.save_btn.setObjectName("PrimaryButton")
        self.save_btn.setDefault(True)
        self.save_btn.clicked.connect(self.save)
        buttons.addWidget(self.cancel_btn)
        buttons.addWidget(self.save_btn)
        lay.addLayout(buttons)

        self.refresh_status()

    def refresh_status(self) -> None:
        status = load_env_status(self.env_path)
        self.gemini_edit.setPlaceholderText(SAVED_PLACEHOLDER if status["has_gemini_key"] else "Lim inn nøkkelen her")
        self.webhook_edit.setPlaceholderText(
            SAVED_PLACEHOLDER if status["has_webhook_url"] else "Valgfritt – lim inn webhook-adressen her"
        )
        self.repo_edit.setText(str(status.get("update_repo") or ""))
        parts = [
            "AI-nøkkel: " + ("lagret ✓" if status["has_gemini_key"] else "ikke lagt inn"),
            "Feilrapport-webhook: " + ("lagret ✓" if status["has_webhook_url"] else "ikke lagt inn"),
        ]
        self.status_label.setText("   •   ".join(parts))

    def save(self) -> bool:
        gemini = self.gemini_edit.text()
        webhook = self.webhook_edit.text()
        repo = self.repo_edit.text()
        try:
            save_env_values(
                self.env_path,
                gemini_api_key=gemini if gemini.strip() else None,
                webhook_url=webhook if webhook.strip() else None,
                update_repo=repo,
            )
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return False
        except OSError:
            self.status_label.setText("Kunne ikke lagre innstillingene på denne PC-en.")
            return False
        self.gemini_edit.clear()
        self.webhook_edit.clear()
        self.refresh_status()
        self.status_label.setText(SAVED_MSG + "   " + self.status_label.text())
        self.settings_saved.emit()
        return True
