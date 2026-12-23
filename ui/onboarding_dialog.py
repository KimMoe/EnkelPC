"""Calm 3-step «Kom i gang» onboarding wizard for first-time EnkelPC users."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QButtonGroup,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from config.settings import load_user_prefs, save_user_prefs
from ui.theme import build_stylesheet

from config.paths import get_bundle_root

ICON_PNG = get_bundle_root() / "assets" / "enkelpc.png"
STEP_COUNT = 3


def _label(text: str, obj: str = "", wrap: bool = True) -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.TextFormat.RichText)
    lbl.setWordWrap(wrap)
    if obj:
        lbl.setObjectName(obj)
    return lbl


def _card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(18, 14, 18, 14)
    lay.setSpacing(8)
    return card, lay


class OnboardingDialog(QDialog):
    """Three pages: welcome, comfort choices (text size + colours), and examples."""

    large_text_changed = Signal(bool)
    theme_changed = Signal(str)
    shortcut_requested = Signal()
    onboarding_finished = Signal(bool)  # True = completed, False = skipped

    def __init__(
        self,
        prefs: dict[str, Any] | None = None,
        has_shortcut: bool = False,
        prefs_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._prefs_path = prefs_path
        self._prefs = dict(prefs) if prefs is not None else load_user_prefs(prefs_path)
        self._theme = "dark" if self._prefs.get("theme") == "dark" else "light"
        self._large_text = bool(self._prefs.get("large_text", False))
        self.setWindowTitle("Kom i gang med EnkelPC")
        self.setModal(True)
        self.setMinimumSize(640, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 20)
        root.setSpacing(14)

        self.step_label = _label("", "MutedText")
        root.addWidget(self.step_label)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_welcome_page())
        self.stack.addWidget(self._build_comfort_page())
        self.stack.addWidget(self._build_examples_page(has_shortcut))
        root.addWidget(self.stack, 1)

        nav = QHBoxLayout()
        self.skip_btn = QPushButton("Hopp over")
        self.back_btn = QPushButton("Tilbake")
        self.next_btn = QPushButton("Neste")
        self.next_btn.setObjectName("PrimaryButton")
        self.next_btn.setDefault(True)
        for b in (self.skip_btn, self.back_btn, self.next_btn):
            b.setMinimumHeight(44)
        nav.addWidget(self.skip_btn)
        nav.addStretch(1)
        nav.addWidget(self.back_btn)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)

        self.skip_btn.clicked.connect(self.skip)
        self.back_btn.clicked.connect(self.go_back)
        self.next_btn.clicked.connect(self.go_next)

        self._apply_style()
        self._update_nav()

    # Pages ---------------------------------------------------------------
    def _build_welcome_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(14)
        head = QHBoxLayout()
        icon = QLabel()
        if ICON_PNG.exists():
            icon.setPixmap(
                QPixmap(str(ICON_PNG)).scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        icon.setFixedSize(64, 64)
        head.addWidget(icon)
        head.addWidget(_label("Velkommen til EnkelPC", "PageTitle"), 1)
        lay.addLayout(head)
        lay.addWidget(
            _label(
                "EnkelPC er din rolige hjelper på datamaskinen. Du forteller hva du vil gjøre, "
                "så hjelper jeg deg steg for steg."
            )
        )
        card, cl = _card()
        for text in (
            "Skriv eller trykk på <b>Snakk</b> – bruk helt vanlig norsk.",
            "Jeg spør alltid først før noe installeres, endres eller slettes.",
            "Du kan ikke ødelegge noe ved å prøve deg frem.",
        ):
            cl.addWidget(_label("✔&nbsp;&nbsp;" + text))
        lay.addWidget(card)
        lay.addStretch(1)
        return page

    def _build_comfort_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(14)
        lay.addWidget(_label("Velg hva som er mest behagelig for øynene", "PageTitle"))
        lay.addWidget(_label("Du ser endringen med en gang. Du kan alltid endre dette senere i Innstillinger.", "MutedText"))

        size_card, sl = _card()
        sl.addWidget(_label("Skriftstørrelse", "SectionTitle"))
        self.normal_text_rb = QRadioButton("Vanlig tekst")
        self.large_text_rb = QRadioButton("Stor tekst (anbefalt hvis liten skrift er slitsom)")
        self._size_group = QButtonGroup(self)
        self._size_group.addButton(self.normal_text_rb)
        self._size_group.addButton(self.large_text_rb)
        (self.large_text_rb if self._large_text else self.normal_text_rb).setChecked(True)
        sl.addWidget(self.normal_text_rb)
        sl.addWidget(self.large_text_rb)
        lay.addWidget(size_card)

        theme_card, tl = _card()
        tl.addWidget(_label("Farger", "SectionTitle"))
        self.light_rb = QRadioButton("Lys bakgrunn")
        self.dark_rb = QRadioButton("Mørk bakgrunn")
        self._theme_group = QButtonGroup(self)
        self._theme_group.addButton(self.light_rb)
        self._theme_group.addButton(self.dark_rb)
        (self.dark_rb if self._theme == "dark" else self.light_rb).setChecked(True)
        tl.addWidget(self.light_rb)
        tl.addWidget(self.dark_rb)
        lay.addWidget(theme_card)
        lay.addStretch(1)

        self.large_text_rb.toggled.connect(self._on_size_toggled)
        self.dark_rb.toggled.connect(self._on_theme_toggled)
        return page

    def _build_examples_page(self, has_shortcut: bool) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(12)
        lay.addWidget(_label("Tre enkle ting du kan prøve", "PageTitle"))
        lay.addWidget(_label("Skriv dette i feltet på Hjem, eller trykk på Snakk og si det høyt:", "MutedText"))
        for title, sub in (
            ("«Åpne VG» eller «Åpne nettbanken»", "Jeg åpner riktig nettside for deg."),
            ("«Finn bildene mine fra 2016»", "Jeg viser bildene dine fra det året."),
            ("«Sjekk hva som er på skjermen min»", "Jeg sjekker om noe ser ut som svindel."),
        ):
            card, cl = _card()
            cl.addWidget(_label(f"<b>{title}</b>"))
            cl.addWidget(_label(sub, "MutedText"))
            lay.addWidget(card)
        self.shortcut_cb = QCheckBox("Lag snarvei til EnkelPC på skrivebordet")
        self.shortcut_cb.setChecked(not has_shortcut)
        lay.addWidget(self.shortcut_cb)
        lay.addStretch(1)
        return page

    # Behaviour -----------------------------------------------------------
    def _apply_style(self) -> None:
        self.setStyleSheet(build_stylesheet(theme=self._theme, large_text=self._large_text))

    def _on_size_toggled(self, checked: bool) -> None:
        self._large_text = bool(checked)
        self._apply_style()
        self.large_text_changed.emit(self._large_text)

    def _on_theme_toggled(self, checked: bool) -> None:
        self._theme = "dark" if checked else "light"
        self._apply_style()
        self.theme_changed.emit(self._theme)

    def current_step(self) -> int:
        return self.stack.currentIndex() + 1

    def _update_nav(self) -> None:
        step = self.current_step()
        self.step_label.setText(f"Steg {step} av {STEP_COUNT}")
        self.back_btn.setEnabled(step > 1)
        self.next_btn.setText("Kom i gang" if step == STEP_COUNT else "Neste")

    def go_next(self) -> None:
        if self.current_step() >= STEP_COUNT:
            self.finish()
            return
        self.stack.setCurrentIndex(self.stack.currentIndex() + 1)
        self._update_nav()

    def go_back(self) -> None:
        if self.stack.currentIndex() > 0:
            self.stack.setCurrentIndex(self.stack.currentIndex() - 1)
        self._update_nav()

    def _mark_completed(self) -> None:
        prefs = load_user_prefs(self._prefs_path)
        prefs.update({"onboarding_completed": True, "theme": self._theme, "large_text": self._large_text})
        self._prefs = save_user_prefs(prefs, self._prefs_path)

    def finish(self) -> None:
        self._mark_completed()
        if self.shortcut_cb.isChecked():
            self.shortcut_requested.emit()
        self.onboarding_finished.emit(True)
        self.accept()

    def skip(self) -> None:
        self._mark_completed()
        self.onboarding_finished.emit(False)
        self.reject()
