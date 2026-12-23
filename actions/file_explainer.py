"""Safe file reading and offline preview helper with proper PDF/DOCX extraction and binary protection."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

MAX_EXCERPT_CHARS = 10_000
LOCAL_PREVIEW_CHARS = 480
MAX_RAW_TEXT_BYTES = 512 * 1024
SUPPORTED_TEXT_EXTENSIONS: frozenset[str] = frozenset({".txt", ".md", ".csv", ".log", ".json"})
SUPPORTED_EXTENSIONS: frozenset[str] = SUPPORTED_TEXT_EXTENSIONS | {".pdf", ".docx"}


@dataclass
class FileInspection:
    """Extracted metadata and bounded text excerpt from a user file."""

    ok: bool
    file_name: str
    file_path: str
    size_bytes: int
    unit_label: str  # e.g. "12 linjer" or "2 sider"
    excerpt: str
    truncated: bool
    offline_preview_no: str
    error_no: str = ""


def format_size_no(size_bytes: int) -> str:
    """Format byte size in readable Norwegian units with decimal comma."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f}".replace(".", ",") + " KB"
    if size_bytes < 1024 ** 3:
        return f"{size_bytes / (1024 * 1024):.1f}".replace(".", ",") + " MB"
    return f"{size_bytes / (1024 ** 3):.2f}".replace(".", ",") + " GB"


def _is_likely_binary(raw: bytes) -> bool:
    """Return True if raw bytes appear to be binary rather than plain UTF-8/text."""
    if not raw:
        return False
    sample = raw[:8192]
    if b"\x00" in sample:
        return True
    decoded = sample.decode("utf-8", errors="replace")
    if not decoded:
        return False
    bad = sum(
        1
        for ch in decoded
        if ch == "\ufffd" or (ord(ch) < 32 and ch not in ("\n", "\r", "\t", "\f"))
    )
    return (bad / len(decoded)) > 0.10


def _read_pdf(path: Path) -> tuple[str, int, int, str]:
    """Read PDF text strictly using pypdf. Never falls back to reading raw PDF bytes."""
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError:
        return (
            "",
            0,
            0,
            "PDF-lesing krever biblioteket «pypdf», som ikke er installert ennå. "
            "Jeg sender aldri rå PDF-data til AI.",
        )

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                decrypted = reader.decrypt("")
            except Exception:
                decrypted = 0
            if not decrypted:
                return (
                    "",
                    0,
                    0,
                    "Denne PDF-filen er passordbeskyttet og kan ikke leses automatisk.",
                )

        total_pages = len(reader.pages)
        parts: list[str] = []
        pages_read = 0
        total_len = 0
        for page in reader.pages:
            pages_read += 1
            txt = (page.extract_text() or "").strip()
            if txt:
                parts.append(txt)
                total_len += len(txt)
                if total_len >= MAX_EXCERPT_CHARS + 500:
                    break

        combined = "\n\n".join(parts).strip()
        alpha_count = sum(1 for ch in combined if ch.isalnum())
        if not combined or alpha_count < 15:
            return (
                "",
                total_pages,
                pages_read,
                "Denne PDF-filen ser ut til å være et skannet bilde uten lesbar tekst. "
                "Jeg sender derfor ikke filen til AI.",
            )
        return combined, total_pages, pages_read, ""
    except Exception as exc:
        return "", 0, 0, f"Kunne ikke lese PDF-filen på en trygg måte: {exc}"


