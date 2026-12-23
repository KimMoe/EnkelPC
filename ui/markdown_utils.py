"""Lightweight, theme-aware Markdown-to-HTML converter for Qt rich text widgets."""

from __future__ import annotations

import html
import re

from ui.theme import ThemePalette

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_CODE_RE = re.compile(r"`([^`]+)`")
_OL_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_UL_RE = re.compile(r"^\s*[-*•]\s+(.*)$")
_HEADING_RE = re.compile(r"^\s*(#{1,4})\s+(.*)$")
_HR_RE = re.compile(r"^\s*([-*_]){3,}\s*$")


def _format_inline(text: str, palette: ThemePalette) -> str:
    escaped = html.escape(text, quote=False)
    escaped = _CODE_RE.sub(
        rf"<code style='background-color:{palette.bg_subtle}; padding:1px 4px; border-radius:4px;'>\1</code>",
        escaped,
    )
    escaped = _BOLD_RE.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", escaped)
    escaped = _ITALIC_RE.sub(r"<i>\1</i>", escaped)
    return escaped


def markdown_to_html(text: str, palette: ThemePalette, base_px: int = 14) -> str:
    """Convert common Markdown (headings, bold, lists, hr, paragraphs) to clean Qt-compatible HTML."""
    if not text:
        return ""

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[str] = []
    para_buf: list[str] = []
    list_type: str | None = None
    list_items: list[str] = []

    def flush_para() -> None:
        if para_buf:
            joined = "<br>".join(_format_inline(line, palette) for line in para_buf)
            blocks.append(
                f"<p style='margin:0 0 8px 0; line-height:1.5; color:{palette.text_primary}; font-size:{base_px}px;'>"
                f"{joined}</p>"
            )
            para_buf.clear()

    def flush_list() -> None:
        nonlocal list_type
        if list_items and list_type:
            items_html = "".join(
                f"<li style='margin:2px 0; line-height:1.45; color:{palette.text_primary}; font-size:{base_px}px;'>"
                f"{_format_inline(item, palette)}</li>"
                for item in list_items
            )
            blocks.append(
                f"<{list_type} style='margin:4px 0 10px 0; padding-left:20px;'>{items_html}</{list_type}>"
            )
            list_items.clear()
        list_type = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not stripped:
            flush_para()
            flush_list()
            continue

        if _HR_RE.match(stripped):
            flush_para()
            flush_list()
            blocks.append(f"<hr style='border:0; border-top:1px solid {palette.border}; margin:10px 0;'>")
            continue

        h_match = _HEADING_RE.match(raw_line)
        if h_match:
            flush_para()
            flush_list()
            level = len(h_match.group(1))
            h_px = base_px + (5 if level == 1 else 3 if level == 2 else 1)
            blocks.append(
                f"<p style='margin:10px 0 5px 0; font-weight:700; font-size:{h_px}px; color:{palette.text_primary};'>"
                f"{_format_inline(h_match.group(2).strip(), palette)}</p>"
            )
            continue

        ul_match = _UL_RE.match(raw_line)
        if ul_match:
            flush_para()
            if list_type != "ul":
                flush_list()
                list_type = "ul"
            list_items.append(ul_match.group(1).strip())
            continue

        ol_match = _OL_RE.match(raw_line)
        if ol_match:
            flush_para()
            if list_type != "ol":
                flush_list()
                list_type = "ol"
            list_items.append(ol_match.group(1).strip())
            continue

        flush_list()
        para_buf.append(stripped)

    flush_para()
    flush_list()

    return (
        f"<div style='color:{palette.text_primary}; font-size:{base_px}px; line-height:1.5;'>"
        + "".join(blocks)
        + "</div>"
    )
