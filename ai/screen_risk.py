"""Parse the structured risk header from Gemini screen explanations."""

from __future__ import annotations

import re

SEVERITY_DANGER = "danger"
SEVERITY_WARNING = "warning"
SEVERITY_NORMAL = "normal"

_HEADER_RE = re.compile(
    r"^\s*[*_#>\s]*RISIKO\s*[:：]\s*[*_]*\s*(SVINDEL|MISTENKELIG|NORMAL)\b[*_\s.]*$",
    re.IGNORECASE,
)

_TAG_TO_SEVERITY = {
    "SVINDEL": SEVERITY_DANGER,
    "MISTENKELIG": SEVERITY_WARNING,
    "NORMAL": SEVERITY_NORMAL,
}

# Phrases that clearly signal a scam warning when the header is missing.
_DANGER_PHRASES = (
    "ser ut som typisk svindel",
    "ser ut som svindel",
    "er svindel",
    "kjendissvindel",
    "phishing",
    "falsk varsel",
    "falskt varsel",
    "falsk virusvarsel",
    "svindelforsøk",
)

_WARNING_PHRASES = (
    "ser mistenkelig ut",
    "virker mistenkelig",
    "kan være svindel",
)


def _fallback_severity(text: str) -> str:
    low = text.lower()
    if any(p in low for p in _DANGER_PHRASES):
        return SEVERITY_DANGER
    if "advarsel" in low and "svindel" in low:
        return SEVERITY_DANGER
    if any(p in low for p in _WARNING_PHRASES):
        return SEVERITY_WARNING
    return SEVERITY_NORMAL


def parse_screen_risk(text: str) -> tuple[str, str]:
    """Return (severity, cleaned_markdown) where severity is danger, warning or normal."""
    raw = text or ""
    lines = raw.splitlines()
    for idx, line in enumerate(lines[:5]):
        if not line.strip():
            continue
        match = _HEADER_RE.match(line)
        if match:
            severity = _TAG_TO_SEVERITY[match.group(1).upper()]
            cleaned = "\n".join(lines[:idx] + lines[idx + 1 :]).strip()
            if severity == SEVERITY_NORMAL:
                # Still honor an obvious scam warning in the body.
                if _fallback_severity(cleaned) == SEVERITY_DANGER:
                    severity = SEVERITY_DANGER
            return severity, cleaned
        break
    cleaned = raw.strip()
    return _fallback_severity(cleaned), cleaned