def _read_docx(path: Path) -> tuple[str, int, str]:
    """Extract paragraph text from a .docx file using stdlib zipfile + ElementTree."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return "", 0, "Word-filen mangler forventet dokumentinnhold."
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        paragraphs: list[str] = []
        total_len = 0
        for elem in root.iter():
            if elem.tag.endswith("}p") or elem.tag == "p":
                texts = [
                    child.text
                    for child in elem.iter()
                    if (child.tag.endswith("}t") or child.tag == "t") and child.text
                ]
                para = "".join(texts).strip()
                if para:
                    paragraphs.append(para)
                    total_len += len(para)
                    if total_len >= MAX_EXCERPT_CHARS + 500:
                        break
        combined = "\n\n".join(paragraphs).strip()
        if not combined:
            return "", 0, "Word-dokumentet ser ut til å være tomt eller inneholder bare bilder."
        return combined, len(paragraphs), ""
    except (zipfile.BadZipFile, ET.ParseError, OSError) as exc:
        return "", 0, f"Kunne ikke lese Word-dokumentet: {exc}"


def inspect_file_for_explanation(file_path: str | Path) -> FileInspection:
    """Read a supported file safely, cap text at 10,000 chars, and build a clean offline preview."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return FileInspection(
            ok=False,
            file_name=path.name,
            file_path=str(path),
            size_bytes=0,
            unit_label="",
            excerpt="",
            truncated=False,
            offline_preview_no="",
            error_no=f"Fant ikke filen «{path.name}».",
        )

    ext = path.suffix.lower()
    size_bytes = path.stat().st_size
    size_text = format_size_no(size_bytes)

    if ext not in SUPPORTED_EXTENSIONS:
        return FileInspection(
            ok=False,
            file_name=path.name,
            file_path=str(path),
            size_bytes=size_bytes,
            unit_label="",
            excerpt="",
            truncated=False,
            offline_preview_no="",
            error_no=(
                f"Filtypen «{ext or 'ukjent'}» kan ikke leses som tekst. "
                "Jeg kan lese .pdf, .docx, .txt, .md, .csv, .log og .json."
            ),
        )

    if ext == ".pdf":
        full_text, total_pages, pages_read, note = _read_pdf(path)
        if total_pages > 0 and pages_read < total_pages:
            unit_label = f"{pages_read} av {total_pages} sider lest"
        elif total_pages > 0:
            unit_label = f"{total_pages} {'side' if total_pages == 1 else 'sider'}"
        else:
            unit_label = "PDF"
        if not full_text:
            preview = f"**{path.name}** ({size_text}, {unit_label})\n\n{note}"
            return FileInspection(
                ok=True,
                file_name=path.name,
                file_path=str(path),
                size_bytes=size_bytes,
                unit_label=unit_label,
                excerpt="",
                truncated=False,
                offline_preview_no=preview,
            )
    elif ext == ".docx":
        full_text, para_count, note = _read_docx(path)
        unit_label = f"{para_count} {'avsnitt' if para_count == 1 else 'avsnitt'}"
        if not full_text:
            preview = f"**{path.name}** ({size_text})\n\n{note}"
            return FileInspection(
                ok=True,
                file_name=path.name,
                file_path=str(path),
                size_bytes=size_bytes,
                unit_label=unit_label,
                excerpt="",
                truncated=False,
                offline_preview_no=preview,
            )
    else:
        try:
            with path.open("rb") as fh:
                raw = fh.read(MAX_RAW_TEXT_BYTES)
        except OSError as exc:
            return FileInspection(
                ok=False,
                file_name=path.name,
                file_path=str(path),
                size_bytes=size_bytes,
                unit_label="",
                excerpt="",
                truncated=False,
                offline_preview_no="",
                error_no=f"Kunne ikke åpne filen: {exc}",
            )
        if _is_likely_binary(raw):
            return FileInspection(
                ok=False,
                file_name=path.name,
                file_path=str(path),
                size_bytes=size_bytes,
                unit_label="",
                excerpt="",
                truncated=False,
                offline_preview_no="",
                error_no="Filen ser ut til å inneholde binærdata og ikke vanlig tekst, så den kan ikke leses eller sendes til AI.",
            )
        full_text = raw.decode("utf-8", errors="replace")
        lines = len(full_text.splitlines())
        unit_label = f"{lines} {'linje' if lines == 1 else 'linjer'}"

    truncated = len(full_text) > MAX_EXCERPT_CHARS
    excerpt = full_text[:MAX_EXCERPT_CHARS]
    short_sample = excerpt[:LOCAL_PREVIEW_CHARS].strip()
    if len(excerpt) > LOCAL_PREVIEW_CHARS:
        short_sample += " …"

    offline_preview_no = (
        f"**Størrelse:** {size_text} · **Omfang:** {unit_label}\n\n"
        f"{short_sample if short_sample else '(Filen ser tom ut.)'}"
    )
    return FileInspection(
        ok=True,
        file_name=path.name,
        file_path=str(path),
        size_bytes=size_bytes,
        unit_label=unit_label,
        excerpt=excerpt,
        truncated=truncated,
        offline_preview_no=offline_preview_no,
    )
