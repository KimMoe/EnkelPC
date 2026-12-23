"""Clickable photo thumbnail gallery widget embedded inside EnkelPC chat replies."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

THUMB_W = 150
THUMB_H = 112

_SOURCE_LABELS_NO: dict[str, str] = {
    "exif": "tatt dato",
    "filename": "filnavn",
    "folder": "mappe",
    "mtime": "fildato",
}


def load_safe_thumbnail(path: str, *, is_cloud_only: bool = False, max_w: int = THUMB_W, max_h: int = THUMB_H) -> QPixmap | None:
    """Decode a scaled, EXIF-oriented thumbnail without loading full-size photos into RAM.

    Returns None when the photo is OneDrive cloud-only (never touches the file) or unreadable.
    """
    if is_cloud_only or not path:
        return None
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        orig = reader.size()
        if orig.isValid() and orig.width() > 0 and orig.height() > 0:
            scaled = orig.scaled(QSize(max_w, max_h), Qt.AspectRatioMode.KeepAspectRatio)
            if scaled.width() > 0 and scaled.height() > 0:
                reader.setScaledSize(scaled)
        img = reader.read()
        if img.isNull():
            return None
        pix = QPixmap.fromImage(img)
        if pix.isNull():
            return None
        if pix.width() > max_w or pix.height() > max_h:
            pix = pix.scaled(
                max_w,
                max_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return pix
    except Exception:
        return None


def _elide_name(name: str, max_chars: int = 20) -> str:
    if len(name) <= max_chars:
        return name
    return name[: max_chars - 1].rstrip() + "…"


class PhotoCardWidget(QFrame):
    """One clickable photo card with thumbnail, filename, date, and folder button."""

    photo_clicked = Signal(str)
    folder_clicked = Signal(str)

    def __init__(self, photo: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PhotoCard")
        self.photo_path = str(photo.get("path") or "")
        self.photo_folder = str(photo.get("folder") or "")
        self.photo_name = str(photo.get("name") or "")
        self.is_cloud_only = bool(photo.get("is_cloud_only", False))

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.thumb_btn = QPushButton()
        self.thumb_btn.setObjectName("PhotoThumbBtn")
        self.thumb_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.thumb_btn.setFixedHeight(THUMB_H + 8)
        self.thumb_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.thumb_btn.setToolTip(f"Klikk for å åpne {self.photo_name}")
        self.thumb_btn.clicked.connect(lambda: self.photo_clicked.emit(self.photo_path))

        pix = load_safe_thumbnail(self.photo_path, is_cloud_only=self.is_cloud_only)
        if pix is not None:
            self.thumb_btn.setIcon(QIcon(pix))
            self.thumb_btn.setIconSize(pix.size())
            self.thumb_btn.setText("")
        elif self.is_cloud_only:
            self.thumb_btn.setText("☁️\nI OneDrive")
        else:
            self.thumb_btn.setText("🖼️\nÅpne bilde")
        lay.addWidget(self.thumb_btn)

        self.name_label = QLabel(_elide_name(self.photo_name))
        self.name_label.setObjectName("PhotoNameLabel")
        self.name_label.setToolTip(self.photo_name)
        lay.addWidget(self.name_label)

        date_disp = str(photo.get("date_display") or "")
        src_no = _SOURCE_LABELS_NO.get(str(photo.get("date_source") or ""), "")
        meta_text = f"{date_disp} · {src_no}" if (date_disp and src_no) else date_disp
        self.date_label = QLabel(meta_text)
        self.date_label.setObjectName("PhotoDateLabel")
        lay.addWidget(self.date_label)

        if self.photo_folder:
            self.folder_btn = QPushButton("📁 Mappe")
            self.folder_btn.setObjectName("PhotoFolderBtn")
            self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.folder_btn.setToolTip(f"Åpne mappen: {self.photo_folder}")
            self.folder_btn.clicked.connect(lambda: self.folder_clicked.emit(self.photo_folder))
            lay.addWidget(self.folder_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        else:
            self.folder_btn = None


class PhotoGalleryWidget(QWidget):
    """3-column clickable thumbnail grid with Load More and Open Folder actions."""

    photo_open_requested = Signal(str)
    folder_open_requested = Signal(str)
    load_more_requested = Signal(dict)

    def __init__(self, gallery_data: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PhotoGallery")
        self.cards: list[PhotoCardWidget] = []

        photos = list(gallery_data.get("photos") or [])
        total_matches = int(gallery_data.get("total_matches") or len(photos))
        offset = int(gallery_data.get("offset") or 0)
        limit = int(gallery_data.get("limit") or 12)
        root_folder = str(gallery_data.get("root_folder") or "")
        search_params = dict(gallery_data.get("search_params") or {})

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 4)
        outer.setSpacing(10)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        cols = 3
        for c in range(cols):
            grid.setColumnStretch(c, 1)

        for idx, photo in enumerate(photos):
            card = PhotoCardWidget(photo, self)
            card.photo_clicked.connect(self.photo_open_requested.emit)
            card.folder_clicked.connect(self.folder_open_requested.emit)
            self.cards.append(card)
            grid.addWidget(card, idx // cols, idx % cols)

        outer.addLayout(grid)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(8)

        remaining = total_matches - (offset + len(photos))
        self.load_more_btn: QPushButton | None = None
        if remaining > 0:
            next_params = dict(search_params)
            next_params["offset"] = offset + len(photos)
            next_params["limit"] = limit
            self.load_more_btn = QPushButton(f"Vis flere bilder ({remaining} til)")
            self.load_more_btn.setObjectName("SecondaryButton")
            self.load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)

            def _on_more(_checked: bool = False, p: dict[str, Any] = next_params) -> None:
                if self.load_more_btn is not None:
                    self.load_more_btn.setEnabled(False)
                    self.load_more_btn.setText("Henter flere bilder…")
                self.load_more_requested.emit(p)

            self.load_more_btn.clicked.connect(_on_more)
            footer.addWidget(self.load_more_btn)

        self.open_root_btn: QPushButton | None = None
        if root_folder:
            self.open_root_btn = QPushButton("📁 Åpne Bilder-mappen")
            self.open_root_btn.setObjectName("ChipButton")
            self.open_root_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.open_root_btn.clicked.connect(lambda: self.folder_open_requested.emit(root_folder))
            footer.addWidget(self.open_root_btn)

        footer.addStretch(1)
        if self.load_more_btn is not None or self.open_root_btn is not None:
            outer.addLayout(footer)
