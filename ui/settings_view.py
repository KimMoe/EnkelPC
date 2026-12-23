"""Settings view: display mode, theme, hotkey, AI/privacy status, bank/email prefs, and browser passwords."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class SettingsView(QWidget):
    """Innstillinger view with calm grouped cards."""

    prefs_updated = Signal(dict)
    create_shortcut_requested = Signal()
    show_onboarding_requested = Signal()
    bug_report_requested = Signal()
    api_setup_requested = Signal()
    check_update_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        self._root = QVBoxLayout(container)
        self._root.setContentsMargins(28, 24, 28, 28)
        self._root.setSpacing(16)
        scroll.setWidget(container)

        title = QLabel("Innstillinger")
        title.setObjectName("PageTitle")
        self._root.addWidget(title)

        sub = QLabel("Tilpass EnkelPC til hvordan du – eller den du hjelper – liker å bruke PC-en.")
        sub.setObjectName("MutedText")
        sub.setWordWrap(True)
        self._root.addWidget(sub)

        self._build_display_card()
        self._build_setup_card()
        self._build_hotkey_card()
        self._build_ai_privacy_card()
        self._build_personal_choices_card()
        self._root.addStretch(1)

    def _build_display_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        lbl = QLabel("Visning")
        lbl.setObjectName("SectionTitle")
        lay.addWidget(lbl)

        self._simple_cb = QCheckBox("Stor tekst (ca. 145 % større skrift og knapper i hele appen)")
        self._simple_cb.stateChanged.connect(self._emit_display_change)
        lay.addWidget(self._simple_cb)

        theme_row = QHBoxLayout()
        t_lbl = QLabel("Fargetema:")
        self._theme_combo = QComboBox()
        self._theme_combo.addItem("Lys modus (anbefalt på dagtid)", "light")
        self._theme_combo.addItem("Mørk modus (behagelig på kvelden)", "dark")
        self._theme_combo.currentIndexChanged.connect(self._emit_display_change)
        theme_row.addWidget(t_lbl)
        theme_row.addWidget(self._theme_combo)
        theme_row.addStretch(1)
        lay.addLayout(theme_row)

        self._root.addWidget(card)

    def _build_setup_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)
        lbl = QLabel("Oppsett og snarvei")
        lbl.setObjectName("SectionTitle")
        lay.addWidget(lbl)
        row = QHBoxLayout()
        self.shortcut_btn = QPushButton("Lag snarvei på skrivebordet")
        self.shortcut_btn.clicked.connect(self.create_shortcut_requested.emit)
        self.onboarding_btn = QPushButton("Vis «Kom i gang»-veiviseren på nytt")
        self.onboarding_btn.clicked.connect(self.show_onboarding_requested.emit)
        row.addWidget(self.shortcut_btn)
        row.addWidget(self.onboarding_btn)
        row.addStretch(1)
        lay.addLayout(row)
        help_row = QHBoxLayout()
        self.bug_report_btn = QPushButton("Send feilrapport")
        self.bug_report_btn.clicked.connect(self.bug_report_requested.emit)
        help_row.addWidget(self.bug_report_btn)
        from config.settings import APP_VERSION

        self.version_label = QLabel(f"Versjon {APP_VERSION}")
        self.version_label.setObjectName("MutedText")
        help_row.addWidget(self.version_label)
        self.check_update_btn = QPushButton("Se etter oppdatering")
        self.check_update_btn.clicked.connect(self.check_update_requested.emit)
        help_row.addWidget(self.check_update_btn)
        help_row.addStretch(1)
        lay.addLayout(help_row)
        keys_row = QHBoxLayout()
        self.api_setup_btn = QPushButton("AI-nøkkel og feilrapport")
        self.api_setup_btn.clicked.connect(self.api_setup_requested.emit)
        keys_row.addWidget(self.api_setup_btn)
        keys_row.addStretch(1)
        lay.addLayout(keys_row)
        self.setup_status = QLabel("")
        self.setup_status.setObjectName("MutedText")
        self.setup_status.setWordWrap(True)
        lay.addWidget(self.setup_status)
        self._root.addWidget(card)

    def set_setup_status(self, text: str) -> None:
        self.setup_status.setText(text)

    def _build_hotkey_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)

        lbl = QLabel("Hurtigtast")
        lbl.setObjectName("SectionTitle")
        self._hotkey_cb = QCheckBox("Aktiver global hurtigtast (Ctrl+Shift+Mellomrom) for å hente fram EnkelPC")
        self._hotkey_cb.stateChanged.connect(self._emit_display_change)
        self._hotkey_status = QLabel("Status: Klar")
        self._hotkey_status.setObjectName("MutedText")
        self._hotkey_status.setWordWrap(True)

        lay.addWidget(lbl)
        lay.addWidget(self._hotkey_cb)
        lay.addWidget(self._hotkey_status)
        self._root.addWidget(card)

    def _build_ai_privacy_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)

        lbl = QLabel("AI og personvern")
        lbl.setObjectName("SectionTitle")
        self._ai_status = QLabel("")
        self._ai_status.setWordWrap(True)
        privacy_note = QLabel(
            "• Lokal lenkesjekk sender aldri nettverksforespørsler til ukjente lenker.\n"
            "• Skjermbilder og filutdrag sendes aldri til AI før du ser over dem og trykker Ja.\n"
            "• EnkelPC fungerer også helt uten API-nøkkel i lokal modus."
        )
        privacy_note.setObjectName("MutedText")
        privacy_note.setWordWrap(True)

        lay.addWidget(lbl)
        lay.addWidget(self._ai_status)
        lay.addWidget(privacy_note)
        self._root.addWidget(card)

    def _build_personal_choices_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        lbl = QLabel("Mine faste valg")
        lbl.setObjectName("SectionTitle")
        lay.addWidget(lbl)

        bank_row = QHBoxLayout()
        bank_row.addWidget(QLabel("Min bank:"))
        self._bank_combo = QComboBox()
        for label, key in (
            ("SpareBank 1", "sparebank1"),
            ("DNB", "dnb"),
            ("Nordea", "nordea"),
            ("Sbanken", "sbanken"),
            ("Danske Bank", "danskebank"),
        ):
            self._bank_combo.addItem(label, key)
        bank_row.addWidget(self._bank_combo)
        bank_row.addStretch(1)
        lay.addLayout(bank_row)

        mail_row = QHBoxLayout()
        mail_row.addWidget(QLabel("Min e-post:"))
        self._mail_combo = QComboBox()
        for label, key in (
            ("Outlook", "outlook_web"),
            ("Gmail", "gmail"),
            ("Online.no", "online_epost"),
            ("Yahoo Mail", "yahoo_mail"),
        ):
            self._mail_combo.addItem(label, key)
        mail_row.addWidget(self._mail_combo)
        mail_row.addStretch(1)
        lay.addLayout(mail_row)

        save_row = QHBoxLayout()
        save_btn = QPushButton("Lagre valg")
        save_btn.setObjectName("PrimaryButton")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.clicked.connect(self._emit_personal_save)
        self._saved_lbl = QLabel("")
        self._saved_lbl.setObjectName("MutedText")
        save_row.addWidget(save_btn)
        save_row.addWidget(self._saved_lbl)
        save_row.addStretch(1)
        lay.addLayout(save_row)

        self._root.addWidget(card)

    def load_state(self, prefs: dict[str, Any], ai_configured: bool, hotkey_status: str) -> None:
        self._simple_cb.blockSignals(True)
        self._theme_combo.blockSignals(True)
        self._hotkey_cb.blockSignals(True)

        self._simple_cb.setChecked(bool(prefs.get("large_text", False)))
        idx_t = self._theme_combo.findData(prefs.get("theme", "light"))
        if idx_t >= 0:
            self._theme_combo.setCurrentIndex(idx_t)
        self._hotkey_cb.setChecked(bool(prefs.get("hotkey_enabled", True)))

        idx_b = self._bank_combo.findData(prefs.get("bank", "sparebank1"))
        if idx_b >= 0:
            self._bank_combo.setCurrentIndex(idx_b)
        idx_m = self._mail_combo.findData(prefs.get("email", "outlook_web"))
        if idx_m >= 0:
            self._mail_combo.setCurrentIndex(idx_m)

        self._simple_cb.blockSignals(False)
        self._theme_combo.blockSignals(False)
        self._hotkey_cb.blockSignals(False)

        self._hotkey_status.setText(f"Status: {hotkey_status}")
        if ai_configured:
            self._ai_status.setText("Status: Gemini AI er tilkoblet (AI-nøkkel er lagt inn).")
        else:
            self._ai_status.setText(
                "Status: Lokal modus (ingen AI-nøkkel lagt inn ennå – se «AI-nøkkel og feilrapport»). "
                "Kommandoer, rutiner, filsøk og lokal lenkesjekk virker som vanlig."
            )

    def _emit_display_change(self) -> None:
        self.prefs_updated.emit(
            {
                "large_text": self._simple_cb.isChecked(),
                "theme": self._theme_combo.currentData(),
                "hotkey_enabled": self._hotkey_cb.isChecked(),
            }
        )

    def _emit_personal_save(self) -> None:
        self.prefs_updated.emit(
            {
                "bank": self._bank_combo.currentData(),
                "email": self._mail_combo.currentData(),
            }
        )
        self._saved_lbl.setText("Lagret!")
