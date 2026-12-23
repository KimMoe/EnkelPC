"""Clean Markdown, URLs, and file paths so Norwegian TTS sounds calm and natural."""

from __future__ import annotations

import re

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|mailto:)[^)]+\)")
_PAREN_URL_RE = re.compile(r"\s*\(\s*https?://[^)\s]+\s*\)")
_BARE_URL_RE = re.compile(r"https?://(?:www\.)?([^/\s)]+)(?:/[^\s)]*)?", re.IGNORECASE)
_PAREN_WIN_PATH_RE = re.compile(r"\s*\(\s*[A-Za-z]:\\[^)]+\)")
_BARE_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\s,.;:!?()]+\\)*[^\s,.;:!?()]+")
_CODE_FENCE_RE = re.compile(r"\x60{3}[a-zA-Z0-9_-]*\n?(.*?)\x60{3}", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"\x60([^\x60]+)\x60")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_BULLET_RE = re.compile(r"^\s*(?:[•\-*])\s+", re.MULTILINE)
_BOLD_STAR_RE = re.compile(r"\*\*(.+?)\*\*")
_BOLD_UNDER_RE = re.compile(r"__(.+?)__")
_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_UI_EMOJI_RE = re.compile(r"[⚠️📌🖥️🎤🔊⏹⏳🛡️📁⚙️🏠✓✔✖✕🔴🟢🟡]+")


def prepare_text_for_speech(text: str) -> str:
    """Convert a chat reply into clean, natural spoken Norwegian text."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""

    # Replace Markdown links [label](url) with just the readable label.
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)

    # Remove parenthesized Windows paths and URLs (e.g. "(C:\Users\...)" or "(https://www.vg.no)").
    cleaned = _PAREN_WIN_PATH_RE.sub("", cleaned)
    cleaned = _PAREN_URL_RE.sub("", cleaned)

    # Replace any remaining bare Windows paths with a calm Norwegian phrase.
    cleaned = _BARE_WIN_PATH_RE.sub("mappen på datamaskinen", cleaned)

    # Shorten any remaining bare URLs to just the clean domain name (e.g. "vg.no").
    cleaned = _BARE_URL_RE.sub(lambda m: m.group(1).rstrip(".,;:!?"), cleaned)

    # Strip Markdown formatting.
    cleaned = _CODE_FENCE_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _HEADING_RE.sub("", cleaned)
    cleaned = _BULLET_RE.sub("", cleaned)
    cleaned = _BOLD_STAR_RE.sub(r"\1", cleaned)
    cleaned = _BOLD_UNDER_RE.sub(r"\1", cleaned)
    cleaned = _ITALIC_STAR_RE.sub(r"\1", cleaned)
    cleaned = _UI_EMOJI_RE.sub(" ", cleaned)

    # Turn line breaks into natural spoken pauses while keeping existing punctuation.
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        if line[-1] not in ".!?:;":
            line += "."
        lines.append(line)

    result = " ".join(lines)
    result = re.sub(r"\s+([.,!?:;])", r"\1", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    return result
