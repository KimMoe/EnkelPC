"""Home view: live status strip, scrollable chat thread, inline cards, and a bottom composer."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from platform_layer.base import SystemStatus, format_gb_no
from ui.markdown_utils import markdown_to_html
from ui.photo_gallery import PhotoGalleryWidget
from ui.theme import get_base_font_px, get_palette

_DOT_GREEN = "#10B981"
_DOT_AMBER = "#F59E0B"
_DOT_RED = "#EF4444"


class ChatComposerEdit(QPlainTextEdit):
    """Multi-line chat composer: Enter submits, Shift+Enter / Alt+Enter insert a newline."""

    submitted = Signal()

    NORMAL_HEIGHTS = (68, 160)
    LARGE_HEIGHTS = (88, 200)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._min_h, self._max_h = self.NORMAL_HEIGHTS
        self.document().contentsChanged.connect(self._adjust_height)
        self._adjust_height()

    def set_large_text(self, large: bool) -> None:
        self._min_h, self._max_h = self.LARGE_HEIGHTS if large else self.NORMAL_HEIGHTS
        self._adjust_height()

    def _adjust_height(self) -> None:
        doc_h = self.document().size().height() * self.fontMetrics().lineSpacing()
        margins = self.contentsMargins()
        wanted = int(doc_h + margins.top() + margins.bottom() + 2 * self.document().documentMargin() + 4)
        h = max(self._min_h, min(self._max_h, wanted))
        self.setFixedHeight(h)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if wanted > self._max_h else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._adjust_height()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            mods = event.modifiers()
            if mods & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier):
                self.insertPlainText("\n")
                event.accept()
                return
            event.accept()
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    # QLineEdit-compatible helpers
    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:  # noqa: N802
        self.setPlainText(text)


class _StatusItem(QFrame):
    """Quiet, clickable status item with a small colored dot."""

    clicked = Signal()

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusPillFrame")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setStyleSheet(f"color: {_DOT_GREEN}; font-size: 12px; background: transparent;")
        self._dot.setFixedWidth(13)

        self._label = QLabel(text)
        self._label.setStyleSheet("font-weight: 500; background: transparent;")

        lay.addWidget(self._dot)
        lay.addWidget(self._label, 1)

    def set_status(self, text: str, dot_color: str, tooltip: str = "") -> None:
        self._dot.setStyleSheet(f"color: {dot_color}; font-size: 12px; background: transparent;")
        self._label.setText(text)
        self.setToolTip(tooltip)

    def mousePressEvent(self, event: Any) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class _ChatCanvas(QWidget):
    """Scroll content whose minimum height equals its real content height (avoids a blank gap under the newest message)."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        lay = self.layout()
        if lay is None:
            return hint
        if lay.hasHeightForWidth() and self.width() > 0:
            return QSize(hint.width(), min(hint.height(), lay.heightForWidth(self.width())))
        return hint


