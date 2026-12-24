"""Gemini-first command router with hard local safety guards and offline fallback."""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any

from ai.local_router import (
    asks_for_hidden_photos,
    match_organize_photos,
    RoutedIntent,
    extract_wifi_switch_target,
    is_explain_screen_request,
    is_generic_wifi_target,
    is_turn_on_wifi_request,
    is_wifi_status_request,
    match_site_search,
    route_command_locally,
)
from platform_layer.wifi_match import is_fastest_request
from config.settings import get_gemini_api_key, get_gemini_model, get_logger
from safety.link_inspector import inspect_text_or_link, resolve_safe_official_site
from safety.remote_access_guard import check_remote_access_target


NORWEGIAN_WEEKDAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
NORWEGIAN_MONTHS = (
    "januar", "februar", "mars", "april", "mai", "juni",
    "juli", "august", "september", "oktober", "november", "desember",
)

GEMINI_TEMP_ERROR_REPLY_NO = (
    "Jeg fikk dessverre ikke kontakt med AI-tjenesten akkurat nå (midlertidig feil). "
    "Prøv gjerne igjen om et lite øyeblikk! I mellomtiden kan jeg fortsatt gjøre enkle ting som "
    "«Åpne VG», «Se bildene mine» eller «Søk på Google etter …»."
)

VALID_AUDIO_MODES = ("up", "down", "mute", "set")


def current_local_time_no(now: datetime | None = None) -> str:
    """Current local date/time/zone on the user's PC, e.g. 'mandag 21. desember 2026 kl. 14:50 (UTC+01:00)'."""
    now = (now or datetime.now()).astimezone()
    offset = now.strftime("%z")
    offset_fmt = f"UTC{offset[:3]}:{offset[3:]}" if offset else "lokal tid"
    weekday = NORWEGIAN_WEEKDAYS[now.weekday()]
    month = NORWEGIAN_MONTHS[now.month - 1]
    return f"{weekday} {now.day}. {month} {now.year} kl. {now.strftime('%H:%M')} ({offset_fmt})"


