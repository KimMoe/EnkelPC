"""Shared guard blocking remote-control tools across URL, app launch, and install actions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

BLOCKED_REMOTE_ACCESS_TERMS: tuple[str, ...] = (
    "anydesk",
    "teamviewer",
    "quicksupport",
    "ultraviewer",
    "rustdesk",
    "supremo",
    "ammyy",
    "logmein",
    "splashtop",
    "screenconnect",
    "connectwise",
    "remotepc",
    "chrome remote desktop",
    "quick assist",
    "hurtighjelp",
    "fjernstyring",
    "fjernhjelp",
)

BLOCKED_REMOTE_ACCESS_DOMAINS: tuple[str, ...] = (
    "anydesk.com",
    "teamviewer.com",
    "ultraviewer.net",
    "rustdesk.com",
    "supremocontrol.com",
    "logmein.com",
    "logmein123.com",
    "splashtop.com",
    "screenconnect.com",
    "connectwise.com",
    "remotepc.com",
    "ammyy.com",
    "remotedesktop.google.com",
    "getscreen.me",
    "helpwire.app",
    "zohoassist.com",
)

REMOTE_ACCESS_WARNING_TEXT = (
    "STOPP – EnkelPC åpner eller installerer aldri fjernstyringsprogrammer som "
    "AnyDesk, TeamViewer, QuickSupport eller lignende.\n\n"
    "Har noen ringt deg eller sendt deg en melding og bedt deg installere eller åpne "
    "et slikt program? Da er det nesten helt sikkert svindel. Legg på med én gang.\n\n"
    "Banken, politiet, Skatteetaten og Microsoft ber deg aldri om å gi fra deg "
    "fjernstyring eller BankID-koder. Hvis du er usikker, ring banken din selv på "
    "telefonnummeret som står bak på bankkortet ditt."
)


@dataclass(frozen=True)
class GuardDecision:
    """Result of checking a name, command, or URL against the remote-access blocklist."""

    blocked: bool
    matched_rule: str = ""
    warning_no: str = ""


def _extract_hostname(text: str) -> str:
    """Extract a normalized hostname if text looks like a URL or domain."""
    candidate = text.strip().lower()
    if not candidate:
        return ""
    if "://" not in candidate and ("." in candidate or "/" in candidate):
        # Only try domain parsing when it does not contain spaces.
        if " " not in candidate:
            candidate = "https://" + candidate
    try:
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        return host
    except ValueError:
        return ""


def is_blocked_remote_domain(url_or_host: str) -> tuple[bool, str]:
    """Return (True, matched_domain) if url_or_host matches any blocked root or subdomain."""
    host = _extract_hostname(url_or_host)
    if not host:
        return False, ""
    for domain in BLOCKED_REMOTE_ACCESS_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return True, domain
    return False, ""


def check_remote_access_target(target: str) -> GuardDecision:
    """Check an app name, winget ID, search phrase, or URL against remote-access rules."""
    raw = str(target or "").strip()
    if not raw:
        return GuardDecision(blocked=False)

    lowered = raw.lower()

    # 1. Domain and subdomain check
    domain_blocked, matched_domain = is_blocked_remote_domain(raw)
    if domain_blocked:
        return GuardDecision(
            blocked=True,
            matched_rule=matched_domain,
            warning_no=REMOTE_ACCESS_WARNING_TEXT,
        )

    # Also inspect any URL-like tokens embedded in free text.
    for token in re.findall(r"[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s]*)?", raw):
        token_blocked, token_domain = is_blocked_remote_domain(token)
        if token_blocked:
            return GuardDecision(
                blocked=True,
                matched_rule=token_domain,
                warning_no=REMOTE_ACCESS_WARNING_TEXT,
            )

    # 2. Keyword / compact name match
    compact = re.sub(r"[^a-z0-9æøå]+", "", lowered)
    for term in BLOCKED_REMOTE_ACCESS_TERMS:
        term_compact = re.sub(r"[^a-z0-9æøå]+", "", term)
        if term in lowered or (term_compact and term_compact in compact):
            return GuardDecision(
                blocked=True,
                matched_rule=term,
                warning_no=REMOTE_ACCESS_WARNING_TEXT,
            )

    return GuardDecision(blocked=False)


def is_blocked_remote_access(target: str) -> bool:
    """Convenience boolean wrapper around check_remote_access_target."""
    return check_remote_access_target(target).blocked