class ChatMessage(QFrame):
    """One message in the Home chat thread (user bubble or EnkelPC reply card)."""

    RISK_DANGER_TEXT = "⚠️ ADVARSEL: Dette ser ut som svindel — ikke klikk, og ikke oppgi BankID, passord eller kortinfo."
    RISK_WARNING_TEXT = "⚠️ Vær forsiktig: Noe på skjermen ser mistenkelig ut — les advarselen under før du klikker."

    pin_clicked = Signal(str)
    speak_clicked = Signal(object)
    photo_open_requested = Signal(str)
    photo_folder_requested = Signal(str)
    photo_load_more_requested = Signal(dict)

    def __init__(
        self,
        role: str,
        text: str,
        stamp: str,
        is_warning: bool = False,
        risk: str = "normal",
        pin_query: str = "",
        thumbnail: QPixmap | None = None,
        photo_gallery_data: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.role = role  # "user" | "assistant"
        self.text = text
        self.stamp = stamp
        self.is_warning = is_warning
        self.risk = risk if risk in ("danger", "warning") else "normal"
        self.pin_query = pin_query
        self.is_latest = False

        if role == "user":
            self.base_name = "UserBubble"
        elif self.risk == "danger":
            self.base_name = "DangerReplyCard"
        elif self.risk == "warning":
            self.base_name = "WarnReplyCard"
        elif is_warning:
            self.base_name = "WarnCard"
        else:
            self.base_name = "BotCard"
        self.setObjectName(self.base_name)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        self.risk_banner = QLabel("")
        self.risk_banner.setWordWrap(True)
        self.risk_banner.setVisible(False)
        if role == "assistant" and self.risk == "danger":
            self.risk_banner.setObjectName("RiskBannerDanger")
            self.risk_banner.setText(self.RISK_DANGER_TEXT)
            self.risk_banner.setVisible(True)
        elif role == "assistant" and self.risk == "warning":
            self.risk_banner.setObjectName("RiskBannerWarning")
            self.risk_banner.setText(self.RISK_WARNING_TEXT)
            self.risk_banner.setVisible(True)
        lay.addWidget(self.risk_banner)

        head = QHBoxLayout()
        head.setSpacing(8)
        who = "Du" if role == "user" else "EnkelPC"
        self.meta = QLabel(f"{who} · {stamp}")
        self.meta.setObjectName("BubbleMeta")
        head.addWidget(self.meta)
        self.badge = QLabel("Siste svar")
        self.badge.setObjectName("LatestBadge")
        self.badge.setVisible(False)
        head.addWidget(self.badge)
        head.addStretch(1)
        lay.addLayout(head)

        self.body = QLabel("")
        self.body.setWordWrap(True)
        self.body.setObjectName("BubbleBody")
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if role == "user":
            self.body.setTextFormat(Qt.TextFormat.PlainText)
            self.body.setText(text)
        else:
            self.body.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.body)

        self.thumb_label = QLabel()
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        if thumbnail is not None and not thumbnail.isNull():
            scaled = thumbnail.scaled(
                320,
                180,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.thumb_label.setPixmap(scaled)
            self.thumb_label.setVisible(True)
        else:
            self.thumb_label.setVisible(False)
        lay.addWidget(self.thumb_label)

        self.photo_gallery: PhotoGalleryWidget | None = None
        if photo_gallery_data and photo_gallery_data.get("photos"):
            self.photo_gallery = PhotoGalleryWidget(photo_gallery_data, self)
            self.photo_gallery.photo_open_requested.connect(self.photo_open_requested.emit)
            self.photo_gallery.folder_open_requested.connect(self.photo_folder_requested.emit)
            self.photo_gallery.load_more_requested.connect(self.photo_load_more_requested.emit)
            lay.addWidget(self.photo_gallery)

        self.action_row = QWidget()
        act_lay = QHBoxLayout(self.action_row)
        act_lay.setContentsMargins(0, 2, 0, 0)
        act_lay.setSpacing(8)

        self.speak_btn = QPushButton("🔊  Les opp")
        self.speak_btn.setObjectName("ChipButton")
        self.speak_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speak_btn.setToolTip("Les svaret høyt med norsk stemme.")
        self.speak_btn.clicked.connect(lambda: self.speak_clicked.emit(self))
        act_lay.addWidget(self.speak_btn)

        self.pin_row = QWidget()
        pin_lay = QHBoxLayout(self.pin_row)
        pin_lay.setContentsMargins(0, 0, 0, 0)
        pin_lay.setSpacing(8)
        self.pin_btn = QPushButton("📌  Fest på Hjem")
        self.pin_btn.setObjectName("ChipButton")
        self.pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pin_btn.setToolTip("Legg dette spørsmålet som en knapp på Hjem, så kan du bruke det igjen med ett klikk.")
        self.pin_btn.clicked.connect(lambda: self.pin_clicked.emit(self.pin_query))
        self.pin_note = QLabel("")
        self.pin_note.setObjectName("MutedText")
        self.pin_note.setWordWrap(True)
        pin_lay.addWidget(self.pin_btn)
        pin_lay.addWidget(self.pin_note, 1)
        self.pin_row.setVisible(False)
        act_lay.addWidget(self.pin_row, 1)
        act_lay.addStretch(0)

        self.action_row.setVisible(role == "assistant")
        lay.addWidget(self.action_row)

    def render(self, theme: str, large_text: bool) -> None:
        if self.role == "assistant":
            self.body.setText(markdown_to_html(self.text, get_palette(theme), get_base_font_px(large_text)))

    def set_latest(self, latest: bool) -> None:
        """Latest reply: badge + accent border; older replies: calm history border (risk borders are kept)."""
        self.is_latest = latest
        self.badge.setVisible(latest)
        self.pin_row.setVisible(latest and bool(self.pin_query))
        if self.base_name == "BotCard":
            self.setObjectName("BotCardLatest" if latest else "BotCard")
            _repolish(self)

    def start_pulse(self) -> bool:
        if self.base_name != "BotCard":
            return False
        self.setObjectName("BotCardPulse")
        _repolish(self)
        return True

    def end_pulse(self) -> None:
        if self.objectName() == "BotCardPulse":
            self.setObjectName("BotCardLatest" if self.is_latest else "BotCard")
            _repolish(self)

    def update_pin_state(self, pinned: bool, note: str = "") -> None:
        self.pin_btn.setText("Festet på Hjem ✓" if pinned else "📌  Fest på Hjem")
        self.pin_btn.setEnabled(not pinned)
        self.pin_note.setText(note)

    def set_speak_state(self, state: str) -> None:
        """Update the Read Aloud button state: 'idle' | 'loading' | 'playing'."""
        if state == "loading":
            self.speak_btn.setText("⏳  Klargjør lyd…")
            self.speak_btn.setEnabled(False)
            self.speak_btn.setProperty("active", "false")
            self.speak_btn.setProperty("danger", "false")
        elif state == "playing":
            self.speak_btn.setText("⏹  Stopp opplesing")
            self.speak_btn.setEnabled(True)
            self.speak_btn.setProperty("active", "true")
            self.speak_btn.setProperty("danger", "true")
        else:
            self.speak_btn.setText("🔊  Les opp")
            self.speak_btn.setEnabled(True)
            self.speak_btn.setProperty("active", "false")
            self.speak_btn.setProperty("danger", "false")
        _repolish(self.speak_btn)

    def plain_text(self) -> str:
        who = "Du" if self.role == "user" else "EnkelPC"
        return f"{who} ({self.stamp}):\n{self.text}"


class HomeView(QWidget):
    """Main Hjem view: a calm chat thread where the latest reply always stands out."""

    command_submitted = Signal(str)
    screen_explain_requested = Signal()
    screen_send_approved = Signal()
    screen_cancelled = Signal()
    pin_requested = Signal(str)
    unpin_requested = Signal(str)
    status_refresh_requested = Signal()
    open_files_requested = Signal()
    confirmation_accepted = Signal()
    confirmation_cancelled = Signal()
    official_site_requested = Signal(str)
    conversation_cleared = Signal()
    photo_open_requested = Signal(str)
    photo_folder_requested = Signal(str)
    photo_load_more_requested = Signal(dict)
    voice_toggle_requested = Signal()
    speak_message_requested = Signal(object)

    RISK_DANGER_TEXT = ChatMessage.RISK_DANGER_TEXT
    RISK_WARNING_TEXT = ChatMessage.RISK_WARNING_TEXT
    PULSE_MS = 1200
    THINKING_TEXT = "EnkelPC tenker…"
    WELCOME_TEXT = "Hei! Skriv hva du vil ha hjelp med under, så tar vi det steg for steg."
    USER_MAX_RATIO = 0.78
    BOT_MAX_RATIO = 0.88

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = "light"
        self._large_text = False
        self._official_url = ""
        self._pinned: list[dict[str, str]] = []
        self._last_query = ""
        self._pin_note = ""
        self._messages: list[ChatMessage] = []
        self._rows: list[QWidget] = []
        self._thinking_row: QWidget | None = None
        self._thinking_label: QLabel | None = None
        self._thinking_step = 0
        self._latest_reply: ChatMessage | None = None

        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(28, 20, 28, 18)
        self._root_layout.setSpacing(12)

        self._build_status_strip()
        self._build_chat_toolbar()
        self._build_chat_area()
        self._build_composer()

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setSingleShot(True)
        self._pulse_timer.setInterval(self.PULSE_MS)
        self._pulse_timer.timeout.connect(self._end_pulse)

        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(450)
        self._thinking_timer.timeout.connect(self._tick_thinking)

        self._scroll_anim = QPropertyAnimation(self._chat_scroll.verticalScrollBar(), b"value", self)
        self._scroll_anim.setDuration(220)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._update_chat_chrome()

    # --- Layout ---
    def _build_status_strip(self) -> None:
        self._status_grid = QGridLayout()
        self._status_grid.setContentsMargins(0, 0, 0, 0)
        self._status_grid.setSpacing(10)

        self._wifi_pill = _StatusItem("Wi-Fi: Laster…")
        self._disk_pill = _StatusItem("Lagring: Laster…")
        self._printer_pill = _StatusItem("Skriver: Laster…")

        self._wifi_pill.clicked.connect(lambda: self.command_submitted.emit("Sjekk Wi-Fi"))
        self._disk_pill.clicked.connect(self.open_files_requested.emit)
        self._printer_pill.clicked.connect(lambda: self.command_submitted.emit("Sjekk skriveren"))

        self._refresh_btn = QPushButton("↻")
        self._refresh_btn.setObjectName("IconButton")
        self._refresh_btn.setToolTip("Oppdater PC-status")
        self._refresh_btn.setFixedWidth(40)
        self._refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(self.status_refresh_requested.emit)

        self._layout_status_pills()
        self._root_layout.addLayout(self._status_grid)

    def _layout_status_pills(self) -> None:
        while self._status_grid.count():
            self._status_grid.takeAt(0)
        if self._large_text:
            self._status_grid.addWidget(self._wifi_pill, 0, 0)
            self._status_grid.addWidget(self._disk_pill, 0, 1)
            self._status_grid.addWidget(self._printer_pill, 1, 0)
            self._status_grid.addWidget(self._refresh_btn, 1, 1, alignment=Qt.AlignmentFlag.AlignRight)
            stretches = (1, 1, 0, 0)
        else:
            self._status_grid.addWidget(self._wifi_pill, 0, 0)
            self._status_grid.addWidget(self._disk_pill, 0, 1)
            self._status_grid.addWidget(self._printer_pill, 0, 2)
            self._status_grid.addWidget(self._refresh_btn, 0, 3)
            stretches = (1, 1, 1, 0)
        for col, stretch in enumerate(stretches):
            self._status_grid.setColumnStretch(col, stretch)

    def _build_chat_toolbar(self) -> None:
        self._chat_toolbar = QWidget()
        bar = QHBoxLayout(self._chat_toolbar)
        bar.setContentsMargins(2, 0, 0, 0)
        bar.setSpacing(8)
        title = QLabel("Samtale")
        title.setObjectName("MutedText")
        bar.addWidget(title)
        bar.addStretch(1)
        self._copy_btn = QPushButton("Kopier samtale")
        self._copy_btn.setObjectName("QuietButton")
        self._copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_btn.clicked.connect(self._copy_conversation)
        self._clear_btn = QPushButton("Tøm samtale")
        self._clear_btn.setObjectName("QuietButton")
        self._clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_btn.clicked.connect(self._on_clear_clicked)
        bar.addWidget(self._copy_btn)
        bar.addWidget(self._clear_btn)
        self._root_layout.addWidget(self._chat_toolbar)

    def _build_chat_area(self) -> None:
        self._chat_scroll = QScrollArea()
        self._chat_scroll.setObjectName("ChatScroll")
        self._chat_scroll.setWidgetResizable(True)
        self._chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._chat_container = _ChatCanvas()
        self._chat_container.setObjectName("ChatCanvas")
        self._chat_layout = QVBoxLayout(self._chat_container)
        self._chat_layout.setContentsMargins(4, 6, 10, 10)
        self._chat_layout.setSpacing(14)
        # Let _ChatCanvas decide its minimum height (the default constraint over-estimates wrapped text).
        self._chat_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        self._welcome = QLabel(self.WELCOME_TEXT)
        self._welcome.setObjectName("ChatWelcome")
        self._welcome.setWordWrap(True)
        self._welcome.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._chat_layout.addWidget(self._welcome)

        self._build_inline_cards()
        self._build_screen_card()
        self._chat_layout.addStretch(1)

        self._chat_scroll.setWidget(self._chat_container)
        self._stick_to_bottom = False
        _bar = self._chat_scroll.verticalScrollBar()
        _bar.rangeChanged.connect(self._on_scroll_range_changed)
        _bar.sliderMoved.connect(self._on_user_scrolled)
        _bar.actionTriggered.connect(lambda _a: QTimer.singleShot(0, self._on_user_scrolled))
        self._root_layout.addWidget(self._chat_scroll, 1)

    def _build_inline_cards(self) -> None:
        # Level-2 confirmation card (always placed after the newest message)
        self._confirm_card = QFrame()
        self._confirm_card.setObjectName("WarnCard")
        c_layout = QVBoxLayout(self._confirm_card)
        c_layout.setContentsMargins(20, 16, 20, 16)
        c_layout.setSpacing(10)
        self._confirm_title = QLabel("Bekreft handling")
        self._confirm_title.setObjectName("SectionTitle")
        self._confirm_body = QLabel("")
        self._confirm_body.setWordWrap(True)
        c_layout.addWidget(self._confirm_title)
        c_layout.addWidget(self._confirm_body)
        c_btns = QHBoxLayout()
        yes_btn = QPushButton("Ja, gjør det")
        yes_btn.setObjectName("PrimaryButton")
        yes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        yes_btn.clicked.connect(self.confirmation_accepted.emit)
        no_btn = QPushButton("Avbryt")
        no_btn.setObjectName("SecondaryButton")
        no_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        no_btn.clicked.connect(self.confirmation_cancelled.emit)
        c_btns.addWidget(yes_btn)
        c_btns.addWidget(no_btn)
        c_btns.addStretch(1)
        c_layout.addLayout(c_btns)
        self._confirm_card.setVisible(False)
        self._chat_layout.addWidget(self._confirm_card)

        # Safe official-site card
        self._official_card = QFrame()
        self._official_card.setObjectName("SafeCard")
        o_layout = QHBoxLayout(self._official_card)
        o_layout.setContentsMargins(20, 14, 20, 14)
        o_layout.setSpacing(12)
        self._official_label = QLabel("")
        self._official_label.setWordWrap(True)
        self._official_btn = QPushButton("Åpne offisiell side")
        self._official_btn.setObjectName("SafeButton")
        self._official_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._official_btn.clicked.connect(self._on_open_official)
        o_layout.addWidget(self._official_label, 1)
        o_layout.addWidget(self._official_btn)
        self._official_card.setVisible(False)
        self._chat_layout.addWidget(self._official_card)

    def _build_screen_card(self) -> None:
        """Inline privacy-first preview: nothing is sent until the user clicks «Send og forklar»."""
        self._screen_card = QFrame()
        self._screen_card.setObjectName("WarnCard")
        lay = QHBoxLayout(self._screen_card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(18)
        self._screen_thumb = QLabel()
        self._screen_thumb.setFixedSize(300, 170)
        self._screen_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._screen_thumb)
        col = QVBoxLayout()
        col.setSpacing(10)
        title = QLabel("Skal jeg forklare skjermen din?")
        title.setObjectName("SectionTitle")
        body = QLabel(
            "Vil du sende dette skjermbildet til AI for å få forklart hva som står på skjermen? "
            "Pass på at det ikke viser passord eller BankID-koder."
        )
        body.setWordWrap(True)
        btns = QHBoxLayout()
        send_btn = QPushButton("Send og forklar")
        send_btn.setObjectName("PrimaryButton")
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.clicked.connect(self._on_screen_send)
        cancel_btn = QPushButton("Avbryt")
        cancel_btn.setObjectName("SecondaryButton")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(self._on_screen_cancel)
        btns.addWidget(send_btn)
        btns.addWidget(cancel_btn)
        btns.addStretch(1)
        col.addWidget(title)
        col.addWidget(body)
        col.addStretch(1)
        col.addLayout(btns)
        lay.addLayout(col, 1)
        self._screen_card.setVisible(False)
        self._chat_layout.addWidget(self._screen_card)

    def _build_composer(self) -> None:
        card = QFrame()
        card.setObjectName("ComposerCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        self._voice_status = QLabel("")
        self._voice_status.setObjectName("VoiceStatusHint")
        self._voice_status.setWordWrap(True)
        self._voice_status.setVisible(False)
        layout.addWidget(self._voice_status)

        input_row = QHBoxLayout()
        input_row.setSpacing(10)
        self._cmd_input = ChatComposerEdit()
        self._cmd_input.setObjectName("ChatComposer")
        self._cmd_input.setPlaceholderText("Skriv hva du vil ha hjelp med… (Shift+Enter for ny linje)")
        self._cmd_input.submitted.connect(self._submit_input)

        self._voice_btn = QPushButton("🎤  Snakk")
        self._voice_btn.setObjectName("SecondaryButton")
        self._voice_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._voice_btn.setToolTip("Snakk på norsk i stedet for å skrive")
        self._voice_btn.setMinimumHeight(44)
        self._voice_btn.clicked.connect(self.voice_toggle_requested.emit)

        self._run_btn = QPushButton("Send")
        self._run_btn.setObjectName("PrimaryButton")
        self._run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._run_btn.clicked.connect(self._submit_input)
        self._run_btn.setMinimumHeight(44)

        input_row.addWidget(self._cmd_input, 1)
        input_row.addWidget(self._voice_btn, 0, Qt.AlignmentFlag.AlignBottom)
        input_row.addWidget(self._run_btn, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(input_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self._screen_btn = QPushButton("🖥️  Forklar hva som er på skjermen min")
        self._screen_btn.setObjectName("SecondaryButton")
        self._screen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._screen_btn.setToolTip("EnkelPC gjemmer seg et øyeblikk og tar et bilde av skjermen. Ingenting sendes før du sier ja.")
        self._screen_btn.clicked.connect(self.screen_explain_requested.emit)
        action_row.addWidget(self._screen_btn)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self._pinned_box = QWidget()
        p_lay = QVBoxLayout(self._pinned_box)
        p_lay.setContentsMargins(0, 0, 0, 0)
        p_lay.setSpacing(6)
        self._pinned_title = QLabel("Mine festede")
        self._pinned_title.setObjectName("MutedText")
        p_lay.addWidget(self._pinned_title)
        self._pinned_grid_widget = QWidget()
        self._pinned_grid = QGridLayout(self._pinned_grid_widget)
        self._pinned_grid.setContentsMargins(0, 0, 0, 0)
        self._pinned_grid.setSpacing(8)
        p_lay.addWidget(self._pinned_grid_widget)
        layout.addWidget(self._pinned_box)

        self._root_layout.addWidget(card)
        self._rebuild_pinned()

    # --- Chat thread ---
    @staticmethod
    def _stamp() -> str:
        return datetime.now().strftime("kl. %H:%M")

    def _insert_row(self, widget: QWidget) -> None:
        """Insert a chat row right above the inline cards so cards always stay at the bottom."""
        index = self._chat_layout.indexOf(self._confirm_card)
        self._chat_layout.insertWidget(index, widget)
        self._rows.append(widget)

    def _make_row(self, bubble: QWidget, align_right: bool) -> QWidget:
        row = QWidget()
        row.setObjectName("ChatRow")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        if align_right:
            lay.addStretch(1)
            lay.addWidget(bubble)
        else:
            bubble.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            lay.addWidget(bubble, 1)
            lay.addStretch(0)
        return row

    def _bubble_widths(self) -> tuple[int, int]:
        avail = max(320, self._chat_scroll.viewport().width() - 20)
        return int(avail * self.USER_MAX_RATIO), int(avail * self.BOT_MAX_RATIO)

    def _apply_bubble_widths(self) -> None:
        user_w, bot_w = self._bubble_widths()
        for msg in self._messages:
            if msg.role == "user":
                # Size the bubble to its text (no premature wrapping), capped at ~78% of the thread.
                fm = msg.body.fontMetrics()
                longest = max((fm.horizontalAdvance(line) for line in msg.text.splitlines() or [""]), default=0)
                meta_w = msg.meta.fontMetrics().horizontalAdvance(msg.meta.text())
                want = max(longest, meta_w) + 44
                msg.setFixedWidth(max(120, min(user_w, want)))
            else:
                # A fixed width keeps word-wrapped heights exact inside the scroll area (no phantom gaps).
                msg.setFixedWidth(bot_w)
        if self._thinking_row is not None:
            bubble = self._thinking_row.findChild(QFrame, "ThinkingBubble")
            if bubble is not None:
                bubble.setMaximumWidth(bot_w)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_bubble_widths()

    def _update_chat_chrome(self) -> None:
        has_messages = bool(self._messages)
        self._welcome.setVisible(not has_messages and self._thinking_row is None)
        self._copy_btn.setVisible(has_messages)
        self._clear_btn.setVisible(has_messages)
        self._copy_btn.setEnabled(has_messages)
        self._clear_btn.setEnabled(has_messages)

    def _on_scroll_range_changed(self, _min: int, max_val: int) -> None:
        if getattr(self, "_stick_to_bottom", False):
            self._chat_scroll.verticalScrollBar().setValue(max_val)

    def _on_user_scrolled(self, *_args: Any) -> None:
        """Stop auto-sticking as soon as the user scrolls up to read earlier messages."""
        bar = self._chat_scroll.verticalScrollBar()
        if bar.value() < bar.maximum() - 10:
            self._stick_to_bottom = False

    def _scroll_to_bottom(self) -> None:
        if not getattr(self, "_stick_to_bottom", False):
            return
        bar = self._chat_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def scroll_to_bottom(self) -> None:
        """Stick the thread to the newest message, also after rich-text layout settles."""
        self._stick_to_bottom = True
        self._scroll_to_bottom()
        QTimer.singleShot(0, self._scroll_to_bottom)
        QTimer.singleShot(50, self._scroll_to_bottom)
        QTimer.singleShot(150, self._scroll_to_bottom)
        QTimer.singleShot(400, self._scroll_to_bottom)

    def show_pending(self, query: str = "") -> None:
        """Show a live «EnkelPC tenker…» bubble right below the user's message."""
        self._remove_thinking()
        bubble = QFrame()
        bubble.setObjectName("ThinkingBubble")
        lay = QHBoxLayout(bubble)
        lay.setContentsMargins(16, 10, 16, 10)
        self._thinking_label = QLabel(self.THINKING_TEXT)
        self._thinking_label.setObjectName("ThinkingText")
        lay.addWidget(self._thinking_label)
        self._thinking_row = self._make_row(bubble, align_right=False)
        self._insert_row(self._thinking_row)
        self._thinking_step = 0
        self._thinking_timer.start()
        self._apply_bubble_widths()
        self._update_chat_chrome()
        self.scroll_to_bottom()

    @property
    def is_thinking(self) -> bool:
        return self._thinking_row is not None

    def _tick_thinking(self) -> None:
        if self._thinking_label is None:
            self._thinking_timer.stop()
            return
        self._thinking_step = (self._thinking_step + 1) % 3
        dots = "." * (self._thinking_step + 1)
        self._thinking_label.setText(f"EnkelPC tenker{dots}")

    def _remove_thinking(self) -> None:
        self._thinking_timer.stop()
        if self._thinking_row is not None:
            if self._thinking_row in self._rows:
                self._rows.remove(self._thinking_row)
            self._chat_layout.removeWidget(self._thinking_row)
            self._thinking_row.setParent(None)
            self._thinking_row.deleteLater()
        self._thinking_row = None
        self._thinking_label = None

    def append_message(
        self,
        speaker: str,
        text: str,
        is_warning: bool = False,
        pinnable: bool = True,
        risk: str = "normal",
        thumbnail: QPixmap | None = None,
        photo_gallery_data: dict[str, Any] | None = None,
    ) -> ChatMessage:
        """Append a message. A new EnkelPC reply becomes «Siste svar»; older replies calm down."""
        if speaker == "Du":
            msg = ChatMessage("user", text, self._stamp())
            self._last_query = text
            self._messages.append(msg)
            self._insert_row(self._make_row(msg, align_right=True))
        else:
            self._remove_thinking()
            pin_query = self._last_query if (pinnable and self._last_query) else ""
            msg = ChatMessage("assistant", text, self._stamp(), is_warning=is_warning, risk=risk, pin_query=pin_query, thumbnail=thumbnail, photo_gallery_data=photo_gallery_data)
            msg.photo_open_requested.connect(self.photo_open_requested.emit)
            msg.photo_folder_requested.connect(self.photo_folder_requested.emit)
            msg.photo_load_more_requested.connect(self.photo_load_more_requested.emit)
            msg.pin_clicked.connect(self._on_pin_clicked)
            msg.speak_clicked.connect(self.speak_message_requested.emit)
            msg.render(self._theme, self._large_text)
            self._pulse_timer.stop()
            if self._latest_reply is not None:
                self._latest_reply.end_pulse()
                self._latest_reply.set_latest(False)
            self._messages.append(msg)
            self._insert_row(self._make_row(msg, align_right=False))
            self._latest_reply = msg
            msg.set_latest(True)
            if pin_query:
                msg.update_pin_state(self.is_pinned(pin_query))
            if msg.start_pulse():
                self._pulse_timer.start()
        self._apply_bubble_widths()
        QTimer.singleShot(0, self._apply_bubble_widths)  # again once the stylesheet font is applied
        self._update_chat_chrome()
        self.scroll_to_bottom()
        return msg

    def _end_pulse(self) -> None:
        if self._latest_reply is not None:
            self._latest_reply.end_pulse()

    @property
    def messages(self) -> list[ChatMessage]:
        return list(self._messages)

    @property
    def latest_reply(self) -> ChatMessage | None:
        return self._latest_reply

    def conversation_text(self) -> str:
        return "\n\n".join(m.plain_text() for m in self._messages)

    def _copy_conversation(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.conversation_text())

    def _on_clear_clicked(self) -> None:
        self.clear_conversation()
        self.conversation_cleared.emit()

    def clear_conversation(self) -> None:
        self._remove_thinking()
        self._pulse_timer.stop()
        for row in list(self._rows):
            self._chat_layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows.clear()
        self._messages.clear()
        self._latest_reply = None
        self._last_query = ""
        self.hide_confirmation()
        self.hide_official_site()
        self._voice_status.setVisible(False)
        self._update_chat_chrome()

    # --- Status ---
    def update_status(self, status: SystemStatus) -> None:
        wifi_color = _DOT_GREEN if status.wifi_ok else _DOT_RED
        printer_color = _DOT_GREEN if status.printer_ok else _DOT_AMBER

        disks = status.disks
        if disks:
            min_free = min(d.free_gb for d in disks)
            if min_free > 20.0:
                disk_color = _DOT_GREEN
            elif min_free >= 10.0:
                disk_color = _DOT_AMBER
            else:
                disk_color = _DOT_RED
            if len(disks) == 1:
                d = disks[0]
                disk_text = f"Lagring ({d.drive}): {format_gb_no(d.free_gb, 0)} GB ledig"
            else:
                total_free = sum(d.free_gb for d in disks)
                disk_text = f"Lagring: {len(disks)} disker ({format_gb_no(total_free, 0)} GB ledig)"
            tooltip_lines = [
                f"{d.display_name}: {format_gb_no(d.free_gb)} GB ledig av {format_gb_no(d.total_gb)} GB"
                for d in disks
            ]
            disk_tooltip = "\n".join(tooltip_lines) + "\n\nKlikk for å åpne Filer og lagringsplass."
        else:
            disk_color = _DOT_GREEN if status.disk_free_gb > 20.0 else (_DOT_AMBER if status.disk_free_gb >= 10.0 else _DOT_RED)
            disk_text = f"Lagring: {format_gb_no(status.disk_free_gb, 0)} GB ledig"
            disk_tooltip = "Klikk for å åpne Filer og lagringsplass."

        self._wifi_pill.set_status(f"Wi-Fi: {status.wifi_label}", wifi_color, "Klikk for Wi-Fi-detaljer")
        self._disk_pill.set_status(disk_text, disk_color, disk_tooltip)
        self._printer_pill.set_status(f"Skriver: {status.printer_label}", printer_color, "Klikk for å sjekke skriveren")

    # --- Pinned shortcuts ---
    def set_pinned(self, items: list[dict[str, str]], note: str = "") -> None:
        self._pinned = [dict(i) for i in items]
        self._rebuild_pinned()
        latest = self._latest_reply
        if latest is not None and latest.pin_query:
            latest.update_pin_state(self.is_pinned(latest.pin_query), note)

    def is_pinned(self, query: str) -> bool:
        key = " ".join(query.split()).casefold()
        return any(" ".join(i.get("query", "").split()).casefold() == key for i in self._pinned)

    def _on_pin_clicked(self, query: str) -> None:
        if query:
            self.pin_requested.emit(query)

    def _rebuild_pinned(self) -> None:
        while self._pinned_grid.count():
            item = self._pinned_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._pinned_box.setVisible(bool(self._pinned))
        cols = 2 if self._large_text else 3
        for idx, pin in enumerate(self._pinned):
            query = pin.get("query", "")
            pill = QFrame()
            pill.setObjectName("PinPill")
            p_lay = QHBoxLayout(pill)
            p_lay.setContentsMargins(4, 2, 2, 2)
            p_lay.setSpacing(2)
            run_btn = QPushButton(pin.get("label", query).replace("&", "&&"))
            run_btn.setObjectName("ChipButton")
            run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            run_btn.setToolTip(f"Spør: «{query}»")
            run_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            run_btn.clicked.connect(lambda _c=False, q=query: self.command_submitted.emit(q))
            del_btn = QPushButton("×")
            del_btn.setObjectName("IconButton")
            del_btn.setFixedWidth(34)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip("Fjern fra Hjem")
            del_btn.clicked.connect(lambda _c=False, q=query: self.unpin_requested.emit(q))
            p_lay.addWidget(run_btn, 1)
            p_lay.addWidget(del_btn)
            self._pinned_grid.addWidget(pill, idx // cols, idx % cols)
        for c in range(3):
            self._pinned_grid.setColumnStretch(c, 1 if c < cols else 0)

    # --- Input ---
    def _submit_input(self) -> None:
        text = self._cmd_input.text().strip()
        if not text:
            return
        self._cmd_input.clear()
        self._voice_status.setVisible(False)
        self.command_submitted.emit(text)

    def set_voice_state(self, state: str, status_text: str = "") -> None:
        """Update the Snakk button and status hint: 'idle' | 'recording' | 'transcribing' | 'error'."""
        if state == "recording":
            self._voice_btn.setText("⏹  Stopp")
            self._voice_btn.setObjectName("VoiceRecordButton")
            self._voice_btn.setEnabled(True)
            self._voice_status.setText(status_text or "Lytter… snakk rolig, og trykk Stopp når du er ferdig.")
            self._voice_status.setProperty("state", "recording")
            self._voice_status.setVisible(True)
        elif state == "transcribing":
            self._voice_btn.setText("⏳  Tolker tale…")
            self._voice_btn.setObjectName("SecondaryButton")
            self._voice_btn.setEnabled(False)
            self._voice_status.setText(status_text or "Tolker det du sa…")
            self._voice_status.setProperty("state", "info")
            self._voice_status.setVisible(True)
        elif state == "error":
            self._voice_btn.setText("🎤  Snakk")
            self._voice_btn.setObjectName("SecondaryButton")
            self._voice_btn.setEnabled(True)
            self._voice_status.setText(status_text)
            self._voice_status.setProperty("state", "error")
            self._voice_status.setVisible(bool(status_text))
        else:
            self._voice_btn.setText("🎤  Snakk")
            self._voice_btn.setObjectName("SecondaryButton")
            self._voice_btn.setEnabled(True)
            self._voice_status.setText(status_text)
            self._voice_status.setProperty("state", "info")
            self._voice_status.setVisible(bool(status_text))
        _repolish(self._voice_btn)
        _repolish(self._voice_status)

    def insert_transcribed_text(self, text: str) -> None:
        """Insert recognized Norwegian speech into the composer without auto-sending."""
        clean = str(text or "").strip()
        if not clean:
            self.set_voice_state("idle")
            return
        existing = self._cmd_input.text().strip()
        combined = f"{existing} {clean}" if existing else clean
        self._cmd_input.setText(combined)
        cursor = self._cmd_input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self._cmd_input.setTextCursor(cursor)
        self._cmd_input.setFocus()
        self.set_voice_state("idle", "Sjekk teksten og trykk Send (eller Enter).")

    def set_speaking_message(self, target: ChatMessage | None, state: str = "idle") -> None:
        """Ensure at most one assistant bubble displays loading/playing state."""
        for msg in self._messages:
            if msg.role != "assistant":
                continue
            if target is not None and msg is target and state in ("loading", "playing"):
                msg.set_speak_state(state)
            else:
                msg.set_speak_state("idle")

    def focus_command_input(self) -> None:
        self._cmd_input.setFocus()

    def _on_open_official(self) -> None:
        if self._official_url:
            self.official_site_requested.emit(self._official_url)

    # --- Screen explanation ---
    def set_screen_busy(self, busy: bool) -> None:
        self._screen_btn.setEnabled(not busy)
        self._screen_btn.setText("Tar bilde av skjermen…" if busy else "🖥️  Forklar hva som er på skjermen min")

    def show_screen_preview(self, pixmap: QPixmap) -> None:
        scaled = pixmap.scaled(300, 170, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self._screen_thumb.setPixmap(scaled)
        self._screen_card.setVisible(True)
        self.scroll_to_bottom()

    def hide_screen_preview(self) -> None:
        self._screen_card.setVisible(False)
        self._screen_thumb.clear()

    def _on_screen_send(self) -> None:
        self.hide_screen_preview()
        self.screen_send_approved.emit()

    def _on_screen_cancel(self) -> None:
        self.hide_screen_preview()
        self.screen_cancelled.emit()

    # --- Appearance ---
    def set_appearance(self, theme: str, large_text: bool) -> None:
        self._theme = theme
        self._large_text = large_text
        self._cmd_input.set_large_text(large_text)
        self._layout_status_pills()
        self._rebuild_pinned()
        for msg in self._messages:
            msg.render(theme, large_text)
            for w in (msg, msg.risk_banner, msg.badge, msg.meta, msg.body):
                _repolish(w)
        self._apply_bubble_widths()
        if self._messages:
            self.scroll_to_bottom()

    # --- Inline cards ---
    def show_confirmation(self, title: str, prompt: str) -> None:
        self._confirm_title.setText(title)
        self._confirm_body.setText(prompt)
        self._confirm_card.setVisible(True)
        self.scroll_to_bottom()

    def hide_confirmation(self) -> None:
        self._confirm_card.setVisible(False)

    def show_official_site(self, label: str, url: str) -> None:
        self._official_url = url
        self._official_label.setText(
            f"Vil du sjekke meldingen trygt? Åpne den ekte siden til {label} direkte (aldri lenken fra meldingen)."
        )
        self._official_btn.setText(f"Åpne offisiell side ({label})".replace("&", "&&"))
        self._official_card.setVisible(True)
        self.scroll_to_bottom()

    def hide_official_site(self) -> None:
        self._official_url = ""
        self._official_card.setVisible(False)