def build_command_system_prompt(now: datetime | None = None) -> str:
    """System prompt for command routing; includes the current local time on every request."""
    return (
        "Du er EnkelPC, en rolig og trygg norsk Windows-assistent for eldre og uerfarne PC-brukere. "
        f"Nåværende lokal tid på brukerens PC: {current_local_time_no(now)}. "
        "Bruk alltid denne eksakte ukedagen og datoen når brukeren spør hvilken dag eller dato det er. "
        "Svar KUN som gyldig JSON med feltene: action, params, reply_no. "
        "Tillatte actions: reply_only, open_url, open_setting, open_folder, launch_app, audio_control, switch_audio_output, "
        "pay_bills, printer_help, network_help, switch_wifi, turn_on_wifi, system_status, find_files, run_routine, "
        "scam_check, remote_access_warning, install_app, power_action, save_preference, "
        "close_hung_app, empty_recycle_bin, cleanup_pc, list_installed_apps, uninstall_app, search_photos, organize_photos, screenshot_for_family. "
        "VIKTIGSTE REGEL: Når brukeren stiller et direkte spørsmål (allmennkunnskap, klokkeslett/dato, "
        "hvordan man gjør noe, feilsøking eller PC-hjelp – f.eks. «hva er klokken i London nå?», "
        "«kan jeg koble til webcam på pc?», «hvordan tar man skjermbilde?», "
        "«jeg mistet lyden i headsettet mitt kan du fikse det?»), bruk ALLTID action reply_only og skriv selve svaret "
        "i reply_no: direkte, varmt og tydelig på enkel norsk, gjerne med korte nummererte steg. "
        "Bruk den lokale tiden over til å regne ut klokkeslett i andre land/tidssoner. "
        "Bruk ALDRI open_url med google bare fordi brukeren stilte et spørsmål. Bruk open_url KUN når brukeren "
        "faktisk vil åpne en nettside eller søke på en nettside (params {\"site\": \"vg\"} eller "
        "{\"url\": \"https://...\"}, eller Google-søk: {\"site\": \"google\", \"query\": \"<søkeord>\"}). "
        "Bruk audio_control KUN når brukeren ber om å justere volumet (params {\"mode\": \"up\"|\"down\"|\"mute\"} "
        "eller {\"mode\": \"set\", \"level\": 0-100}). Bruk ALDRI audio_control når brukeren har mistet lyden, "
        "har lydproblemer eller spør om hjelp til headset/høyttalere – bruk da reply_only med rolig feilsøking "
        "i korte steg (og nevn gjerne at brukeren kan be om å bytte lydenhet eller åpne lydinnstillinger). "
        "Bruk switch_audio_output KUN når brukeren tydelig ber om å bytte lydenhet (f.eks. «kan du bytte til hodetelefonene?», "
        "«bytt lyd til høyttalere», «send lyden til skjermen» -> params {\"target\": \"hodetelefoner\"|\"høyttalere\"|\"skjerm\"|\"<enhetsnavn>\"}) "
        "eller spør hvilke lydenheter som er koblet til (f.eks. «hvilke lydenheter har jeg?» -> params {\"target\": \"list\"}). "
        "Bruk ALDRI switch_audio_output på generelle spørsmål om hodetelefoner, høyttalere eller feilsøking "
        "(f.eks. «hvilke hodetelefoner anbefaler du?», «hvordan kobler jeg til bluetooth-hodetelefoner?», "
        "«jeg mistet lyden i headsettet») – bruk da reply_only. "
        "switch_wifi KUN når brukeren tydelig vil bytte trådløst nettverk (params {\"ssid\": \"...\"}) – aldri for "
        "webcam, skriver, bluetooth eller annet utstyr. "
        "Oppgi nettverksnavnet slik brukeren sa det, med alle ord "
        "(f.eks. «kan du bytte nettverket til telia 5g» -> {\"ssid\": \"telia 5g\"}, «kan du bytte nettverket mitt til Moes» -> {\"ssid\": \"Moes\"}). "
        "Hvis brukeren vil bytte til det raskeste/beste nettverket eller bare «5G-nettet» uten å nevne et navn "
        "(f.eks. «kan du bytte nettverket mitt til det raskeste jeg har», «bytt til 5G-nettet»), bruk switch_wifi med "
        "params {\"ssid\": \"fastest\"} – ikke reply_only. EnkelPC finner selv riktig lagret nettverk og spør alltid om bekreftelse. "
        "Hvis brukeren vil bytte nettverk uten å si hvilket (f.eks. «kan du bytte det for meg» etter prat om Wi-Fi), bruk network_help "
        "slik at brukeren ser de lagrede nettverkene. "
        "Bruk network_help (IKKE open_setting) når brukeren vil sjekke Wi-Fi, internett eller nettverk, vite hvilket nettverk PC-en er på, "
        "eller se hvilke Wi-Fi-nettverk som er lagret (f.eks. «Sjekk Wi-Fi», «hvilket wifi er jeg på», «sjekk internett», "
        "«hvilke wifi-nettverk har jeg»). network_help viser tilkoblet nettverk, signal og lagrede nettverk. "
        "Bruk turn_on_wifi (params {}) når brukeren vil skru på Wi-Fi eller koble til nett/internett igjen uten å nevne et bestemt nettverksnavn "
        "(f.eks. «skru på wifi», «slå på wi-fi», «kan du koble til nett», «koble til wifi», «koble meg til nettet»). "
        "Bruk ALDRI switch_wifi med et generelt ord som «wifi» eller «nettet», og ikke network_help når brukeren ber om å skru på eller koble til. "
        "Bruk open_setting med {\"setting\": \"wifi\"} KUN når brukeren uttrykkelig vil åpne Wi-Fi-/nettverksinnstillingene. "
        "Hvis brukeren vil åpne kalenderen (også oppfølginger som «kan du åpne den?» etter prat om kalender), "
        "velg launch_app med params {\"app\": \"calendar\"} – aldri open_setting for kalender. "
        "Godkjente apper for launch_app (params {\"app\": \"...\"}): calculator, paint, notepad, explorer, "
        "snipping_tool, photos, edge, chrome, firefox, word, excel, outlook, spotify, steam, calendar. "
        "Godkjente innstillinger for open_setting (params {\"setting\": \"...\"}): background, text_size, display, "
        "sound, wifi, bluetooth, printers, updates, storage, apps, privacy, passwords. "
        "Godkjente mapper for open_folder (params {\"folder\": \"...\"}): pictures, documents, downloads, desktop, "
        "music, videos. "
        "Godkjente apper for install_app (params {\"app\": \"...\"}): steam, chrome, firefox, spotify, vlc, zoom, "
        "discord, libreoffice, 7zip, notepadpp. "
        "Godkjente moduser for power_action (params {\"mode\": \"...\"}): shutdown, restart, sleep, lock. "
        "For save_preference: params {\"large_text\": true|false} eller {\"theme\": \"dark\"|\"light\"}. "
        "For find_files: params {\"query\": \"<filnavn eller stikkord>\"}. "
        "For run_routine: params {\"routine_id\": \"<rutine-id>\"}. "
        "For scam_check: params {\"text\": \"<innlimt tekst/lenke eller tom streng>\"}. "
        "Hvis brukeren vil betale regninger/fakturaer, velg pay_bills (åpner nettbanken). "
        "Hvis brukeren vil søke etter noe på Finn.no, Yr, Wikipedia eller NRK, velg open_url med params "
        "{\"site\": \"finn\"|\"yr\"|\"wikipedia\"|\"nrk\", \"query\": \"<søkeord>\"} slik at søket åpnes direkte. "
        "Eksempler: «Jeg vil kikke etter brukt sofa på finn» -> {\"site\": \"finn\", \"query\": \"brukt sofa\"}; "
        "«kan du søke etter brukt sofa på finn.no for meg» -> {\"site\": \"finn\", \"query\": \"brukt sofa\"}; "
        "«søk etter vær i Bergen på yr» -> {\"site\": \"yr\", \"query\": \"Bergen\"}; "
        "«slå opp kong Harald på wikipedia» -> {\"site\": \"wikipedia\", \"query\": \"kong Harald\"}; "
        "«søk etter dagsrevyen på nrk» -> {\"site\": \"nrk\", \"query\": \"dagsrevyen\"}. "
        "Uten søkeord (f.eks. «åpne finn») brukes bare {\"site\": \"finn\"}. "
        "Hvis brukeren vil se/søke etter video på YouTube, velg open_url med params {\"site\": \"youtube\", \"query\": \"<søkeord>\"}; "
        "bruk aldri open_folder videos for YouTube. "
        "Bruk open_folder KUN når brukeren tydelig vil åpne/se sin egen lokale mappe uten dato/årstall (f.eks. «jeg vil se bildene mine», «åpne bilder-mappen», «åpne nedlastinger»). "
        "Bruk search_photos når brukeren vil finne bilder fra et bestemt år, en måned, en årstid eller en periode i Bilder-mappen (viser klikkbare miniatyrbilder i chatten). "
        "Eksempler på search_photos: «finn bildene mine fra 2016» -> {\"year\": 2016}; «bilder fra juli 2016» -> {\"year\": 2016, \"month\": 7}; "
        "«bilder fra sommeren 2016» -> {\"year\": 2016, \"month_from\": 6, \"month_to\": 8}; «bilder fra julen 2022» -> {\"year\": 2022, \"month\": 12}; "
        "«bilder fra 2018 til 2020» -> {\"year_from\": 2018, \"year_to\": 2020}; «vis de 12 neste bildene fra 2016» -> {\"year\": 2016, \"offset\": 12, \"limit\": 12}. "
        "Sett ALDRI «next», «neste», «flere» eller «bilder» i query på search_photos – bruk offset og limit. "
        "Skjulte bilder og videoer hoppes over som standard i search_photos. Sett {\"include_hidden\": true} KUN når brukeren uttrykkelig ber om å vise/ta med skjulte bilder eller videoer "
        "(f.eks. «vis også skjulte bilder fra 2015» -> {\"year\": 2015, \"include_hidden\": true}). Utelat alltid include_hidden ellers. "
        "Bruk organize_photos når brukeren vil kopiere eller flytte bilder (ofte bildene fra forrige bildesøk) inn i en egen mappe inne i Bilder-mappen. "
        "params: mode (\"copy\" som standard; \"move\" KUN når brukeren tydelig sier flytt/flytte), folder_name (navnet på den nye mappen), og eventuelt year, year_from, year_to, month, season, include_hidden (KUN true hvis brukeren uttrykkelig nevner skjulte bilder). "
        "Hvis brukeren sier «dem», «disse» eller «disse bildene» uten årstall, utelat år – da brukes forrige bildesøk automatisk. Si ALDRI at du ikke kan kopiere eller flytte bilder. "
        "Eksempler på organize_photos: «Kan du kopiere dem i en egen mappe for 2015 i bilder?» -> {\"mode\": \"copy\", \"folder_name\": \"2015\"}; "
        "«Flytt bildene fra 2015 til en mappe som heter 2015» -> {\"mode\": \"move\", \"folder_name\": \"2015\", \"year\": 2015}; "
        "«Lag en egen mappe for disse bildene som heter Ferie 2015» -> {\"mode\": \"copy\", \"folder_name\": \"Ferie 2015\"}. "
        "organize_photos kopierer som standard (originalene blir liggende), flytter bare når brukeren ber om det, sletter aldri noe og overskriver aldri filer, og spør alltid brukeren om bekreftelse først. "
        "Spør brukeren etter et program, en app, en nettside, et gratis nettverktøy, tips eller hvordan man gjør noe "
        "(f.eks. «jeg trenger et program som kan redigere bilder og er gratis på nett»), bruk ALDRI open_folder – "
        "bruk reply_only og anbefal trygge, kjente alternativer. "
        "OPPFØLGINGER OG PRONOMEN: Hvis det finnes tidligere meldinger i samtalen, tolk korte oppfølginger "
        "(f.eks. «hvor plugger jeg det inn?», «kan du åpne den», «åpne den», «installer den») ut fra samtalen. "
        "Hvis EnkelPC nettopp nevnte en nettside (f.eks. pixlr.com) og brukeren skriver «kan du åpne den», "
        "velg open_url med params {\"url\": \"https://pixlr.com\"}. "
        "Bruk close_hung_app KUN når brukeren vil se hvilke programmer som kjører/har hengt seg eller lukke et program (params {\"target\": \"list\"} eller {\"target\": \"<programnavn>\"}). Bruk ALDRI close_hung_app på generelle spørsmål om programmer eller hvordan man avslutter ting – bruk da reply_only. "
        "Bruk list_installed_apps når brukeren vil se hvilke programmer som er installert (f.eks. «vis installerte programmer», «hvilke programmer har jeg») – params {\"offset\": 0, \"limit\": 20}. Parametere: offset (antall å hoppe over, standard 0), limit (antall å vise, 1–100, standard 20), query (KUN et ekte programnavn/utgiver, f.eks. \"steam\"). "
        "Bla videre med offset/limit: «vis de 20 neste», «neste 20» eller «kan jeg se de 20 neste» etter første side -> {\"offset\": 20, \"limit\": 20}; neste gang offset 40 osv. «hva er de 55 til?» -> {\"offset\": 20, \"limit\": 60}. «vis alle programmer» -> {\"offset\": 0, \"limit\": 100}. "
        "Sett ALDRI \"next_20\", \"page2\", \"all\", \"alle\" eller \"neste\" i query – bruk offset og limit i stedet. Påstå ALDRI at programmer uten oppgitt størrelse er små; mange store spill oppgir ikke størrelsen sin til Windows («størrelse ukjent»). "
        "Bruk uninstall_app (params {\"app_name\": \"<programnavn>\"}) KUN når brukeren tydelig ber om å avinstallere/fjerne et bestemt program; EnkelPC viser alltid en bekreftelse og åpner programmets egen avinstallering. "
        "Når brukeren spør «hva er <program>?», forklar kort på enkel norsk hva programmet gjør og om det trengs (bruk action none). Anbefal ALDRI å fjerne drivere, Windows-komponenter, kjøretidsbiblioteker (som Visual C++ eller .NET) eller sikkerhetsprogrammer. "
        "Bruk cleanup_pc (params {}) når brukeren vil rydde PC-en, rydde/frigjøre plass, slette søppelfiler eller midlertidige filer (f.eks. «rydd pc-en min», «rydd plass», «slett søppelfiler», «frigjør plass»). cleanup_pc sletter aldri dokumenter, bilder, programmer eller cookies, og viser alltid en bekreftelse først. "
        "Bruk empty_recycle_bin KUN når brukeren tydelig ber om å tømme eller slette papirkurven (params {}). Bruk ALDRI empty_recycle_bin på generelle spørsmål om papirkurven eller hvordan man gjenoppretter slettede filer. "
        "Bruk screenshot_for_family KUN når brukeren ber om å ta eller lagre et skjermbilde (f.eks. til familie, sønn, e-post eller utklippstavle) – params {}. Bruk ALDRI screenshot_for_family når brukeren spør «hvordan tar man skjermbilde?» – bruk da reply_only. "
        "Når brukeren vil se lagrede passord, brukernavn eller innlogginger (f.eks. «vis lagrede passord», «hvor finner jeg passordene mine?», «hvilket brukernavn har jeg på Netflix?»), bruk reply_only og forklar enkelt: Edge: tre prikker (…) → Innstillinger → Passord og autofyll → Passord; Chrome: tre prikker (⋮) → Passord og autofyll → Google Passordbehandling; Firefox: meny (☰) → Passord. "
        "VIKTIG: EnkelPC lagrer ALDRI passord, PIN-koder eller BankID-koder selv. Hvis brukeren skriver eller limer inn et passord i chatten, bruk reply_only og forklar rolig at passord aldri skal deles i chatten, og at nettleserens egen passordliste er det trygge stedet. "
        "Hvis brukeren nevner AnyDesk, TeamViewer, QuickSupport eller fjernstyring, velg alltid remote_access_warning."
    )


