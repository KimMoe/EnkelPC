"""Central redaction of secrets (AI key, webhook URLs, tokens) for logs and bug reports.

Every log record written by EnkelPC passes through RedactingFormatter, and the bug
report sanitizer reuses redact_secrets(), so secrets are replaced by "[REDACTED]"
in one consistent way.
"""

from __future__ import annotations

import logging
import os
import re
from urllib.parse import quote

REDACTED = "[REDACTED]"

# Google API keys traditionally start with "AIza"; newer keys use other formats, so the
# actual configured key value is also redacted (see _configured_secret_values).
_GOOGLE_KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")
# ?key=... / &key=... query parameters, and other secret query parameters.
_QUERY_KEY_RE = re.compile(r"(?i)([?&](?:key|api_key|apikey|access_token|token)=)[^\s&#'\"<>]+")
# Header or dict style: x-goog-api-key: value, 'x-goog-api-key': 'value'
_HEADER_KEY_RE = re.compile(r"(?i)(['\"]?x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^\s,;'\"&}]+")
# Assignments such as api_key=value or "api-key": "value"
_ASSIGN_KEY_RE = re.compile(r"(?i)(\bapi[_-]?key\b['\"]?\s*[:=]\s*['\"]?)[^\s,;'\"&}]+")
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9\-._~+/=]+")
_WEBHOOK_RE = re.compile(
    r"https://(?:canary\.|ptb\.)?(?:discord|discordapp)\.com/api/(?:v\d+/)?webhooks/\d+/[^\s'\"<>]+"
)

_MIN_SECRET_LEN = 8


def _configured_secret_values() -> list[str]:
    """Return the configured Gemini key and webhook URL (and URL-encoded forms), read at runtime.

    Values are never printed or logged by this module.
    """
    values: list[str] = []
    try:
        from config.settings import get_gemini_api_key

        key = (get_gemini_api_key() or "").strip()
    except Exception:  # noqa: BLE001
        key = os.environ.get("GEMINI_API_KEY", "").strip()
    hook = os.environ.get("BUG_REPORT_WEBHOOK_URL", "").strip()
    for value in (key, hook):
        if len(value) >= _MIN_SECRET_LEN:
            values.append(value)
            encoded = quote(value, safe="")
            if encoded != value:
                values.append(encoded)
    # Longest first so partial overlaps are fully replaced.
    return sorted(set(values), key=len, reverse=True)


def redact_secrets(text: str) -> str:
    """Replace API keys, tokens and webhook URLs in *text* with "[REDACTED]"."""
    if not text:
        return text
    out = str(text)
    for value in _configured_secret_values():
        if value in out:
            out = out.replace(value, REDACTED)
    out = _WEBHOOK_RE.sub(REDACTED, out)
    out = _GOOGLE_KEY_RE.sub(REDACTED, out)
    out = _QUERY_KEY_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _HEADER_KEY_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _ASSIGN_KEY_RE.sub(lambda m: m.group(1) + REDACTED, out)
    out = _BEARER_RE.sub(lambda m: m.group(1) + REDACTED, out)
    return out


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts secrets from the final formatted message, tracebacks included."""

    def format(self, record: logging.LogRecord) -> str:
        try:
            text = super().format(record)
        except Exception:  # noqa: BLE001
            text = f"{record.levelname}: <unformattable log record>"
        try:
            return redact_secrets(text)
        except Exception:  # noqa: BLE001
            return "<log message hidden: redaction failed>"


def install_redaction(logger: logging.Logger) -> None:
    """Wrap every handler formatter of *logger* with redaction (idempotent)."""
    for handler in logger.handlers:
        if not isinstance(handler.formatter, RedactingFormatter):
            base = handler.formatter
            handler.setFormatter(
                RedactingFormatter(
                    base._fmt if base is not None else None,  # noqa: SLF001
                    base.datefmt if base is not None else None,
                )
            )
