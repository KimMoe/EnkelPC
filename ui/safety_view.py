"""Safety view: screenshot scam check/explainer, 100% local link/text inspector, and emergency guide."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from safety.link_inspector import StaticScamReport
from ui.markdown_utils import markdown_to_html
from ui.theme import get_base_font_px, get_palette


class SafetyView(QWidget):
    """Trygghet view for anti-scam checks, screen translation, and emergency help."""

    screenshot_requested = Signal(str)  # "scam" | "explain"
    screenshot_approved = Signal(str)   # "scam" | "explain"
    screenshot_cancelled = Signal()
    screen_check_requested = Signal()  # reuse Hjem explain-screen flow
    text_check_requested = Signal(str)
    official_site_requested = Signal(str)  # safe catalog key or verified url

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pending_mode = ""
        self._official_url = ""
        self._theme = "light"
        self._large_text = False
        self._last_result_md = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        self._root = QVBoxLayout(container)
        self._root.setContentsMargins(28, 18, 28, 24)
        self._root.setSpacing(13)
        scroll.setWidget(container)

        title = QLabel("Trygghet og svindelsjekk")
        title.setObjectName("PageTitle")
        self._root.addWidget(title)

        sub = QLabel(
            "Er du usikker på en e-post, en melding, en nettside eller noe på skjermen? "
            "Sjekk det her – helt rolig og uten å klikke på lenker."
        )
        sub.setObjectName("MutedText")
        sub.setWordWrap(True)
        self._root.addWidget(sub)

        self._build_screen_cards()
        self._build_screenshot_preview_card()
        self._build_local_inspector_card()
        self._build_result_cards()
        self._build_emergency_card()
        self._root.addStretch(1)

    def _build_screen_cards(self) -> None:
        # One clear screen-check entry point. It reuses the Hjem explain-screen
        # flow (preview, consent, explanation and scam warning banner).
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)
        title = QLabel("🛡️  Sjekk det du ser på skjermen")
        title.setObjectName("SectionTitle")
        title.setWordWrap(True)
        desc = QLabel(
            "La e-posten, nettsiden eller meldingen stå oppe, og trykk på knappen. "
            "Du ser bildet først, og ingenting sendes før du sier ja. "
            "Du får en enkel forklaring og beskjed hvis noe ser ut som svindel."
        )
        desc.setObjectName("MutedText")
        desc.setWordWrap(True)
        self._screen_check_btn = QPushButton("Sjekk det som er på skjermen min")
        self._screen_check_btn.setObjectName("PrimaryButton")
        self._screen_check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screen_check_btn.clicked.connect(self.screen_check_requested.emit)
        lay.addWidget(title)
        lay.addWidget(desc)
        lay.addWidget(self._screen_check_btn)
        self._root.addWidget(card)

    def _build_screenshot_preview_card(self) -> None:
        self._preview_card = QFrame()
        self._preview_card.setObjectName("WarnCard")
        lay = QVBoxLayout(self._preview_card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        self._preview_title = QLabel("Se over skjermbildet før det sendes")
        self._preview_title.setObjectName("SectionTitle")
        self._preview_note = QLabel(
            "Kontroller at bildet ikke viser passord eller sensitive koder. Trykk Ja hvis EnkelPC skal analysere det."
        )
        self._preview_note.setWordWrap(True)

        self._preview_img = QLabel()
        self._preview_img.setAlignment(Qt.AlignmentFlag.AlignCenter)

        btns = QHBoxLayout()
        yes_btn = QPushButton("Ja, analyser bildet")
        yes_btn.setObjectName("PrimaryButton")
        yes_btn.clicked.connect(self._approve_screenshot)
        no_btn = QPushButton("Avbryt")
        no_btn.setObjectName("SecondaryButton")
        no_btn.clicked.connect(self._cancel_screenshot)
        btns.addWidget(yes_btn)
        btns.addWidget(no_btn)
        btns.addStretch(1)

        lay.addWidget(self._preview_title)
        lay.addWidget(self._preview_note)
        lay.addWidget(self._preview_img)
        lay.addLayout(btns)
        self._preview_card.setVisible(False)
        self._root.addWidget(self._preview_card)

    def _build_local_inspector_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        lbl = QLabel("Lim inn en mistenkelig e-post, melding eller lenke")
        lbl.setObjectName("SectionTitle")
        note = QLabel(
            "Sjekkes 100 % lokalt på PC-en din uten å åpne eller kontakte lenken (varsler aldri svindleren). "
            "Fikk du en SMS på mobilen? Da kan du bare skrive kort hva den sier."
        )
        note.setObjectName("MutedText")
        note.setWordWrap(True)

        self._text_input = QPlainTextEdit()
        self._text_input.setPlaceholderText(
            "Lim inn en e-post, en melding eller en lenke her – eller skriv kort hva det står…"
        )
        self._text_input.setMinimumHeight(68)
        self._text_input.setMaximumHeight(82)

        btn_row = QHBoxLayout()
        check_btn = QPushButton("Sjekk lokalt nå")
        check_btn.setObjectName("PrimaryButton")
        check_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        check_btn.clicked.connect(self._submit_text)

        clear_btn = QPushButton("Tøm feltet")
        clear_btn.setObjectName("SecondaryButton")
        clear_btn.clicked.connect(self.clear_result)

        btn_row.addWidget(check_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)

        lay.addWidget(lbl)
        lay.addWidget(note)
        lay.addWidget(self._text_input)
        lay.addLayout(btn_row)
        self._root.addWidget(card)

    def _build_result_cards(self) -> None:
        self._result_card = QFrame()
        self._result_card.setObjectName("Card")
        lay = QVBoxLayout(self._result_card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        self._result_title = QLabel("")
        self._result_title.setObjectName("SectionTitle")
        self._result_title.setWordWrap(True)
        self._result_body = QLabel("")
        self._result_body.setTextFormat(Qt.TextFormat.RichText)
        self._result_body.setWordWrap(True)
        self._result_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        lay.addWidget(self._result_title)
        lay.addWidget(self._result_body)
        self._result_card.setVisible(False)
        self._root.addWidget(self._result_card)

        self._official_card = QFrame()
        self._official_card.setObjectName("SafeCard")
        o_lay = QHBoxLayout(self._official_card)
        o_lay.setContentsMargins(18, 14, 18, 14)
        o_lay.setSpacing(12)

        self._official_lbl = QLabel("")
        self._official_lbl.setWordWrap(True)
        self._official_btn = QPushButton("Åpne offisiell side")
        self._official_btn.setObjectName("SafeButton")
        self._official_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._official_btn.clicked.connect(self._open_official)

        o_lay.addWidget(self._official_lbl, 1)
        o_lay.addWidget(self._official_btn)
        self._official_card.setVisible(False)
        self._root.addWidget(self._official_card)

    def _build_emergency_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        title = QLabel("Jeg tror jeg er svindlet – hva gjør jeg nå?")
        title.setObjectName("SectionTitle")
        title.setWordWrap(True)

        steps = QLabel(
            "1. Ring banken din med én gang på nummeret bak på bankkortet, og sperr kort og BankID.\n"
            "2. Bytt passord på e-posten din og andre viktige kontoer hvis du har oppgitt noe.\n"
            "3. Anmeld hendelsen til politiet og ta vare på skjermbilder av meldinger og kontonumre."
        )
        steps.setWordWrap(True)
        steps.setObjectName("SecondaryText")

        btns = QHBoxLayout()
        btns.setSpacing(10)
        for label, key in (
            ("Åpne banken min", "bank"),
            ("BankID.no", "bankid"),
            ("Politiet.no", "politiet"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("SecondaryButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self.official_site_requested.emit(k))
            btns.addWidget(btn)
        btns.addStretch(1)

        lay.addWidget(title)
        lay.addWidget(steps)
        lay.addLayout(btns)
        self._root.addWidget(card)

    def _submit_text(self) -> None:
        text = self._text_input.toPlainText().strip()
        if text:
            self.text_check_requested.emit(text)

    def set_pasted_text(self, text: str) -> None:
        self._text_input.setPlainText(text)

    def clear_result(self) -> None:
        self._text_input.clear()
        self._result_card.setVisible(False)
        self._official_card.setVisible(False)

    def show_screenshot_preview(self, pixmap: QPixmap, mode: str) -> None:
        self._pending_mode = mode
        scaled = pixmap.scaled(480, 260, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._preview_img.setPixmap(scaled)
        self._preview_title.setText(
            "Skal jeg sjekke dette skjermbildet for svindel?"
            if mode == "scam"
            else "Skal jeg forklare dette skjermbildet?"
        )
        self._preview_card.setVisible(True)

    def hide_screenshot_preview(self) -> None:
        self._pending_mode = ""
        self._preview_card.setVisible(False)

    def _approve_screenshot(self) -> None:
        mode = self._pending_mode
        self.hide_screenshot_preview()
        if mode:
            self.screenshot_approved.emit(mode)

    def _cancel_screenshot(self) -> None:
        self.hide_screenshot_preview()
        self.screenshot_cancelled.emit()

    def show_static_report(
        self,
        report: StaticScamReport,
        official_site: tuple[str, str] | None,
        extra_note: str = "",
    ) -> None:
        if report.risk_level == "high":
            self._result_card.setObjectName("DangerCard")
            self._result_title.setText("🚨  Høy risiko – dette ser ut som svindel")
        elif report.risk_level == "medium":
            self._result_card.setObjectName("WarnCard")
            self._result_title.setText("⚠️  Usikker melding – vær forsiktig")
        else:
            self._result_card.setObjectName("Card")
            self._result_title.setText("ℹ️  Ingen kjente tekniske faresignaler funnet")

        self._result_card.style().unpolish(self._result_card)
        self._result_card.style().polish(self._result_card)

        summary = extra_note or report.summary_no
        if not extra_note:
            for dup_prefix in (
                "Høy risiko – dette ser ut som svindel. ",
                "Usikker melding – ",
            ):
                if summary.startswith(dup_prefix):
                    summary = summary[len(dup_prefix):]
                    if summary:
                        summary = summary[0].upper() + summary[1:]
                    break
        body_parts = [summary]
        if report.findings:
            body_parts.append("Funn fra lokal sjekk:\n• " + "\n• ".join(report.findings))
        self._set_result_markdown("\n\n".join(body_parts))
        self._result_card.setVisible(True)

        if official_site:
            label, url = official_site
            self._official_url = url
            self._official_lbl.setText(
                f"Vil du sjekke meldingen på en trygg måte? Åpne den ekte siden til {label} ({url}) direkte."
            )
            self._official_btn.setText(f"Åpne offisiell side ({label})")
            self._official_card.setVisible(True)
        else:
            self._official_url = ""
            self._official_card.setVisible(False)

    def show_ai_text_result(self, title: str, text: str, official_site: tuple[str, str] | None = None) -> None:
        self._result_card.setObjectName("Card")
        self._result_card.style().unpolish(self._result_card)
        self._result_card.style().polish(self._result_card)
        self._result_title.setText(title)
        self._set_result_markdown(text)
        self._result_card.setVisible(True)

        if official_site:
            label, url = official_site
            self._official_url = url
            self._official_lbl.setText(f"Åpne den ekte, godkjente siden til {label} ({url}) i stedet for lenken i bildet.")
            self._official_btn.setText(f"Åpne offisiell side ({label})")
            self._official_card.setVisible(True)
        else:
            self._official_url = ""
            self._official_card.setVisible(False)

    def _open_official(self) -> None:
        if self._official_url:
            self.official_site_requested.emit(self._official_url)

    def set_appearance(self, theme: str, large_text: bool) -> None:
        self._theme = theme
        self._large_text = large_text
        if self._last_result_md:
            self._set_result_markdown(self._last_result_md)

    def _set_result_markdown(self, md_text: str) -> None:
        self._last_result_md = md_text
        palette = get_palette(self._theme)
        base_px = get_base_font_px(self._large_text)
        self._result_body.setText(markdown_to_html(md_text, palette, base_px))
