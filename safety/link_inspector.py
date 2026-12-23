"""100% local/static link and message scam inspector (ZERO network requests)."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from config.settings import load_catalog, load_user_prefs
from safety.remote_access_guard import check_remote_access_target

URL_SHORTENERS: frozenset[str] = frozenset({
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "cutt.ly",
    "rb.gy",
    "shorturl.at",
    "ow.ly",
    "is.gd",
    "rebrand.ly",
    "tiny.cc",
    "goo.gl",
    "buff.ly",
    "s.id",
    "bl.ink",
    "t.ly",
})

# Official root domains for Norwegian institutions/brands commonly impersonated.
BRAND_OFFICIAL_DOMAINS: dict[str, tuple[str, ...]] = {
    "posten": ("posten.no", "bring.no"),
    "postnord": ("postnord.no", "postnord.com"),
    "skatteetaten": ("skatteetaten.no",),
    "nav": ("nav.no",),
    "helsenorge": ("helsenorge.no",),
    "altinn": ("altinn.no",),
    "bankid": ("bankid.no",),
    "politiet": ("politiet.no",),
    "vipps": ("vipps.no", "vippsmobilepay.com"),
    "telenor": ("telenor.no",),
    "telia": ("telia.no",),
    "sparebank1": ("sparebank1.no",),
    "dnb": ("dnb.no",),
    "nordea": ("nordea.no",),
    "sbanken": ("sbanken.no",),
    "danskebank": ("danskebank.no",),
}

BRAND_KEYWORDS: dict[str, tuple[str, ...]] = {
    "posten": ("posten", "pakken din", "tollgebyr", "hentekode"),
    "postnord": ("postnord",),
    "skatteetaten": ("skatteetaten", "skattemelding", "skattepenger", "skatt til gode"),
    "nav": ("nav.no", "fra nav", "nav utbetaling", "nav-utbetaling"),
    "helsenorge": ("helsenorge",),
    "altinn": ("altinn",),
    "bankid": ("bankid", "bank-id"),
    "politiet": ("politiet", "økokrim"),
    "vipps": ("vipps",),
    "telenor": ("telenor",),
    "telia": ("telia",),
    "sparebank1": ("sparebank 1", "sparebank1", "sr-bank", "srbank"),
    "dnb": ("dnb",),
    "nordea": ("nordea",),
    "sbanken": ("sbanken",),
    "danskebank": ("danske bank", "danskebank"),
}

SUSPICIOUS_TLD_HINTS: frozenset[str] = frozenset({
    "help",
    "top",
    "xyz",
    "click",
    "info",
    "icu",
    "buzz",
    "loan",
    "work",
    "support",
    "live",
    "vip",
    "cc",
    "ru",
    "cn",
    "tk",
    "ml",
    "ga",
    "cf",
})

URGENCY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(bankid|engangs?kode|kodebrikke|pin-?kode|kortnummer|cvc)\b", "Spør om BankID, koder eller kortopplysninger"),
    (r"\b(sperres|stenges|suspendert|deaktiveres|umiddelbart|innen\s+\d+\s*(timer?|minutter?))\b", "Skaper tidspress eller truer med sperring"),
    (r"\b(pakken\s+din\s+er\s+stoppet|betal\s+\d+\s*kr|tollgebyr|utestående\s+gebyr)\b", "Typisk pakke- eller gebyrsvindel"),
    (r"\b(bekreft\s+konto|oppdater\s+kort|verifiser\s+identitet|klikk\s+her\s+for\s+å)\b", "Ber deg klikke for å bekrefte konto eller identitet"),
    (r"\b(du\s+har\s+vunnet|premie|gavekort\s+på\s+\d+)\b", "Lover uventet premie eller gavekort"),
)

_URL_REGEX = re.compile(
    r'''(?:https?://[^\s<>"'\)\]]+|\b(?:www\.)?[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?:/[^\s<>"'\)\]]*)?)''',
    re.IGNORECASE,
)


@dataclass
class StaticScamReport:
    """Structured result of local/static scam inspection."""

    risk_level: str  # "high" | "medium" | "low"
    findings: list[str] = field(default_factory=list)
    suspected_official_site: str = ""
    summary_no: str = ""
    urls_found: list[str] = field(default_factory=list)


def extract_urls(text: str) -> list[str]:
    """Extract unique URL-like strings from text without making any network calls."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in _URL_REGEX.finditer(text):
        raw = match.group(0).rstrip(".,;:!?")
        # Ignore email addresses like navn@posten.no
        start = match.start()
        if start > 0 and text[start - 1] == "@":
            continue
        # Ignore plain decimals like 29.50 or version numbers like 3.11
        if re.fullmatch(r"\d+(?:\.\d+)+", raw):
            continue
        key = raw.lower()
        if key not in seen:
            seen.add(key)
            found.append(raw)
    return found