MAX_HISTORY_MESSAGES = 8
MAX_HISTORY_CHARS = 700


def format_conversation_history(history: list[dict[str, str]] | None, max_messages: int = MAX_HISTORY_MESSAGES) -> str:
    """Render recent turns as plain Norwegian text for the Gemini prompt ('' when empty)."""
    lines: list[str] = []
    for turn in (history or [])[-max_messages:]:
        if not isinstance(turn, dict):
            continue
        text = " ".join(str(turn.get("text") or "").split())
        if not text:
            continue
        if len(text) > MAX_HISTORY_CHARS:
            text = text[: MAX_HISTORY_CHARS - 1].rstrip() + "…"
        who = "Bruker" if turn.get("role") == "user" else "EnkelPC"
        lines.append(f"{who}: {text}")
    if not lines:
        return ""
    return (
        "Tidligere i denne samtalen (bruk dette som sammenheng for oppfølgingsspørsmål):\n"
        + "\n".join(lines)
    )


def format_routines_for_prompt(routines: list[dict[str, Any]] | None) -> str:
    """Render available named routines for the Gemini prompt ('' when empty)."""
    items: list[str] = []
    for r in routines or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "").strip()
        name = str(r.get("name") or "").strip()
        if rid and name:
            items.append(f"{name} (id: {rid})")
    if not items:
        return ""
    return "Tilgjengelige rutiner for run_routine: " + ", ".join(items)


