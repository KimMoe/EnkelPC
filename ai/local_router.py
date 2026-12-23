"""Genuine offline Norwegian rule-based command router (zero API key required)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from safety.link_inspector import extract_urls
from safety.remote_access_guard import check_remote_access_target


@dataclass
class RoutedIntent:
    """Structured command intent produced by either local_router or Gemini."""

    action: str  # allowlisted action name, or "reply" for conversational answer
    params: dict[str, Any] = field(default_factory=dict)
    reply_no: str = ""
    source: str = "local"  # "local" | "gemini"


_SITE_ALIASES: dict[str, tuple[str, ...]] = {
    "vg": ("vg", "vg.no", "verdens gang"),
    "nrk": ("nrk", "nrk.no"),
    "yr": ("yr", "yr.no", "værmelding", "været"),
    "dagbladet": ("dagbladet",),
    "tv2": ("tv2", "tv 2"),
    "aftenposten": ("aftenposten",),
    "finn": ("finn", "finn.no"),
    "youtube": ("youtube",),
    "wikipedia": ("wikipedia",),
    "gmail": ("gmail",),
    "outlook_web": ("outlook", "hotmail"),
    "online_epost": ("online.no", "online epost"),
    "yahoo_mail": ("yahoo mail", "yahoo"),
    "nav": ("nav.no", "åpne nav", "gå til nav", "til nav"),
    "helsenorge": ("helsenorge",),
    "altinn": ("altinn",),
    "skatteetaten": ("skatteetaten", "skattemelding"),
    "posten": ("posten", "posten.no"),
    "postnord": ("postnord",),
    "bankid": ("bankid",),
    "politiet": ("politiet",),
    "vipps": ("vipps",),
    "telenor": ("telenor",),
    "telia": ("telia",),
    "sparebank1": ("sparebank 1", "sparebank1", "sr-bank"),
    "dnb": ("dnb",),
    "nordea": ("nordea",),
    "sbanken": ("sbanken",),
    "danskebank": ("danske bank", "danskebank"),
    "bank": ("nettbank", "banken min", "min bank", "åpne bank"),
    "email": ("e-post", "epost", "mailen min", "innboksen"),
}

_FOLDER_ALIASES: dict[str, tuple[str, ...]] = {
    "pictures": ("bilder", "bildene mine", "foto", "pictures"),
    "documents": ("dokumenter", "dokumentene mine", "documents"),
    "downloads": ("nedlastinger", "nedlastninger", "downloads"),
    "desktop": ("skrivebord", "skrivebordet", "desktop"),
    "music": ("musikk", "music"),
    "videos": ("mine videoer", "videoene mine", "videomappen", "video-mappen", "åpne videoer", "mine filmer", "filmene mine"),
}

_SETTING_ALIASES: dict[str, tuple[str, ...]] = {
    "background": ("bakgrunn", "bakgrunnsbilde"),
    "text_size": ("tekststørrelse", "større tekst i windows"),
    "display": ("skjerminnstillinger", "oppløsning"),
    "sound": ("lydinnstillinger",),
    "wifi": ("wifi-innstillinger", "nettverksinnstillinger"),
    "bluetooth": ("bluetooth",),
    "printers": ("skriverinnstillinger", "skriverkø"),
    "updates": ("windows update", "oppdateringer", "er pc-en oppdatert"),
    "storage": ("lagringsinnstillinger",),
    "apps": ("apper og funksjoner", "avinstallere"),
    "privacy": ("personverninnstillinger",),
}

_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "calculator": ("kalkulator", "calc"),
    "paint": ("paint", "tegneprogram"),
    "notepad": ("notisblokk", "notepad"),
    "explorer": ("filutforsker", "utforsker"),
    "snipping_tool": ("utklippsverktøy",),
    "photos": ("bilder-appen",),
    "edge": ("edge", "microsoft edge"),
    "chrome": ("chrome", "google chrome"),
    "firefox": ("firefox",),
    "word": ("word", "microsoft word"),
    "excel": ("excel",),
    "outlook": ("outlook-appen",),
    "spotify": ("spotify",),
    "steam": ("steam",),
}

_INSTALL_ALIASES: dict[str, tuple[str, ...]] = {
    "steam": ("steam",),
    "chrome": ("chrome", "google chrome"),
    "firefox": ("firefox",),
    "spotify": ("spotify",),
    "vlc": ("vlc",),
    "zoom": ("zoom",),
    "discord": ("discord",),
    "libreoffice": ("libreoffice",),
    "7zip": ("7zip", "7-zip"),
    "notepadpp": ("notepad++", "notepadpp"),
}


_EXPLAIN_SCREEN_PHRASES: tuple[str, ...] = (
    "forklar skjermen",
    "forklar hva som er på skjermen",
    "forklar hva som står på skjermen",
    "hva er på skjermen",
    "hva står på skjermen",
    "hva viser skjermen",
    "se skjermen",
    "se på skjermen",
    "les skjermen",
)


_BILL_PATTERNS: tuple[str, ...] = (
    r"\bbetal\w*\b.*\bregning",
    r"\bregning\w*\b.*\bbetal",
    r"\bbetal\w*\s+\w*regning",
    r"\bfaktura\w*\b.*\bbetal|\bbetal\w*\b.*\bfaktura",
    r"\bbetale\s+(?:strøm|husleie|forsikring)",
)


def is_bill_payment_request(user_text: str) -> bool:
    """True when the user wants to pay a bill (route to their online bank)."""
    lower = " ".join(str(user_text or "").lower().split())
    return any(re.search(p, lower) for p in _BILL_PATTERNS)


# Filler words stripped from YouTube requests to get a clean search query (longest first).
_YOUTUBE_FILLERS: tuple[str, ...] = (
    "kan du", "jeg vil se", "jeg vil gjerne se", "jeg vil", "vil du", "for meg", "åpne", "gå til",
    "søk etter", "søk på", "søk", "finn meg", "finn", "vis meg", "vis", "spill av", "spill", "se på", "se",
    "en video om", "en video av", "en video med", "videoer om", "videoer av", "videoer med",
    "video om", "video av", "video med", "noen videoer", "en video", "videoer", "videoen", "video",
    "på youtube", "i youtube", "fra youtube", "youtube", "takk", "please", "gjerne",
)


def extract_youtube_query(user_text: str) -> str:
    """Return the search topic from a YouTube request, or "" when the user only wants YouTube itself."""
    q = " " + " ".join(str(user_text or "").lower().split()) + " "
    q = re.sub(r"[?!.,«»\"]", " ", q)
    changed = True
    while changed:
        changed = False
        for filler in sorted(_YOUTUBE_FILLERS, key=len, reverse=True):
            new_q = re.sub(rf"(?<!\w){re.escape(filler)}(?!\w)", " ", q)
            if new_q != q:
                q, changed = new_q, True
    q = " ".join(q.split())
    q = re.sub(r"^(?:om|av|med|på|til|en|et)\s+", "", q)
    q = re.sub(r"\s+(?:om|av|med|på|til)$", "", q)
    return q.strip()


def is_explain_screen_request(user_text: str) -> bool:
    """True when the user asks EnkelPC to look at and explain the current screen."""
    lower = " ".join(str(user_text or "").lower().split())
    return any(p in lower for p in _EXPLAIN_SCREEN_PHRASES)


# Words that clearly mean a Wi-Fi / wireless network change
_WIFI_WORDS = ("wifi", "wi-fi", "trådløst", "trådløs", "nettverk", "nettet", "5g", "5ghz", "2.4", "telia", "telenor")

# Hardware / peripherals: "koble til <these>" is NEVER a Wi-Fi switch
_HARDWARE_WORDS = (
    "webcam", "webkamera", "kamera", "skriver", "printer", "headset", "hodetelefon", "høyttaler",
    "mus", "musa", "tastatur", "skjerm", "tv", "bluetooth", "usb", "telefon", "mobil", "ipad", "iphone",
)

# General question openers (how-to / can-I / knowledge questions)
_QUESTION_OPENERS = (
    "kan jeg", "kan man", "kan du", "hvordan", "hva", "hvorfor", "hvem", "hvilken", "hvilke", "hvor mye",
    "hvor mange", "når", "er det", "går det an", "hjelp meg å forstå", "forklar",
)

OFFLINE_QUESTION_REPLY_NO = (
    "Det er et godt spørsmål! EnkelPC kjører nå uten AI-tilkobling (ingen Gemini-nøkkel eller ingen kontakt), "
    "så jeg kan dessverre ikke svare på spørsmål ennå. Jeg kan fortsatt åpne ting for deg, for eksempel "
    "«Åpne VG», «Se bildene mine» eller «Søk på Google etter …»."
)


def _has_word(lower: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<![\w]){re.escape(w)}(?![\w])", lower) for w in words)


def is_direct_question(text: str) -> bool:
    """True for general questions that should be answered, not turned into an action."""
    lower = (text or "").strip().lower()
    if not lower:
        return False
    if lower.endswith("?"):
        return True
    return any(lower.startswith(op + " ") for op in _QUESTION_OPENERS)


def extract_wifi_switch_target(text: str) -> str | None:
    """Return the SSID only when the user explicitly asks to switch Wi-Fi network."""
    raw = (text or "").strip()
    lower = raw.lower()
    m = re.search(r"(?:bytt|koble|kople)\s+(?:(?:wifi|wi-fi|nett|nettet|nettverket|trådløst(?:\s+nett)?)\s+)?til\s+(?:(?:nettverket|wifi|wi-fi|nettet)\s+)?([\w\-.]+)", raw, re.IGNORECASE)
    if not m:
        return None
    ssid = m.group(1)
    target_lower = lower[m.start(1):]
    if _has_word(target_lower, _HARDWARE_WORDS) or _has_word(lower, _HARDWARE_WORDS):
        return None
    has_wifi_word = _has_word(lower, _WIFI_WORDS)
    # How-to / can-I questions without Wi-Fi words are questions, not commands
    if not has_wifi_word and (is_direct_question(raw) or re.search(r"\bkobler\b", lower)):
        return None
    # "bytt til X" / "koble til X" without Wi-Fi words: only SSID-like targets (contain digit, dash or uppercase)
    if not has_wifi_word and not re.search(r"[0-9\-A-Z]", ssid):
        return None
    return ssid


def match_google_request(text: str) -> "RoutedIntent | None":
    """Open Google only on explicit request; 'søk på google etter X' searches for X."""
    lower = (text or "").strip().lower().rstrip("?.!")
    if "google" not in lower or "google chrome" in lower or "chrome" in lower:
        return None
    m = re.search(r"(?:søk|let|sjekk)\s+(?:på|i|med)\s+google\s+(?:etter|om|på)?\s*(.+)", lower)
    if not m:
        m = re.search(r"^google\s+(?!\.)(.+)", lower)
    if m:
        q = m.group(1).strip(' «»"')
        if q:
            return RoutedIntent(action="open_url", params={"site": "google", "query": q})
    if re.search(r"\b(?:åpne|gå til|start|vis)\s+google\b", lower) or lower == "google":
        return RoutedIntent(action="open_url", params={"site": "google"})
    return None


_CALENDAR_OPEN_RE = re.compile(
    r"\b(?:åpne|åpn|åne|åpen|apne|vis|start|finn fram|finn frem)\b.{0,25}\b(?:kalender|kalenderen|calendar)\b"
    r"|\bkalenderen min\b|\bmin kalender\b"
)


def is_calendar_open_request(user_text: str) -> bool:
    """True for requests to open the calendar (not questions like «er det en kalender på pc?»)."""
    return bool(_CALENDAR_OPEN_RE.search((user_text or "").lower()))


# Words that signal the user wants advice, a program, an app, a website or a how-to
# answer rather than opening one of their own local folders.
_ADVICE_MARKERS: tuple[str, ...] = (
    "program", "app", "appen", "nettside", "nettsted", "verktøy", "online", "på nett", "på nettet",
    "gratis", "tips", "anbefal", "anbefaling", "råd", "hvilket", "hvilken", "hvilke", "hvordan",
    "hvor kan", "redigere", "redigerer", "laste ned", "last ned", "installere", "trenger",
)
_EXPLICIT_FOLDER_MARKERS: tuple[str, ...] = ("mappen", "mappa", "mine", "bildene mine", "dokumentene mine")


def is_advice_or_program_request(text: str) -> bool:
    """True when the text asks for a program/app/website/advice/how-to instead of a local folder."""
    lower = text.lower()
    if any(m in lower for m in ("mappen", "mappa")):
        return False
    return any(re.search(rf"\b{re.escape(m)}", lower) for m in _ADVICE_MARKERS)



_AUDIO_SWITCH_DEVICE_HINTS: tuple[str, ...] = (
    "hodetelefon",
    "headset",
    "hedset",
    "øretelefon",
    "ørepropp",
    "øreplugg",
    "høyttaler",
    "høytaler",
    "speaker",
    "skjerm",
    "hdmi",
    "hyperx",
    "realtek",
)


def extract_audio_output_target(text: str) -> str | None:
    """Conservatively extract an explicit audio-output list/switch request for offline fallback."""
    lower = text.strip().lower()
    if not lower:
        return None
    if re.search(r"\b(?:hvilke|vis|liste\s+over|hvilken)\s+lydenhet(?:er|en)?\b", lower):
        return "list"
    # Never trigger on general questions/advice like "hvilke hodetelefoner anbefaler du?"
    if is_advice_or_program_request(lower):
        return None
    # Explicit "bytt lyd til <target>" / "send lyden til <target>" / "bytt lydenhet til <target>"
    m_explicit = re.search(
        r"\b(?:bytte?|skifte?|endre|sende?|flytte?)\s+(?:lyd(?:en|utgang(?:en)?|enhet(?:en)?)?)\s+til\s+(.+)",
        lower,
    )
    if m_explicit:
        target = m_explicit.group(1).strip(' ?.!«»"')
        if target:
            return target
    # Explicit "bytt til <known audio device word>" (never bare "hodetelefoner" without switch verb)
    m_switch = re.search(r"\b(?:bytte?|skifte?|endre)\s+til\s+(.+)", lower)
    if m_switch:
        target = m_switch.group(1).strip(' ?.!«»"')
        if target and any(hint in target for hint in _AUDIO_SWITCH_DEVICE_HINTS):
            return target
    return None


def match_everyday_fallback(raw: str) -> RoutedIntent | None:
    """Conservative offline fallback rules for the 4 everyday helper features."""
    lower = " ".join(str(raw or "").lower().split()).strip()
    if not lower:
        return None

    # Never trigger on how-to / advice questions
    if lower.startswith(("hvordan ", "hvorfor ", "hva er ", "hva gjør ")):
        return None

    # 1. Empty Recycle Bin (explicit only)
    if re.search(r"\b(?:tøm|tømme|slett|rensk)\s+(?:hele\s+)?papirkurv(?:en|a)?\b", lower):
        return RoutedIntent(action="empty_recycle_bin")

    # 1a. Installed programs overview / uninstall (explicit only)
    m_un = re.match(r"^(?:kan du\s+)?(?:avinstaller|avinstallere)\s+(?:programmet\s+)?(.+?)[.!?]*$", lower)
    if m_un and m_un.group(1).strip():
        return RoutedIntent(action="uninstall_app", params={"app_name": m_un.group(1).strip()})
    if re.search(r"\b(?:vis|se)\s+alle\s+(?:mine\s+)?(?:installerte\s+)?(?:programmer|programmene|apper)\b", lower):
        return RoutedIntent(action="list_installed_apps", params={"offset": 0, "limit": 100})
    m_next = re.search(r"\b(?:vis|se)\s+(?:de\s+)?(\d{1,3})\s+neste\b|\bneste\s+(\d{1,3})\s+programmer\b", lower)
    if m_next:
        n = int(m_next.group(1) or m_next.group(2))
        return RoutedIntent(action="list_installed_apps", params={"offset": n, "limit": n})
    if re.search(
        r"\b(?:vis|se|liste?)\s+(?:alle\s+)?(?:mine\s+)?installerte\s+(?:programmer|apper)\b"
        r"|\bhvilke\s+programmer\s+har\s+jeg\b",
        lower,
    ):
        return RoutedIntent(action="list_installed_apps")

    # 1a2. Photo search by year / month / season (explicit offline fallback)
    if re.search(r"\b(?:bilder|bildene|foto|fotos|fotografier)\b", lower):
        m_range = re.search(r"\bfra\s+(199\d|20[0-3]\d)\s*(?:til|-)\s*(199\d|20[0-3]\d)\b", lower)
        m_year = re.search(r"\b(199\d|20[0-3]\d)\b", lower)
        if m_range:
            return RoutedIntent(
                action="search_photos",
                params={"year_from": int(m_range.group(1)), "year_to": int(m_range.group(2))},
            )
        if m_year:
            p: dict[str, Any] = {"year": int(m_year.group(1))}
            month_map = {
                "januar": 1, "februar": 2, "mars": 3, "april": 4, "mai": 5, "juni": 6,
                "juli": 7, "august": 8, "september": 9, "oktober": 10, "november": 11, "desember": 12,
                "jul": 12, "julen": 12, "jula": 12,
            }
            for m_word, m_num in month_map.items():
                if re.search(rf"\b{m_word}\b", lower):
                    p["month"] = m_num
                    break
            if "month" not in p:
                if re.search(r"\b(?:sommer|sommeren)\b", lower):
                    p["month_from"], p["month_to"] = 6, 8
                elif re.search(r"\b(?:vår|våren)\b", lower):
                    p["month_from"], p["month_to"] = 3, 5
                elif re.search(r"\b(?:høst|høsten)\b", lower):
                    p["month_from"], p["month_to"] = 9, 11
                elif re.search(r"\b(?:vinter|vinteren)\b", lower):
                    p["month_from"], p["month_to"] = 12, 2
            return RoutedIntent(action="search_photos", params=p)

    # 1b. Safe PC cleanup (explicit only)
    if re.search(
        r"\brydd\s+(?:opp\s+)?(?:på\s+)?(?:pc(?:-?en)?|datamaskin(?:en)?)(?:\s+min)?\b"
        r"|\brydd\s+plass\b|\bfrigjør\s+(?:diskplass|plass)\b"
        r"|\b(?:slett|fjern)\s+(?:søppelfiler|midlertidige\s+filer)\b",
        lower,
    ):
        return RoutedIntent(action="cleanup_pc")

    # 2. Close hung/frozen app (explicit only)
    if re.search(
        r"\b(?:lukk|avslutt|stopp)\s+(?:et\s+)?(?:program(?:met)?|app(?:en)?)\s+som\s+(?:har\s+hengt\s+seg|ikke\s+svarer|er\s+frosset)\b"
        r"|\blukk\s+frosset\s+program\b"
        r"|\bhvilke\s+programmer\s+(?:kjører|er\s+åpne)\b",
        lower,
    ):
        return RoutedIntent(action="close_hung_app", params={"target": "list"})
    m_close = re.search(
        r"\b(?:lukk|avslutt|tving\s+avslutning\s+på)\s+([\w\s.\-]+?)\s+som\s+(?:har\s+hengt\s+seg|ikke\s+svarer|er\s+frosset)\b",
        lower,
    )
    if m_close:
        target = m_close.group(1).strip(' ?.!«»"')
        if target:
            return RoutedIntent(action="close_hung_app", params={"target": target})

    # 3. Screenshot for family (explicit only; never explain_screen)
    if re.search(
        r"\b(?:ta|lagre)\s+(?:et\s+)?skjermbilde(?:t)?(?:\s+(?:til|for)\s+(?:familien|familie|sønnen|datteren|hjelp))?\b",
        lower,
    ) and not is_explain_screen_request(lower):
        return RoutedIntent(action="screenshot_for_family")

    # 4. Browser saved passwords: explain only (browsers block external edge:// / chrome:// launches)
    if re.search(r"\b(?:lagrede\s+passord|passordene\s+mine|(?:se|vis|åpne)\s+(?:mine\s+|lagrede\s+)?passord(?:ene)?)\b", lower):
        from platform_layer.base import BROWSER_PASSWORDS_GUIDE_NO

        return RoutedIntent(action="reply", reply_no=BROWSER_PASSWORDS_GUIDE_NO)

    return None


def route_command_locally(
    user_text: str,
    routines: list[dict[str, Any]] | None = None,
) -> RoutedIntent:
    """Parse a Norwegian user request into an allowlisted action without needing Gemini."""
    raw = str(user_text or "").strip()
    if not raw:
        return RoutedIntent(action="reply", reply_no="Skriv hva du vil gjøre, så hjelper jeg deg.")

    lower = raw.lower()

    # 1. Remote-access trap check ALWAYS runs first
    if check_remote_access_target(raw).blocked:
        return RoutedIntent(action="remote_access_warning")

    # 1b. "Explain my screen" is handled by the Home view (screenshot + explicit consent)
    if is_explain_screen_request(raw):
        return RoutedIntent(action="explain_screen")

    # 1c. Paying bills -> the user's online bank (Level 1 open)
    if is_bill_payment_request(raw):
        return RoutedIntent(action="pay_bills")

    # 1c2. Opening the calendar (Windows Calendar app, web calendar fallback)
    if is_calendar_open_request(raw):
        return RoutedIntent(action="launch_app", params={"app": "calendar"})

    # 1d. YouTube BEFORE any local folder/file keyword ("video" must never open the Videos folder)
    if "youtube" in lower:
        yt_query = extract_youtube_query(raw)
        if yt_query:
            return RoutedIntent(action="open_url", params={"site": "youtube", "query": yt_query})
        return RoutedIntent(action="open_url", params={"site": "youtube"})

    # 1e. Google: only when the user explicitly asks to open or search Google
    google_intent = match_google_request(raw)
    if google_intent is not None:
        return google_intent

    # 2. Scam check / suspicious SMS or links
    scam_triggers = ("svindel", "scam", "phishing", "falsk", "er dette ekte", "trygg lenke", "sjekk lenke", "sjekk sms")
    urls = extract_urls(raw)
    if any(t in lower for t in scam_triggers):
        # If user pasted text or a URL alongside the question, inspect it directly
        if len(raw) > 28 or urls:
            return RoutedIntent(action="scam_check", params={"text": raw})
        return RoutedIntent(action="scam_check", params={"text": ""})

    # 3. Display / mode preferences inside EnkelPC
    if any(w in lower for w in ("stor tekst", "større tekst", "normal tekst", "vanlig tekst", "enkel modus")):
        turn_off = any(w in lower for w in ("av", "slå av", "deaktiver", "standard", "normal", "vanlig"))
        return RoutedIntent(action="save_preference", params={"large_text": not turn_off})
    if "mørk modus" in lower or "dark mode" in lower:
        return RoutedIntent(action="save_preference", params={"theme": "dark"})
    if "lys modus" in lower or "light mode" in lower:
        return RoutedIntent(action="save_preference", params={"theme": "light"})

    # 4. Named routines
    for routine in routines or []:
        rname = str(routine.get("name") or "").strip().lower()
        rid = str(routine.get("id") or "").strip().lower()
        if rname and (
            lower == rname
            or f"kjør {rname}" in lower
            or f"start {rname}" in lower
            or f"{rname}rutine" in lower
            or (rid and rid in lower and "rutine" in lower)
        ):
            return RoutedIntent(action="run_routine", params={"routine_id": rid or rname})

    # 5. Power actions (always Level-2 confirmation)
    if any(w in lower for w in ("slå av pc", "skru av pc", "shutdown")):
        return RoutedIntent(action="power_action", params={"mode": "shutdown"})
    if any(w in lower for w in ("start på nytt", "start pc-en på nytt", "starte pc-en på nytt", "omstart", "restart")):
        return RoutedIntent(action="power_action", params={"mode": "restart"})
    if any(w in lower for w in ("hvilemodus", "dvalemodus", "sleep")):
        return RoutedIntent(action="power_action", params={"mode": "sleep"})
    if any(w in lower for w in ("lås skjerm", "lås pc")):
        return RoutedIntent(action="power_action", params={"mode": "lock"})

    # 6. Install app (always Level-2 confirmation)
    if any(w in lower for w in ("installer", "last ned", "jeg vil ha", "få inn")):
        for key, aliases in _INSTALL_ALIASES.items():
            if any(re.search(rf"\b{re.escape(a)}\b", lower) for a in aliases):
                return RoutedIntent(action="install_app", params={"app": key})

    # 7. Printer help
    if any(w in lower for w in ("skriver", "printer", "utskrift")):
        if "innstilling" in lower or "kø" in lower:
            return RoutedIntent(action="printer_help", params={"open_settings": True})
        return RoutedIntent(action="printer_help")

    # 8. Wi-Fi switch or status (only when the user clearly means a Wi-Fi network)
    wifi_ssid = extract_wifi_switch_target(raw)
    if wifi_ssid:
        return RoutedIntent(action="switch_wifi", params={"ssid": wifi_ssid})
    if any(w in lower for w in ("wifi", "wi-fi", "internett", "nettstatus", "er jeg på nett", "nettverk")):
        if "innstilling" in lower:
            return RoutedIntent(action="open_setting", params={"setting": "wifi"})
        return RoutedIntent(action="network_help")

    # 8a. Conservative offline fallback for everyday helper features
    everyday_intent = match_everyday_fallback(raw)
    if everyday_intent is not None:
        return everyday_intent

    # 8b. Explicit audio output listing / switching (strict offline fallback)
    audio_target = extract_audio_output_target(raw)
    if audio_target:
        return RoutedIntent(action="switch_audio_output", params={"target": audio_target})

    # 9. Sound / volume (offline fallback; never trigger on troubleshooting questions)
    if _has_word(lower, ("lyd", "lyden", "volum", "volumet", "demp", "mute")):
        if "innstilling" in lower:
            return RoutedIntent(action="open_setting", params={"setting": "sound"})
        is_sound_problem = any(
            w in lower for w in ("mistet", "mista", "ingen lyd", "borte", "virker ikke", "funker ikke", "fikse", "problem")
        )
        if not is_sound_problem:
            pct = re.search(r"\b(\d{1,3})\s*%?(?!\w)", lower)
            if pct and _has_word(lower, ("sett", "til", "på")):
                return RoutedIntent(action="audio_control", params={"mode": "set", "level": int(pct.group(1))})
            if _has_word(lower, ("demp", "av", "stille", "mute")):
                return RoutedIntent(action="audio_control", params={"mode": "mute"})
            if _has_word(lower, ("opp", "høyere", "mer")):
                return RoutedIntent(action="audio_control", params={"mode": "up"})
            if _has_word(lower, ("ned", "lavere", "mindre")):
                return RoutedIntent(action="audio_control", params={"mode": "down"})

    # 10. File search
    search_match = re.search(r"(?:finn|søk(?:\s+etter)?|hvor\s+er)\s+(?:filen|dokumentet|bildet|pdf-en)?\s*(.+)", lower)
    if search_match and not any(w in lower for w in ("vg", "nrk", "yr", "posten", "nav")):
        q = search_match.group(1).strip(' ?.!«»"')
        # Avoid catching folder requests like "hvor er bildene mine"
        if not any(alias in q for aliases in _FOLDER_ALIASES.values() for alias in aliases):
            return RoutedIntent(action="find_files", params={"query": q})

    # 11. System status / disk space
    if any(w in lower for w in ("status", "lagringsplass", "ledig plass", "hvor mye plass")):
        return RoutedIntent(action="system_status")

    # 12. Windows settings
    for setting_key, aliases in _SETTING_ALIASES.items():
        if any(a in lower for a in aliases):
            return RoutedIntent(action="open_setting", params={"setting": setting_key})

    # 13. Standard folders
    for folder_key, aliases in _FOLDER_ALIASES.items():
        if is_advice_or_program_request(lower):
            break  # Advice/program questions go to the AI, never to a local folder.
        if any(a in lower for a in aliases):
            return RoutedIntent(action="open_folder", params={"folder": folder_key})

    # 14. Known websites
    for site_key, aliases in _SITE_ALIASES.items():
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", lower):
                return RoutedIntent(action="open_url", params={"site": site_key})

    # 15. Launchable apps
    for app_key, aliases in _APP_ALIASES.items():
        if any(re.search(rf"\b{re.escape(a)}\b", lower) for a in aliases):
            return RoutedIntent(action="launch_app", params={"app": app_key})

    # 16. Explicit domain / URL typed by the user
    if urls:
        return RoutedIntent(action="open_url", params={"url": urls[0]})

    if is_direct_question(raw):
        return RoutedIntent(action="reply", params={"question": True}, reply_no=OFFLINE_QUESTION_REPLY_NO)

    return RoutedIntent(
        action="reply",
        reply_no=(
            "Jeg er ikke helt sikker på hva du vil gjøre. Prøv for eksempel:\n"
            "• «Åpne VG» eller «Åpne nettbank»\n"
            "• «Se bildene mine» eller «Finn Strømregning»\n"
            "• «Sjekk skriveren» eller «Hva er status på PC-en?»\n"
            "• «Kjør Morgen» eller bruk Trygghet-fanen for å sjekke svindel."
        ),
    )