def _parse_host(url_text: str) -> str:
    candidate = url_text.strip()
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        return (urlparse(candidate).hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return ""


def _is_official_domain(host: str, official_domains: tuple[str, ...]) -> bool:
    for domain in official_domains:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def _is_ip_address(host: str) -> bool:
    if not host:
        return False
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _has_non_ascii_or_punycode(host: str) -> bool:
    if "xn--" in host:
        return True
    return any(ord(ch) > 127 for ch in host)


def resolve_safe_official_site(
    site_key: str,
    catalog: dict[str, Any] | None = None,
    user_prefs: dict[str, Any] | None = None,
) -> tuple[str, str] | None:
    """Resolve an official website strictly from the 16 allowed scam-check organizations.

    Never accepts arbitrary URLs, and never returns email providers (Outlook/Gmail), news, or search.
    Returns (display_label, official_url) or None.
    """
    key = str(site_key or "").strip().lower()
    if not key or "://" in key or "/" in key or "." in key:
        return None

    cat = catalog if catalog is not None else load_catalog()
    allowed = set(cat.get("scam_check_official_sites") or [])

    if key == "bank":
        prefs = user_prefs if user_prefs is not None else load_user_prefs()
        saved_bank = str(prefs.get("bank") or "").strip().lower()
        if not saved_bank:
            return None
        key = saved_bank

    if key not in allowed:
        return None

    websites = cat.get("websites") or {}
    entry = websites.get(key)
    if not isinstance(entry, dict):
        return None
    url = str(entry.get("url") or "").strip()
    label = str(entry.get("label") or key.title()).strip()
    if not url.startswith("https://"):
        return None
    return label, url


def _detect_mentioned_brand(text_lower: str, hosts: list[str]) -> str:
    """Identify which of the 16 Norwegian organizations appears to be mentioned or impersonated."""
    # First check hosts directly (for fake brand domains like posten-no.help)
    for brand in BRAND_OFFICIAL_DOMAINS:
        for host in hosts:
            if brand in host:
                return brand
    # Then check text keywords
    for brand, keywords in BRAND_KEYWORDS.items():
        for kw in keywords:
            if kw in text_lower:
                return brand
    return ""


def inspect_text_or_link(
    text: str,
    catalog: dict[str, Any] | None = None,
    user_prefs: dict[str, Any] | None = None,
) -> StaticScamReport:
    """Run a 100% local, static scam inspection on pasted text, SMS, email, or URL."""
    raw = str(text or "").strip()
    if not raw:
        return StaticScamReport(
            risk_level="low",
            findings=[],
            suspected_official_site="",
            summary_no="Lim inn en lenke, SMS eller e-posttekst for å sjekke den lokalt.",
            urls_found=[],
        )

    lowered = raw.lower()
    findings: list[str] = []
    score = 0
    urls = extract_urls(raw)
    hosts: list[str] = []

    # Check remote-access traps first
    remote_guard = check_remote_access_target(raw)
    if remote_guard.blocked:
        score += 4
        findings.append(
            f"Inneholder fjernstyringsverktøy eller -lenke ({remote_guard.matched_rule}) – svært vanlig i telefonsvindel."
        )

    for url in urls:
        host = _parse_host(url)
        if not host:
            continue
        hosts.append(host)

        if _is_ip_address(host):
            score += 3
            findings.append(f"Lenken bruker en ren IP-adresse ({host}) i stedet for et vanlig domenenavn.")

        if _has_non_ascii_or_punycode(host):
            score += 3
            findings.append(f"Domenet «{host}» bruker skjulte spesialtegn (punycode / forvekslingsdomene).")

        if host in URL_SHORTENERS or any(host.endswith("." + s) for s in URL_SHORTENERS):
            score += 2
            findings.append(f"Lenken bruker en lenkeforkorter ({host}) som skjuler hvor du faktisk havner.")

        # Check brand impersonation in domain
        for brand, official_domains in BRAND_OFFICIAL_DOMAINS.items():
            if brand in host and not _is_official_domain(host, official_domains):
                score += 4
                expected = official_domains[0]
                findings.append(
                    f"Falskt kopidomene: «{host}» inneholder «{brand}», men er ikke den ekte adressen ({expected})."
                )

        # Suspicious TLD paired with Norwegian text or brand words
        tld = host.rsplit(".", 1)[-1] if "." in host else ""
        if tld in SUSPICIOUS_TLD_HINTS:
            score += 1
            findings.append(f"Domenet «{host}» bruker toppdomenet «.{tld}», som ofte brukes i svindelmeldinger.")

        if url.lower().startswith("http://"):
            score += 1
            findings.append(f"Lenken «{url}» bruker ukryptert http:// i stedet for https://.")

    # Urgency & phishing phrases in Norwegian text
    for pattern, reason in URGENCY_PATTERNS:
        if re.search(pattern, lowered, flags=re.IGNORECASE):
            score += 2
            if reason not in findings:
                findings.append(reason + ".")

    suspected_brand = _detect_mentioned_brand(lowered, hosts)
    # Verify brand is on the strict 16-organization allowlist
    official = resolve_safe_official_site(suspected_brand, catalog=catalog, user_prefs=user_prefs)
    suspected_key = suspected_brand if official else ""

    # If a known Norwegian brand is mentioned in text AND there is a URL pointing elsewhere, flag it
    if suspected_key and hosts:
        official_domains = BRAND_OFFICIAL_DOMAINS.get(suspected_key, ())
        for host in hosts:
            if not _is_official_domain(host, official_domains):
                msg = (
                    f"Meldingen nevner {official[0]}, men lenken går til «{host}» "
                    f"i stedet for den offisielle siden ({official_domains[0]})."
                )
                if not any(host in f for f in findings):
                    score += 3
                    findings.append(msg)

    if score >= 4:
        risk_level = "high"
        summary_no = (
            "Høy risiko – dette ser ut som svindel. Ikke klikk på lenken, ikke oppgi BankID eller kortnummer, "
            "og gå heller direkte til den offisielle nettsiden selv."
        )
    elif score >= 2:
        risk_level = "medium"
        summary_no = (
            "Usikker melding – jeg fant flere faresignaler. Ikke klikk på lenker i meldingen. "
            "Logg heller inn via den offisielle siden selv, eller ring avsenderen på et nummer du slår opp selv."
        )
    else:
        risk_level = "low"
        summary_no = (
            "Jeg fant ingen kjente tekniske faresignaler i teksten, men kan aldri garantere at noe er 100 % trygt. "
            "Hvis du er i tvil, ikke klikk på lenker – åpne heller den offisielle nettsiden selv."
        )

    return StaticScamReport(
        risk_level=risk_level,
        findings=findings,
        suspected_official_site=suspected_key,
        summary_no=summary_no,
        urls_found=urls,
    )