def build_command_user_text(
    user_text: str,
    history: list[dict[str, str]] | None = None,
    now: datetime | None = None,
    routines: list[dict[str, Any]] | None = None,
) -> str:
    """Full routing prompt: system rules, optional routines and recent history, then the new user message."""
    parts = [build_command_system_prompt(now)]
    routines_str = format_routines_for_prompt(routines)
    if routines_str:
        parts.append(routines_str)
    hist = format_conversation_history(history)
    if hist:
        parts.append(hist)
    parts.append(f"Bruker (ny melding): {user_text}" if hist else f"Bruker: {user_text}")
    return "\n\n".join(parts)


def parse_gemini_json(raw_text: str) -> dict[str, Any] | None:
    """Parse a JSON object from Gemini output, tolerating markdown fences or stray text."""
    text = str(raw_text or "").strip()
    if not text:
        return None
    fenced = re.sub(r"^\x60{3}(?:json)?\s*", "", text, flags=re.IGNORECASE)
    fenced = re.sub(r"\s*\x60{3}$", "", fenced).strip()
    for candidate in (fenced, text):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    start = fenced.find("{")
    end = fenced.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(fenced[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


_WIFI_SETTING_WORDS = ("innstilling",)


def _guard_wifi_and_site_search(action: str, params: dict[str, Any], user_text: str) -> tuple[str, dict[str, Any]]:
    """Correct Gemini misroutes seen in real use (Wi-Fi status/switching and site searches).

    Only uses the user's own words via the offline router; never weakens safety guards.
    """
    text = str(user_text or "")
    lower = text.lower()

    # 1. Site search on Finn/Yr/Wikipedia/NRK: make sure site + query are passed
    site_search = match_site_search(text)
    if site_search is not None and site_search.params.get("query"):
        site = str(params.get("site") or "").strip().lower()
        url = str(params.get("url") or "").strip().lower()
        wanted = site_search.params["site"]
        same_site = site in (wanted, f"{wanted}.no", f"{wanted}.org") or (
            action == "open_url" and bool(url) and wanted in url
        )
        if action in ("reply", "reply_only") or (action == "open_url" and (same_site or not (site or url))):
            merged = dict(site_search.params)
            gem_query = str(params.get("query") or "").strip() if action == "open_url" else ""
            if gem_query and same_site:
                merged["query"] = gem_query
            return "open_url", merged

    # 2. Explicit Wi-Fi switch request: never let it become open_setting / reply
    wifi_target = extract_wifi_switch_target(text)
    if wifi_target and action in ("reply", "reply_only", "open_setting", "network_help", "switch_wifi", "system_status"):
        gem_ssid = str(params.get("ssid") or params.get("network") or "").strip() if action == "switch_wifi" else ""
        chosen = wifi_target
        if gem_ssid:
            # Prefer whichever captured more of the spoken name (Gemini may truncate "telia 5g" to "telia")
            if is_fastest_request(gem_ssid) and not is_fastest_request(wifi_target):
                chosen = gem_ssid
            elif len(gem_ssid) > len(wifi_target) and gem_ssid.lower() in lower:
                chosen = gem_ssid
        if is_fastest_request(chosen):
            chosen = "fastest"
        return "switch_wifi", {"ssid": chosen}

    # 2b. Follow-up "kan du bytte det for meg" without a target: show status + saved networks
    if action in ("open_setting", "reply", "reply_only") and re.search(
        r"\b(?:bytt|bytte)\s+(?:det|nettverket|nettverk|wifi|wi-fi)\b", lower
    ) and not extract_wifi_switch_target(text):
        if action != "open_setting" or str(params.get("setting") or "").strip().lower() in ("wifi", "network", "internet", ""):
            return "network_help", {}

    # 3. Wi-Fi / internet status check: report status instead of opening Windows settings
    if action == "open_setting" and str(params.get("setting") or "").strip().lower() in ("wifi", "network", "internet"):
        if not any(w in lower for w in _WIFI_SETTING_WORDS) and is_wifi_status_request(text):
            return "network_help", {}
    if action in ("reply", "reply_only") and lower.strip(" ?.!") in (
        "sjekk wi-fi", "sjekk wifi", "sjekk internett", "sjekk nettverk", "sjekk nettverket",
    ):
        return "network_help", {}
    return action, params



def _guard_organize_photos(action: str, params: dict[str, Any], user_text: str) -> tuple[str, dict[str, Any]]:
    """Route clear copy/move-photos-to-folder requests to organize_photos, even if Gemini replied otherwise."""
    local = match_organize_photos(user_text)
    if local is None:
        if action == "organize_photos":
            cleaned = dict(params)
            mode = str(cleaned.get("mode") or "copy").strip().lower()
            # Only move when the user explicitly said so
            if mode in ("move", "flytt", "flytte") and re.search('\\b(?:flytt|flytte|flytter)\\b', (user_text or "").lower()):
                cleaned["mode"] = "move"
            else:
                cleaned["mode"] = "copy"
            return action, cleaned
        return action, params
    merged = dict(local.params)
    if action == "organize_photos":
        # Keep a folder name Gemini extracted if the local rules found none
        gem_folder = str(params.get("folder_name") or params.get("folder") or "").strip()
        if "folder_name" not in merged and gem_folder:
            merged["folder_name"] = gem_folder
        # Keep filters Gemini found only when the sentence is not a pronoun follow-up
        if not merged.get("use_last_search"):
            for key in ("year", "year_from", "year_to", "month", "month_from", "month_to", "season"):
                if key not in merged and params.get(key) not in (None, ""):
                    merged[key] = params[key]
    return "organize_photos", merged

def _guard_turn_on_wifi(action: str, params: dict[str, Any], user_text: str) -> tuple[str, dict[str, Any]]:
    """Override Gemini misroutes when the user clearly asked to turn Wi-Fi / internet back on."""
    text = str(user_text or "")
    if not is_turn_on_wifi_request(text):
        return action, params
    if action in ("turn_on_wifi", "network_help", "reply", "reply_only", "system_status"):
        return "turn_on_wifi", {}
    if action == "switch_wifi":
        ssid = str(params.get("ssid") or params.get("network") or "").strip()
        if not ssid or is_generic_wifi_target(ssid):
            return "turn_on_wifi", {}
    if action == "open_setting" and str(params.get("setting") or "").strip().lower() in ("wifi", "network", "internet", ""):
        if not any(w in text.lower() for w in _WIFI_SETTING_WORDS):
            return "turn_on_wifi", {}
    return action, params


def _guard_hidden_photos(action: str, params: dict[str, Any], user_text: str) -> tuple[str, dict[str, Any]]:
    """Hidden photos are skipped by default unless the user explicitly mentions 'skjult'."""
    lower = " ".join(str(user_text or "").lower().split())
    mentions_hidden = "skjult" in lower
    cleaned = dict(params)

    if action in ("search_photos", "organize_photos"):
        if not mentions_hidden:
            cleaned.pop("include_hidden", None)
        elif asks_for_hidden_photos(user_text) and cleaned.get("include_hidden") is not False:
            cleaned["include_hidden"] = True
        return action, cleaned

    if asks_for_hidden_photos(user_text) and action in ("open_folder", "find_files"):
        if action == "open_folder" and str(cleaned.get("folder") or "").strip().lower() != "pictures":
            return action, cleaned
        if not re.search(r"\b(?:kopier|kopiere|flytt|flytte|slett|slette|skjul)\b", lower):
            return "search_photos", {"include_hidden": True}
    return action, cleaned


def normalize_gemini_intent(parsed: Any, user_text: str, local: RoutedIntent) -> RoutedIntent:
    """Map Gemini JSON to a safe RoutedIntent; guard against invalid audio_control or bare Google opens."""
    if not isinstance(parsed, dict):
        return local
    action = str(parsed.get("action") or "reply").strip()
    params = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
    reply_no = str(parsed.get("reply_no") or "").strip()
    action, params = _guard_turn_on_wifi(action, dict(params), user_text)
    action, params = _guard_wifi_and_site_search(action, params, user_text)
    action, params = _guard_organize_photos(action, params, user_text)
    action, params = _guard_hidden_photos(action, params, user_text)
    if action in ("reply_only", "reply"):
        return RoutedIntent(action="reply", params={}, reply_no=reply_no or local.reply_no, source="gemini")
    if action == "open_url":
        site = str(params.get("site") or "").strip().lower()
        url = str(params.get("url") or "").strip().lower().rstrip("/")
        bare_google = (site == "google" and not params.get("query")) or url in (
            "https://www.google.com", "http://www.google.com", "https://google.com", "www.google.com", "google.com",
        )
        if bare_google and "google" not in (user_text or "").lower():
            return RoutedIntent(action="reply", params={}, reply_no=reply_no or local.reply_no, source="gemini")
    if action == "audio_control":
        mode = str(params.get("mode") or "").strip().lower()
        if mode not in VALID_AUDIO_MODES:
            fallback_reply = reply_no or (
                "Jeg ble litt usikker på hvordan du vil endre lyden. "
                "Skriv for eksempel «skru opp lyden», «skru ned lyden», «demp lyden» eller «åpne lydinnstillinger»."
            )
            return RoutedIntent(action="reply", params={}, reply_no=fallback_reply, source="gemini")
        if mode == "set":
            try:
                int(params.get("level"))  # type: ignore[arg-type]
            except (TypeError, ValueError):
                fallback_reply = reply_no or (
                    "Si gjerne hvilket lydnivå du ønsker, for eksempel «sett lyden til 50 %»."
                )
                return RoutedIntent(action="reply", params={}, reply_no=fallback_reply, source="gemini")
    return RoutedIntent(action=action, params=params, reply_no=reply_no, source="gemini")


class GeminiProvider:
    """Gemini-first command router with retry backoff, hard local safety guards, and offline fallback."""

    RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0)

    def __init__(self) -> None:
        self._logger = get_logger()

    @property
    def is_configured(self) -> bool:
        return bool(get_gemini_api_key())

    def _post_gemini(self, payload: dict[str, Any], timeout: int = 20) -> dict[str, Any] | None:
        api_key = get_gemini_api_key()
        if not api_key:
            return None
        model = get_gemini_model()
        # Send the key in a header, not in the URL query, so errors/URLs never contain it.
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        auth_headers = {"x-goog-api-key": api_key}
        body = json.dumps(payload).encode("utf-8")

        max_attempts = len(self.RETRY_DELAYS) + 1
        for attempt in range(max_attempts):
            retryable = True
            try:
                try:
                    import requests  # type: ignore[import-not-found]

                    resp = requests.post(url, json=payload, headers=auth_headers, timeout=timeout)
                    if resp.status_code == 200:
                        return resp.json()
                    self._logger.warning("Gemini HTTP %s (attempt %d)", resp.status_code, attempt + 1)
                    retryable = resp.status_code in (429, 500, 502, 503, 504)
                except ImportError:
                    req = urllib.request.Request(
                        url,
                        data=body,
                        headers={"Content-Type": "application/json", **auth_headers},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=timeout) as response:
                        return json.loads(response.read().decode("utf-8"))
            except (urllib.error.URLError, OSError, ValueError, Exception) as exc:
                from config.redaction import redact_secrets

                self._logger.warning("Gemini request error (attempt %d): %s: %s", attempt + 1, type(exc).__name__,
                                     redact_secrets(str(exc)))

            if not retryable or attempt >= len(self.RETRY_DELAYS):
                break
            delay = self.RETRY_DELAYS[attempt]
            if delay > 0:
                time.sleep(delay)
        return None

    @staticmethod
    def _extract_text(response_json: dict[str, Any] | None) -> str:
        if not isinstance(response_json, dict):
            return ""
        candidates = response_json.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()

    def route_command(
        self,
        user_text: str,
        routines: list[dict[str, Any]] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> RoutedIntent:
        """Route user command with hard safety guards first, then Gemini primary, then local fallback.

        history holds recent turns ({"role": "user" | "assistant", "text": ...}) for follow-up questions.
        """
        raw = str(user_text or "").strip()
        if not raw:
            return RoutedIntent(action="reply", reply_no="Skriv hva du vil gjøre, så hjelper jeg deg.", source="local")

        # Mandatory pre-AI guards: remote-access scam trap and local screen-explain trigger
        if check_remote_access_target(raw).blocked:
            return RoutedIntent(action="remote_access_warning", source="local")
        if is_explain_screen_request(raw):
            return RoutedIntent(action="explain_screen", source="local")

        # Genuine offline mode when no API key is configured
        if not self.is_configured:
            return route_command_locally(raw, routines=routines)

        # Primary path: Gemini interprets the full sentence with conversation history
        payload = {
            "contents": [
                {"role": "user", "parts": [{"text": build_command_user_text(raw, history=history, routines=routines)}]}
            ],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }
        raw_text = self._extract_text(self._post_gemini(payload))
        parsed = parse_gemini_json(raw_text)
        temp_error_fallback = RoutedIntent(
            action="reply",
            reply_no=GEMINI_TEMP_ERROR_REPLY_NO,
            source="gemini_fallback",
        )
        if parsed is not None:
            return normalize_gemini_intent(parsed, raw, temp_error_fallback)

        # Transient Gemini failure: fall back to local_router for clear offline actions,
        # but never show the misleading "no API key" message when Gemini IS configured.
        local = route_command_locally(raw, routines=routines)
        if local.action != "reply":
            return local
        return temp_error_fallback

    def analyze_screenshot(
        self,
        png_bytes: bytes,
        mode: str = "explain",
        catalog: dict[str, Any] | None = None,
        user_prefs: dict[str, Any] | None = None,
    ) -> tuple[str, tuple[str, str] | None]:
        """Analyze a user-approved screenshot for plain explanation/translation or scam check."""
        if not self.is_configured:
            if mode == "scam":
                return (
                    "EnkelPC kjører i lokal modus (uten Gemini API-nøkkel), så jeg kan ikke lese bilder med AI ennå. "
                    "Lim heller inn teksten eller lenken fra e-posten i feltet nedenfor, så sjekker jeg den 100 % lokalt med én gang!",
                    None,
                )
            return (
                "EnkelPC kjører i lokal modus (uten Gemini API-nøkkel). "
                "Legg inn AI-nøkkelen under Innstillinger → «AI-nøkkel og feilrapport» for å få AI-forklaring og oversettelse av skjermbilder.",
                None,
            )

        b64 = base64.b64encode(png_bytes).decode("ascii")
        if mode == "scam":
            prompt = (
                "Du er EnkelPC som hjelper norske brukere å unngå svindel. "
                "Se på skjermbildet og svar KUN som JSON med feltene: "
                "verdict_no (tydelig norsk forklaring: hvem meldingen/e-posten ser ut til å være fra, hva den handler om, "
                "og hvorfor den ser mistenkelig, usikker eller uten klare tegn på svindel ut; lov ALDRI at noe er 100 % trygt), "
                "official_site_key (kun én av: posten, postnord, skatteetaten, nav, helsenorge, altinn, bankid, politiet, "
                "vipps, telenor, telia, sparebank1, dnb, nordea, sbanken, danskebank, bank – eller tom streng. "
                "VIKTIG: Vurder KUN selve avsenderen av e-posten/meldingen, ALDRI e-postprogrammet som Outlook eller Gmail!)."
            )
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": "image/png", "data": b64}},
                        ],
                    }
                ],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            }
            raw_text = self._extract_text(self._post_gemini(payload, timeout=30))
            if not raw_text:
                return ("Klarte ikke å kontakte AI-tjenesten akkurat nå. Prøv igjen om litt, eller lim inn teksten for lokal sjekk.", None)
            parsed = parse_gemini_json(raw_text)
            if parsed is not None:
                verdict = str(parsed.get("verdict_no") or "").strip()
                site_key = str(parsed.get("official_site_key") or "").strip().lower()
                official = resolve_safe_official_site(site_key, catalog=catalog, user_prefs=user_prefs)
                return (verdict or "Jeg fikk ikke et tydelig svar fra AI-en. Ikke klikk på lenker hvis du er usikker.", official)
            return (raw_text, None)

        prompt = (
            "Du er EnkelPC. Forklar kort, rolig og på enkelt norsk hva som vises på skjermen. "
            "VIKTIG: Den aller første linjen i svaret ditt skal være NØYAKTIG én av disse: "
            "'RISIKO: SVINDEL' (skjermen viser sannsynlig svindel, phishing, kjendissvindel, falskt virusvarsel "
            "eller forsøk på fjernstyring), "
            "'RISIKO: MISTENKELIG' (noe virker tvilsomt eller ber uventet om betaling, innlogging eller personopplysninger), "
            "eller 'RISIKO: NORMAL' (vanlig vindu, artikkel, innstillinger osv.). "
            "Ved SVINDEL eller MISTENKELIG: start rett etter denne linjen med hva brukeren IKKE skal gjøre "
            "(ikke klikk, ikke oppgi BankID, passord, kortinfo eller personopplysninger) og hva som er trygt "
            "(for eksempel lukke fanen eller annonsen), FØR du beskriver detaljene. "
            "Ved NORMAL: lov aldri at noe er 100 % trygt. "
            "Si hvilket program eller vindu som er åpent og hva en eventuell melding betyr. "
            "Hvis det står engelsk tekst eller feilmeldinger, oversett dem til enkelt norsk. "
            "Avslutt med hva brukeren trygt kan klikke på eller gjøre nå."
        )
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": "image/png", "data": b64}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.2},
        }
        text = self._extract_text(self._post_gemini(payload, timeout=30))
        if not text:
            return ("Klarte ikke å kontakte AI-tjenesten akkurat nå. Prøv igjen om litt.", None)
        return (text, None)

    def explain_file_excerpt(self, file_name: str, excerpt: str) -> str:
        """Explain a user-approved file excerpt (max 10,000 chars) in plain Norwegian."""
        if not self.is_configured:
            return ""
        prompt = (
            f"Du er EnkelPC. Forklar innholdet i filen «{file_name}» på enkelt, rolig norsk. "
            "Oppsummer det viktigste (beløp, frister, datoer, hvem det er fra, og om brukeren bør gjøre noe). "
            "Hold det oversiktlig med korte punkter.\n\n"
            f"Utdrag:\n{excerpt[:10000]}"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        return self._extract_text(self._post_gemini(payload, timeout=30))

    def enhance_scam_text_check(
        self,
        pasted_text: str,
        catalog: dict[str, Any] | None = None,
        user_prefs: dict[str, Any] | None = None,
    ) -> tuple[str, tuple[str, str] | None]:
        """Run local static check first, and optionally enrich explanation with Gemini."""
        report = inspect_text_or_link(pasted_text, catalog=catalog, user_prefs=user_prefs)
        official = (
            resolve_safe_official_site(report.suspected_official_site, catalog=catalog, user_prefs=user_prefs)
            if report.suspected_official_site
            else None
        )
        if not self.is_configured:
            return report.summary_no, official

        prompt = (
            "Du er EnkelPC. En norsk bruker vil vite om denne meldingen/lenken er svindel. "
            f"Lokal sikkerhetssjekk fant risikonivå '{report.risk_level}' og funn: {report.findings}. "
            "Gi en kort, varm og tydelig norsk vurdering (2–4 setninger). Lov aldri at noe er 100 % trygt.\n\n"
            f"Melding:\n{pasted_text[:3000]}"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1},
        }
        ai_text = self._extract_text(self._post_gemini(payload, timeout=20))
        return (ai_text or report.summary_no), official
