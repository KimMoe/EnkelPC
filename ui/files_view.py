"""Files view: multi-disk storage overview, scoped read-only search, and Markdown-formatted file explainer."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from actions.file_explainer import FileInspection, format_size_no
from platform_layer.base import DiskInfo, FileEntry, SystemStatus, format_gb_no
from ui.markdown_utils import markdown_to_html
from ui.theme import get_base_font_px, get_palette


class FilesView(QWidget):
    """Filer view for multi-disk storage overview, safe read-only search, and file explanation."""

    search_changed = Signal(str, str, str, str)  # query, category, sort_by, scope
    reveal_file_requested = Signal(str)
    explain_file_requested = Signal(str)
    ai_explain_approved = Signal(str)
    cleanup_requested = Signal()
    installed_apps_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = "light"
        self._large_text = False
        self._category = "all"
        self._sort_by = "recent"
        self._scope = "known"
        self._pending_ai_file = ""
        self._last_preview_md = ""
        self._known_disk_keys: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        container = QWidget()
        self._root = QVBoxLayout(container)
        self._root.setContentsMargins(32, 26, 32, 28)
        self._root.setSpacing(16)
        scroll.setWidget(container)

        title = QLabel("Filer og lagringsplass")
        title.setObjectName("PageTitle")
        self._root.addWidget(title)

        sub = QLabel(
            "Søk raskt i dine egne mapper eller på alle disker på PC-en. "
            "EnkelPC flytter eller sletter aldri filer automatisk."
        )
        sub.setObjectName("MutedText")
        sub.setWordWrap(True)
        self._root.addWidget(sub)

        self._build_disk_card()
        self._build_search_card()
        self._build_explain_cards()
        self._build_file_list_card()
        self._root.addStretch(1)

    def _build_disk_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        lbl = QLabel("Lagringsplass på PC-en")
        lbl.setObjectName("SectionTitle")
        lay.addWidget(lbl)

        self._disks_container = QWidget()
        self._disks_layout = QVBoxLayout(self._disks_container)
        self._disks_layout.setContentsMargins(0, 0, 0, 0)
        self._disks_layout.setSpacing(10)
        loading = QLabel("Laster disker…")
        loading.setObjectName("MutedText")
        self._disks_layout.addWidget(loading)
        lay.addWidget(self._disks_container)

        cleanup_hint = QLabel(
            "Rydd bort søppelfiler trygt. Du får alltid se hva som ryddes før noe slettes."
        )
        cleanup_hint.setObjectName("MutedText")
        cleanup_hint.setWordWrap(True)
        lay.addWidget(cleanup_hint)
        self.cleanup_button = QPushButton("Rydd plass på PC-en")
        self.cleanup_button.setObjectName("PrimaryButton")
        self.cleanup_button.clicked.connect(self.cleanup_requested.emit)
        self.installed_apps_button = QPushButton("Se installerte programmer")
        self.installed_apps_button.setObjectName("SecondaryButton")
        self.installed_apps_button.clicked.connect(self.installed_apps_requested.emit)
        cleanup_row = QHBoxLayout()
        cleanup_row.setSpacing(10)
        cleanup_row.addWidget(self.cleanup_button)
        cleanup_row.addWidget(self.installed_apps_button)
        cleanup_row.addStretch(1)
        lay.addLayout(cleanup_row)

        self._root.addWidget(card)

    def _build_search_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText("Søk etter filnavn (f.eks. strømregning, legetime, skatt)…")
        self._search_input.textChanged.connect(self._emit_search)
        search_row.addWidget(self._search_input, 1)

        scope_lbl = QLabel("Søk i:")
        scope_lbl.setObjectName("MutedText")
        self._scope_combo = QComboBox()
        self._scope_combo.addItem("Mine mapper (rask)", "known")
        self._scope_combo.addItem("Alle disker", "all_disks")
        self._scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        search_row.addWidget(scope_lbl)
        search_row.addWidget(self._scope_combo)
        lay.addLayout(search_row)

        pills_row = QHBoxLayout()
        pills_row.setSpacing(8)
        self._cat_buttons: dict[str, QPushButton] = {}
        for key, label in (
            ("all", "Alle"),
            ("pdf", "PDF"),
            ("images", "Bilder"),
            ("docs", "Dokumenter"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("ChipButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("active", "true" if key == "all" else "false")
            btn.clicked.connect(lambda _c=False, k=key: self._set_category(k))
            self._cat_buttons[key] = btn
            pills_row.addWidget(btn)

        pills_row.addStretch(1)

        self._sort_recent_btn = QPushButton("Nyeste")
        self._sort_recent_btn.setObjectName("ChipButton")
        self._sort_recent_btn.setProperty("active", "true")
        self._sort_recent_btn.clicked.connect(lambda: self._set_sort("recent"))

        self._sort_large_btn = QPushButton("Største filer")
        self._sort_large_btn.setObjectName("ChipButton")
        self._sort_large_btn.setProperty("active", "false")
        self._sort_large_btn.clicked.connect(lambda: self._set_sort("largest"))

        pills_row.addWidget(self._sort_recent_btn)
        pills_row.addWidget(self._sort_large_btn)
        lay.addLayout(pills_row)
        self._root.addWidget(card)

    def _build_explain_cards(self) -> None:
        # Privacy confirmation card before sending file text to Gemini
        self._privacy_card = QFrame()
        self._privacy_card.setObjectName("WarnCard")
        p_lay = QVBoxLayout(self._privacy_card)
        p_lay.setContentsMargins(20, 14, 20, 14)
        p_lay.setSpacing(8)

        self._privacy_title = QLabel("Sende tekstutdrag til AI?")
        self._privacy_title.setObjectName("SectionTitle")
        self._privacy_body = QLabel("")
        self._privacy_body.setWordWrap(True)

        p_btns = QHBoxLayout()
        yes_btn = QPushButton("Ja, forklar med AI")
        yes_btn.setObjectName("PrimaryButton")
        yes_btn.clicked.connect(self._approve_ai_explain)
        no_btn = QPushButton("Nei, behold lokal visning")
        no_btn.setObjectName("SecondaryButton")
        no_btn.clicked.connect(lambda: self._privacy_card.setVisible(False))
        p_btns.addWidget(yes_btn)
        p_btns.addWidget(no_btn)
        p_btns.addStretch(1)

        p_lay.addWidget(self._privacy_title)
        p_lay.addWidget(self._privacy_body)
        p_lay.addLayout(p_btns)
        self._privacy_card.setVisible(False)
        self._root.addWidget(self._privacy_card)

        # File preview / AI explanation card (Markdown-formatted!)
        self._preview_card = QFrame()
        self._preview_card.setObjectName("Card")
        pr_lay = QVBoxLayout(self._preview_card)
        pr_lay.setContentsMargins(22, 16, 22, 16)
        pr_lay.setSpacing(10)

        head = QHBoxLayout()
        self._preview_title = QLabel("Filforhåndsvisning")
        self._preview_title.setObjectName("SectionTitle")
        close_btn = QPushButton("Lukk")
        close_btn.setObjectName("SecondaryButton")
        close_btn.clicked.connect(lambda: self._preview_card.setVisible(False))
        head.addWidget(self._preview_title, 1)
        head.addWidget(close_btn)

        self._preview_body = QLabel("")
        self._preview_body.setTextFormat(Qt.TextFormat.RichText)
        self._preview_body.setWordWrap(True)
        self._preview_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        pr_lay.addLayout(head)
        pr_lay.addWidget(self._preview_body)
        self._preview_card.setVisible(False)
        self._root.addWidget(self._preview_card)

    def _build_file_list_card(self) -> None:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        self._count_lbl = QLabel("Filer")
        self._count_lbl.setObjectName("SectionTitle")
        lay.addWidget(self._count_lbl)

        self._rows_container = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(8)
        lay.addWidget(self._rows_container)

        self._root.addWidget(card)

    def _repolish(self, widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _on_scope_changed(self) -> None:
        data = self._scope_combo.currentData()
        self._scope = str(data) if data else "known"
        self._emit_search()

    def _set_category(self, category: str) -> None:
        self._category = category
        for k, btn in self._cat_buttons.items():
            btn.setProperty("active", "true" if k == category else "false")
            self._repolish(btn)
        self._emit_search()

    def _set_sort(self, sort_by: str) -> None:
        self._sort_by = sort_by
        self._sort_recent_btn.setProperty("active", "true" if sort_by == "recent" else "false")
        self._sort_large_btn.setProperty("active", "true" if sort_by == "largest" else "false")
        self._repolish(self._sort_recent_btn)
        self._repolish(self._sort_large_btn)
        self._emit_search()

    def _emit_search(self) -> None:
        self.search_changed.emit(self._search_input.text().strip(), self._category, self._sort_by, self._scope)

    def current_search_params(self) -> tuple[str, str, str, str]:
        return (self._search_input.text().strip(), self._category, self._sort_by, self._scope)

    def set_appearance(self, theme: str, large_text: bool) -> None:
        self._theme = theme
        self._large_text = large_text
        if self._last_preview_md:
            self._set_preview_markdown(self._last_preview_md)

    def _set_preview_markdown(self, md_text: str) -> None:
        self._last_preview_md = md_text
        palette = get_palette(self._theme)
        base_px = get_base_font_px(self._large_text)
        self._preview_body.setText(markdown_to_html(md_text, palette, base_px))

    def set_searching(self, searching: bool) -> None:
        if searching:
            self._count_lbl.setText("Søker etter filer…")

    def update_disk_status(self, status: SystemStatus) -> None:
        while self._disks_layout.count():
            item = self._disks_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        disks: list[DiskInfo] = list(status.disks)
        if not disks and status.disk_total_gb > 0:
            disks = [
                DiskInfo(
                    drive="C:",
                    root_path="C:\\",
                    label="",
                    free_gb=status.disk_free_gb,
                    total_gb=status.disk_total_gb,
                )
            ]

        if not disks:
            empty = QLabel("Fant ingen disker.")
            empty.setObjectName("MutedText")
            self._disks_layout.addWidget(empty)
            return

        for disk in disks:
            row_w = QWidget()
            r_lay = QVBoxLayout(row_w)
            r_lay.setContentsMargins(0, 0, 0, 0)
            r_lay.setSpacing(4)

            top = QHBoxLayout()
            name_lbl = QLabel(disk.display_name)
            name_lbl.setStyleSheet("font-weight: 600;")
            free_no = format_gb_no(disk.free_gb)
            total_no = format_gb_no(disk.total_gb)
            usage_lbl = QLabel(f"{free_no} GB ledig av {total_no} GB ({disk.used_percent} % brukt)")
            usage_lbl.setObjectName("MutedText")
            top.addWidget(name_lbl)
            top.addStretch(1)
            top.addWidget(usage_lbl)

            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(disk.used_percent)
            bar.setTextVisible(False)
            bar.setFixedHeight(10)

            r_lay.addLayout(top)
            r_lay.addWidget(bar)
            self._disks_layout.addWidget(row_w)

        # Sync scope dropdown options with detected disks (preserving current selection)
        disk_keys = [d.root_path for d in disks]
        if disk_keys != self._known_disk_keys:
            self._known_disk_keys = disk_keys
            prev_scope = self._scope
            self._scope_combo.blockSignals(True)
            self._scope_combo.clear()
            self._scope_combo.addItem("Mine mapper (rask)", "known")
            for disk in disks:
                self._scope_combo.addItem(f"Disk {disk.display_name}", disk.root_path)
            if len(disks) > 1:
                self._scope_combo.addItem("Alle disker", "all_disks")
            idx = self._scope_combo.findData(prev_scope)
            self._scope_combo.setCurrentIndex(idx if idx >= 0 else 0)
            self._scope = str(self._scope_combo.currentData() or "known")
            self._scope_combo.blockSignals(False)

    def set_files(self, entries: list[FileEntry]) -> None:
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        self._count_lbl.setText(f"Fant {len(entries)} {'fil' if len(entries) == 1 else 'filer'}")
        if not entries:
            empty = QLabel("Ingen filer passet med søket ditt.")
            empty.setObjectName("MutedText")
            self._rows_layout.addWidget(empty)
            return

        for entry in entries:
            row_frame = QFrame()
            row_frame.setObjectName("RoutineCard")
            row_lay = QHBoxLayout(row_frame)
            row_lay.setContentsMargins(14, 10, 14, 10)
            row_lay.setSpacing(10)

            info = QVBoxLayout()
            info.setSpacing(2)
            name_lbl = QLabel(entry.name)
            name_lbl.setStyleSheet("font-weight: 600;")
            meta_lbl = QLabel(f"{entry.folder_label}  •  {format_size_no(entry.size_bytes)}")
            meta_lbl.setObjectName("MutedText")
            info.addWidget(name_lbl)
            info.addWidget(meta_lbl)

            open_btn = QPushButton("Åpne i mappe")
            open_btn.setObjectName("SecondaryButton")
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(lambda _c=False, p=entry.path: self.reveal_file_requested.emit(p))

            explain_btn = QPushButton("Forklar fil")
            explain_btn.setObjectName("PrimaryButton")
            explain_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            explain_btn.clicked.connect(lambda _c=False, p=entry.path: self.explain_file_requested.emit(p))

            row_lay.addLayout(info, 1)
            row_lay.addWidget(open_btn)
            row_lay.addWidget(explain_btn)
            self._rows_layout.addWidget(row_frame)

    def show_file_inspection(self, inspection: FileInspection, ai_available: bool) -> None:
        if not inspection.ok:
            self._privacy_card.setVisible(False)
            self._preview_title.setText(inspection.file_name)
            self._set_preview_markdown(inspection.error_no)
            self._preview_card.setVisible(True)
            return

        self._preview_title.setText(f"Lokal forhåndsvisning: {inspection.file_name}")
        self._set_preview_markdown(inspection.offline_preview_no)
        self._preview_card.setVisible(True)

        if ai_available and inspection.excerpt:
            self._pending_ai_file = inspection.file_path
            trunc_note = " (begrenset til maks 10 000 tegn)" if inspection.truncated else ""
            self._privacy_body.setText(
                f"Vil du sende et tekstutdrag fra «{inspection.file_name}»{trunc_note} til Gemini "
                "for å få en enkel norsk forklaring? Ingenting sendes før du trykker Ja."
            )
            self._privacy_card.setVisible(True)
        else:
            self._privacy_card.setVisible(False)

    def show_ai_explanation(self, file_name: str, explanation_no: str) -> None:
        self._privacy_card.setVisible(False)
        self._preview_title.setText(f"AI-forklaring av {file_name}")
        self._set_preview_markdown(explanation_no)
        self._preview_card.setVisible(True)

    def _approve_ai_explain(self) -> None:
        path = self._pending_ai_file
        self._privacy_card.setVisible(False)
        if path:
            self.ai_explain_approved.emit(path)
