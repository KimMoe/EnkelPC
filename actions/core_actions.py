"""Allowlisted Level-1 and Level-2 actions for EnkelPC."""

from __future__ import annotations

import sys
import time

from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

from actions.base import ActionContext, ActionResult, BaseAction
from platform_layer.base import BROWSER_PASSWORDS_GUIDE_NO, AudioOutputDevice
from platform_layer.wifi_select import choose_best_saved_network, fallback_saved_profiles
from platform_layer.wifi_match import (
    MATCH_ALREADY,
    MATCH_AMBIGUOUS,
    MATCH_EMPTY,
    MATCH_NOT_FOUND,
    format_profile_list,
    is_24ghz_request,
    is_fastest_request,
    resolve_wifi_request,
)
from config.settings import save_user_prefs
from safety.link_inspector import inspect_text_or_link, resolve_safe_official_site
from safety.remote_access_guard import REMOTE_ACCESS_WARNING_TEXT, check_remote_access_target


def _resolve_website_entry(site_key: str, ctx: ActionContext) -> tuple[str, str] | None:
    key = site_key.strip().lower()
    if key == "bank":
        key = str(ctx.user_prefs.get("bank") or "sparebank1").strip().lower()
    elif key == "email":
        key = str(ctx.user_prefs.get("email") or "outlook_web").strip().lower()

    websites = ctx.catalog.get("websites") or {}
    entry = websites.get(key)
    if isinstance(entry, dict) and entry.get("url"):
        return str(entry.get("label") or key.title()), str(entry["url"])
    return None


YOUTUBE_SEARCH_URL = "https://www.youtube.com/results?search_query="
GOOGLE_SEARCH_URL = "https://www.google.com/search?q="

# Allowlisted site search URL templates (verified live 2026-12-23) and Norwegian site labels.
# site key -> (search URL prefix, label)
SITE_SEARCH_URLS: dict[str, tuple[str, str]] = {
    "youtube": (YOUTUBE_SEARCH_URL, "YouTube"),
    "google": (GOOGLE_SEARCH_URL, "Google"),
    "finn": ("https://www.finn.no/recommerce/forsale/search?q=", "Finn.no"),
    "yr": ("https://www.yr.no/nb/s%C3%B8k?q=", "Yr"),
    "wikipedia": ("https://no.wikipedia.org/w/index.php?search=", "Wikipedia"),
    "nrk": ("https://www.nrk.no/sok/?q=", "NRK"),
}
_SITE_SEARCH_ALIASES: dict[str, str] = {
    "finn.no": "finn",
    "yr.no": "yr",
    "wikipedia.org": "wikipedia",
    "no.wikipedia.org": "wikipedia",
    "nrk.no": "nrk",
}



def is_uri_scheme_registered(scheme: str) -> bool | None:
    """Read-only check whether a URI scheme is registered on Windows (None when not on Windows)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme):
            return True
    except OSError:
        return False


def preferred_web_calendar_key(user_prefs: dict[str, Any]) -> str:
    """Pick the web calendar matching the user's preferred e-mail service."""
    email = str(user_prefs.get("email") or "").strip().lower()
    return "google_calendar" if email == "gmail" else "outlook_calendar"


def open_calendar(ctx: ActionContext) -> ActionResult:
    """Open the Windows Calendar (outlookcal:) and fall back to the preferred web calendar."""
    entry = (ctx.catalog.get("launchable_apps") or {}).get("calendar") or {}
    target = str(entry.get("target") or "outlookcal:")
    registered = is_uri_scheme_registered(target.rstrip(":"))
    if registered is not False:
        outcome = ctx.backend.launch_app(target, label="Kalender")
        if outcome.ok:
            return ActionResult(ok=True, message_no="Jeg åpnet Kalender-appen på PC-en din.")
    site_key = preferred_web_calendar_key(ctx.user_prefs)
    site = (ctx.catalog.get("websites") or {}).get(site_key) or {}
    url = str(site.get("url") or "https://outlook.live.com/calendar/")
    label = str(site.get("label") or "Outlook Kalender")
    outcome = ctx.backend.open_url(url)
    if not outcome.ok:
        return ActionResult(ok=False, message_no=f"Jeg klarte ikke å åpne kalenderen: {outcome.message_no}")
    return ActionResult(
        ok=True,
        message_no=f"Kalender-appen var ikke tilgjengelig, så jeg åpnet {label} ({url}) i nettleseren din.",
    )

class PayBillsAction(BaseAction):
    """Open the user's preferred online bank so they can pay bills safely there (Level 1)."""

    name = "pay_bills"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        bank_key = str(ctx.user_prefs.get("bank") or "").strip().lower()
        entry = (ctx.catalog.get("websites") or {}).get(bank_key) if bank_key else None
        if not isinstance(entry, dict) or not entry.get("url") or entry.get("category") != "bank":
            return ActionResult(
                ok=True,
                message_no=(
                    "Regninger betaler du tryggest i nettbanken din. Hvilken bank bruker du? "
                    "Skriv for eksempel «SpareBank 1», «DNB», «Nordea», «Sbanken» eller «Danske Bank», "
                    "så åpner jeg den – eller velg banken din under Innstillinger."
                ),
            )
        label = str(entry.get("label") or bank_key.title())
        url = str(entry["url"])
        outcome = ctx.backend.open_url(url)
        if not outcome.ok:
            return ActionResult(ok=False, message_no=outcome.message_no)
        return ActionResult(
            ok=True,
            message_no=(
                f"Jeg åpnet nettbanken din ({label}) så du kan betale regningen trygt der. "
                "Logg inn med BankID, og velg «Betal» eller «Regninger». Sjekk alltid beløp og kontonummer før du godkjenner."
            ),
        )


class OpenUrlAction(BaseAction):
    """Open an allowlisted or safe external website (NEVER remote-access domains)."""

    name = "open_url"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        site = str(params.get("site") or "").strip()
        raw_url = str(params.get("url") or "").strip()

        # 1. Remote-access guard FIRST on both site key and raw URL
        for candidate in (site, raw_url):
            if candidate:
                guard = check_remote_access_target(candidate)
                if guard.blocked:
                    return ActionResult(ok=False, message_no=guard.warning_no, is_warning=True)

        # 2a. Site searches on allowlisted hosts (query is URL-encoded, never executed as a command)
        query = str(params.get("query") or "").strip()
        site_key = site.lower()
        site_key = _SITE_SEARCH_ALIASES.get(site_key, site_key)
        if query and site_key in SITE_SEARCH_URLS:
            prefix, label = SITE_SEARCH_URLS[site_key]
            url = prefix + quote_plus(query[:200])
            outcome = ctx.backend.open_url(url)
            return ActionResult(
                ok=outcome.ok,
                message_no=f"Jeg søkte etter «{query}» på {label} i nettleseren din." if outcome.ok else outcome.message_no,
            )

        # 2. Known allowlisted site key
        if site:
            resolved = _resolve_website_entry(site, ctx)
            if resolved:
                label, url = resolved
                outcome = ctx.backend.open_url(url)
                return ActionResult(
                    ok=outcome.ok,
                    message_no=f"Jeg åpnet {label} ({url}) i nettleseren din." if outcome.ok else outcome.message_no,
                )

        # 3. Direct URL outside allowlist (NO live HEAD/GET probing; static check only!)
        target = raw_url or site
        if not target:
            return ActionResult(ok=False, message_no="Jeg vet ikke hvilken nettside du vil åpne.")

        if "://" not in target:
            target = "https://" + target

        parsed = urlparse(target)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or "." not in parsed.hostname:
            return ActionResult(
                ok=False,
                message_no=f"«{raw_url or site}» ser ikke ut som en gyldig nettadresse.",
            )

        # Check static scam heuristics before opening unknown URLs
        report = inspect_text_or_link(target, catalog=ctx.catalog, user_prefs=ctx.user_prefs)
        if report.risk_level == "high":
            official = (
                resolve_safe_official_site(report.suspected_official_site, ctx.catalog, ctx.user_prefs)
                if report.suspected_official_site
                else None
            )
            return ActionResult(
                ok=False,
                message_no="Jeg åpnet ikke denne lenken fordi den ser ut som mulig svindel:\n• "
                + "\n• ".join(report.findings),
                official_site=official,
                is_warning=True,
            )

        # Check if hostname already matches a known allowlisted site
        host = parsed.hostname.lower().removeprefix("www.")
        for key, entry in (ctx.catalog.get("websites") or {}).items():
            if isinstance(entry, dict):
                known_host = (urlparse(str(entry.get("url", ""))).hostname or "").lower().removeprefix("www.")
                if host == known_host:
                    has_path = bool(parsed.path.strip("/") or parsed.query)
                    open_target = target if (has_path and parsed.scheme == "https") else str(entry["url"])
                    outcome = ctx.backend.open_url(open_target)
                    label = str(entry.get("label") or key.title())
                    return ActionResult(
                        ok=outcome.ok,
                        message_no=f"Jeg åpnet {label} ({open_target}) i nettleseren din."
                        if outcome.ok
                        else outcome.message_no,
                    )

        outcome = ctx.backend.open_url(target)
        if not outcome.ok:
            return ActionResult(ok=False, message_no=outcome.message_no)
        return ActionResult(
            ok=True,
            message_no=(
                f"Jeg åpnet {parsed.hostname} i nettleseren din. "
                "Denne siden ligger ikke på den faste, godkjente listen min, "
                "så sjekk at adressen ser riktig ut før du logger inn eller betaler."
            ),
        )


class OpenSettingAction(BaseAction):
    """Open an allowlisted Windows ms-settings: URI."""

    name = "open_setting"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        key = str(params.get("setting") or "").strip().lower()
        if key == "passwords":
            return ActionResult(ok=True, message_no=BROWSER_PASSWORDS_GUIDE_NO)
        settings_map = ctx.catalog.get("settings") or {}
        entry = settings_map.get(key)
        if not isinstance(entry, dict):
            return ActionResult(ok=False, message_no="Jeg fant ikke den Windows-innstillingen i listen min.")
        outcome = ctx.backend.open_setting(str(entry["uri"]), str(entry.get("label") or key))
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


class OpenFolderAction(BaseAction):
    """Open a standard user folder resolved via Windows Known Folders."""

    name = "open_folder"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        folder_key = str(params.get("folder") or "").strip().lower()
        folders_map = ctx.catalog.get("folders") or {}
        if folder_key not in folders_map:
            return ActionResult(ok=False, message_no="Jeg kan åpne Bilder, Dokumenter, Nedlastinger, Skrivebord, Musikk og Videoer.")
        label = str(folders_map[folder_key].get("label") or folder_key)
        path = ctx.backend.get_known_folder(folder_key)
        outcome = ctx.backend.open_folder(path, label=label)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


class LaunchAppAction(BaseAction):
    """Launch an allowlisted app, strictly blocking remote-control software."""

    name = "launch_app"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        app_key = str(params.get("app") or "").strip().lower()
        guard = check_remote_access_target(app_key)
        if guard.blocked:
            return ActionResult(ok=False, message_no=guard.warning_no, is_warning=True)

        if app_key in ("calendar", "kalender", "kalenderen"):
            return open_calendar(ctx)

        apps_map = ctx.catalog.get("launchable_apps") or {}
        entry = apps_map.get(app_key)
        if not isinstance(entry, dict):
            return ActionResult(
                ok=False,
                message_no=f"Jeg fant ikke «{app_key}» blant de godkjente programmene jeg kan åpne.",
            )
        target = str(entry["target"])
        label = str(entry.get("label") or app_key)
        if check_remote_access_target(target).blocked or check_remote_access_target(label).blocked:
            return ActionResult(ok=False, message_no=REMOTE_ACCESS_WARNING_TEXT, is_warning=True)

        outcome = ctx.backend.launch_app(target, label=label)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


class AudioControlAction(BaseAction):
    """Adjust system volume or mute state."""

    name = "audio_control"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        mode = str(params.get("mode") or "").strip().lower()
        if mode not in ("up", "down", "mute", "set"):
            return ActionResult(
                ok=False,
                message_no=(
                    "Jeg ble litt usikker på hvordan du vil endre lyden. "
                    "Skriv for eksempel «skru opp lyden», «skru ned lyden», «demp lyden» eller «åpne lydinnstillinger»."
                ),
            )
        level = params.get("level")
        level_int = int(level) if level is not None else None
        outcome = ctx.backend.set_volume(mode, level_int)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


_AUDIO_LIST_TOKENS: frozenset[str] = frozenset({
    "",
    "list",
    "liste",
    "vis",
    "alle",
    "status",
    "oversikt",
    "hvilke",
})

_AUDIO_CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "headphones": (
        "hodetelefon",
        "hodetelefoner",
        "hodetelefonene",
        "hodetelefonen",
        "headset",
        "headsettet",
        "headsett",
        "hedset",
        "hedsettet",
        "øretelefon",
        "øretelefoner",
        "øretelefonene",
        "ørepropp",
        "ørepropper",
        "øreproppene",
        "øreplugg",
        "øreplugger",
        "ørepluggene",
        "headphones",
        "headphone",
        "earbuds",
        "airpods",
    ),
    "speakers": (
        "høyttaler",
        "høyttalere",
        "høyttalerne",
        "høyttaleren",
        "høytaler",
        "høytalere",
        "høytalerne",
        "speaker",
        "speakers",
        "pc-lyd",
        "pc-høyttaler",
        "pc-høyttalere",
    ),
    "display": (
        "skjerm",
        "skjermen",
        "skjermlyd",
        "monitor",
        "monitoren",
        "tv",
        "tv-en",
        "hdmi",
        "displayport",
    ),
}

_AUDIO_CATEGORY_FORM_FACTORS: dict[str, frozenset[str]] = {
    "headphones": frozenset({"headphones", "headset"}),
    "speakers": frozenset({"speakers"}),
    "display": frozenset({"hdmi", "digital"}),
}

_AUDIO_CATEGORY_NAME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "headphones": (
        "headphone",
        "headset",
        "hodetelefon",
        "øretelefon",
        "earbud",
        "airpod",
        "hands-free",
        "hyperx",
        "arctis",
        "jabra",
        "bose",
        "beats",
        "cloud alpha",
        "cloud ii",
        "cloud iii",
    ),
    "speakers": (
        "speaker",
        "høyttaler",
        "høytaler",
        "realtek",
        "soundbar",
    ),
    "display": (
        "hdmi",
        "displayport",
        "monitor",
        "skjerm",
        "tv",
        "nvidia high definition",
        "amd high definition",
        "intel(r) display",
    ),
}


def _device_matches_category(device: AudioOutputDevice, category: str) -> bool:
    """Return True if a device belongs to the given audio category by form factor or name."""
    if device.form_factor in _AUDIO_CATEGORY_FORM_FACTORS.get(category, frozenset()):
        return True
    lower_name = device.name.lower()
    return any(kw in lower_name for kw in _AUDIO_CATEGORY_NAME_KEYWORDS.get(category, ()))


def _match_audio_output_devices(
    target: str,
    devices: list[AudioOutputDevice],
) -> list[AudioOutputDevice]:
    """Match a user-supplied target string against active audio playback devices."""
    cleaned = target.strip().strip('?.!«»"').lower()
    if not cleaned or not devices:
        return []

    # 1. Exact device name match
    exact = [d for d in devices if d.name.strip().lower() == cleaned]
    if exact:
        return exact

    # 2. Pure Norwegian/English category alias (e.g. "hodetelefoner", "høyttalere", "skjerm")
    for category, aliases in _AUDIO_CATEGORY_ALIASES.items():
        if cleaned in aliases:
            cat_matches = [d for d in devices if _device_matches_category(d, category)]
            if cat_matches:
                return cat_matches

    # 3. Direct substring match against device friendly name
    substr = [d for d in devices if cleaned in d.name.lower()]
    if substr:
        return substr

    # 4. All-token match against device friendly name (e.g. "hyperx wireless")
    tokens = [t for t in cleaned.split() if len(t) >= 2]
    if tokens:
        token_matches = [d for d in devices if all(t in d.name.lower() for t in tokens)]
        if token_matches:
            return token_matches

    # 5. Category keyword inside a longer phrase (e.g. "trådløse hodetelefoner" or "sony hodetelefoner")
    for category, aliases in _AUDIO_CATEGORY_ALIASES.items():
        matched_alias = next((a for a in aliases if a in cleaned), None)
        if matched_alias:
            cat_matches = [d for d in devices if _device_matches_category(d, category)]
            if len(cat_matches) > 1:
                extra_tokens = [
                    t for t in tokens
                    if t not in aliases and t not in ("til", "på", "min", "mine", "mitt", "den", "de")
                ]
                if extra_tokens:
                    narrowed = [d for d in cat_matches if any(t in d.name.lower() for t in extra_tokens)]
                    if narrowed:
                        return narrowed
            if cat_matches:
                return cat_matches

    return []


def _format_audio_device_list_no(devices: list[AudioOutputDevice]) -> str:
    """Format active audio devices as a calm Norwegian bullet list."""
    lines: list[str] = []
    for dev in devices:
        marker = " **(aktiv nå)**" if dev.is_default else ""
        lines.append(f"• {dev.name}{marker}")
    return "\n".join(lines)


class SwitchAudioOutputAction(BaseAction):
    """List active Windows audio output devices or switch the default playback device."""

    name = "switch_audio_output"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        raw_target = str(params.get("target") or params.get("device") or "").strip()
        target_lower = raw_target.lower().strip('?.!«»"')

        devices = ctx.backend.list_audio_output_devices()
        if not devices:
            return ActionResult(
                ok=False,
                message_no=(
                    "Jeg fant ingen aktive lydenheter på PC-en akkurat nå. "
                    "Sjekk at hodetelefoner eller høyttalere er slått på og koblet til, "
                    "eller be meg om å åpne lydinnstillinger."
                ),
            )

        if target_lower in _AUDIO_LIST_TOKENS:
            example_target = next((d.name for d in devices if not d.is_default), devices[0].name)
            return ActionResult(
                ok=True,
                message_no=(
                    "Her er lydenhetene som er koblet til PC-en nå:\n"
                    f"{_format_audio_device_list_no(devices)}\n\n"
                    f"Skriv for eksempel «Bytt lyd til {example_target}» hvis du vil bytte."
                ),
            )

        matches = _match_audio_output_devices(raw_target, devices)

        if not matches:
            example_target = next((d.name for d in devices if not d.is_default), devices[0].name)
            return ActionResult(
                ok=False,
                message_no=(
                    f"Jeg fant ingen lydenhet som heter «{raw_target}». "
                    "Her er lydenhetene som er koblet til PC-en nå:\n"
                    f"{_format_audio_device_list_no(devices)}\n\n"
                    f"Skriv for eksempel «Bytt lyd til {example_target}» for å velge en av dem."
                ),
            )

        if len(matches) > 1:
            return ActionResult(
                ok=True,
                message_no=(
                    f"Jeg fant flere lydenheter som passer til «{raw_target}»:\n"
                    f"{_format_audio_device_list_no(matches)}\n\n"
                    f"Hvilken av dem vil du bytte til? Skriv for eksempel «Bytt lyd til {matches[0].name}»."
                ),
            )

        chosen = matches[0]
        if chosen.is_default:
            others = [d.name for d in devices if d.device_id != chosen.device_id]
            extra = (
                f" Andre tilkoblede lydenheter: {', '.join(others)}."
                if others
                else ""
            )
            return ActionResult(
                ok=True,
                message_no=(
                    f"Lyden går allerede til **{chosen.name}**. "
                    "Hvis du likevel ikke hører noe, sjekk at volumet ikke er dempet eller at enheten er slått på."
                    f"{extra}"
                ),
            )

        outcome = ctx.backend.set_default_audio_output(chosen.device_id)
        if outcome.ok:
            return ActionResult(ok=True, message_no=f"Byttet lyden til **{chosen.name}**!")

        # Graceful fallback: open Windows Sound settings with a clear instruction
        ctx.backend.open_setting("ms-settings:sound", "Lyd")
        return ActionResult(
            ok=True,
            message_no=(
                "Jeg klarte ikke å bytte lydenhet automatisk, men jeg åpnet Lydinnstillinger for deg. "
                f"Velg **{chosen.name}** øverst under «Velg hvor du vil spille av lyd»."
            ),
        )


class PrinterHelpAction(BaseAction):
    """Report physical printer status or open printer settings."""

    name = "printer_help"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        if params.get("open_settings"):
            outcome = ctx.backend.open_printer_queue()
            return ActionResult(ok=outcome.ok, message_no=outcome.message_no)
        status = ctx.backend.get_printer_status()
        return ActionResult(ok=True, message_no=status.details_no)




def _radio_state(wifi: Any) -> str:
    return str(getattr(wifi, "radio_state", "unknown") or "unknown")


def _radio_is_off(wifi: Any) -> bool:
    return _radio_state(wifi) in ("off", "disabled")


WIFI_MANUAL_CONNECT_GUIDE_NO = (
    "Du kan koble til selv: klikk på nettverksikonet nede til høyre ved klokken, "
    "og velg nettverket du vil bruke."
)

WIFI_OFF_HINT_NO = "Skriv «skru på Wi-Fi», så slår jeg det på."

WIFI_MANUAL_GUIDE_NO = (
    "Du kan også slå det på selv: klikk på nettverksikonet nede til høyre ved klokken, "
    "og klikk på Wi-Fi-knappen slik at den blir blå."
)


def _open_wifi_settings(ctx: ActionContext) -> None:
    try:
        ctx.backend.open_setting("ms-settings:network-wifi", "Wi-Fi")
    except Exception:  # noqa: BLE001
        pass


def _wifi_connected_sentence(wifi: Any) -> str:
    band = f", {wifi.band}" if getattr(wifi, "band", "") else ""
    return f"Du er koblet til Wi-Fi-nettverket «{wifi.ssid}» ({wifi.signal_percent} % signal{band})."


def _turn_on_wifi_and_wait(ctx: ActionContext, wait_seconds: float = 12.0) -> tuple[str, Any]:
    """Turn the Wi-Fi radio on and wait briefly for Windows to auto-connect.

    Returns (radio_state_after, wifi_status_after).
    """
    outcome = ctx.backend.turn_on_wifi_radio()
    state = str((outcome.data or {}).get("state") or "unknown")
    wifi = ctx.backend.get_wifi_status()
    if state != "on":
        return state, wifi
    deadline = time.monotonic() + max(0.0, wait_seconds)
    while not (wifi.connected and wifi.ssid) and time.monotonic() < deadline:
        time.sleep(1.5)
        wifi = ctx.backend.get_wifi_status()
    return state, wifi


def _turn_on_failure_message(state: str) -> str:
    if state == "disabled":
        return (
            "Jeg fikk ikke slått på Wi-Fi. Det kan være at flymodus er på, eller at Wi-Fi er slått av "
            "med en egen bryter på PC-en. " + WIFI_MANUAL_GUIDE_NO + " Jeg har åpnet Wi-Fi-innstillingene for deg."
        )
    if state == "denied":
        return (
            "Windows tillater ikke at programmer styrer Wi-Fi på denne PC-en. "
            + WIFI_MANUAL_GUIDE_NO
            + " Jeg har åpnet Wi-Fi-innstillingene for deg."
        )
    if state == "no_adapter":
        return (
            "Jeg fant ikke noe Wi-Fi-kort på denne PC-en. Hvis PC-en bruker nettverkskabel, "
            "er det kabelen som gir internett."
        )
    if state == "off":
        return (
            "Jeg prøvde å slå på Wi-Fi, men det er fortsatt slått av. Det kan være at flymodus er på. "
            + WIFI_MANUAL_GUIDE_NO
            + " Jeg har åpnet Wi-Fi-innstillingene for deg."
        )
    return (
        "Jeg klarte dessverre ikke å slå på Wi-Fi automatisk. "
        + WIFI_MANUAL_GUIDE_NO
        + " Jeg har åpnet Wi-Fi-innstillingene for deg."
    )


AUTO_CONNECT_WAIT_SECONDS = 4.0  # short wait for Windows to auto-reconnect before connecting ourselves
AUTO_CONNECT_VERIFY_SECONDS = 6.0  # wait for the connection to show up after netsh connect
AUTO_CONNECT_SCAN_SECONDS = 7.0  # poll the visible-network list after requesting a fresh scan
AUTO_CONNECT_SCAN_INTERVAL = 1.0
AUTO_CONNECT_FALLBACK_VERIFY_SECONDS = 4.0  # shorter wait per fallback attempt
AUTO_CONNECT_FALLBACK_LIMIT = 3  # last used + up to 2 other saved profiles
TURN_ON_RECONNECT_WAIT_SECONDS = 8.0  # wait after switching the radio on, before connecting ourselves


def _wait_for_wifi_connection(ctx: ActionContext, wait_seconds: float) -> Any:
    """Poll the Wi-Fi status until connected or the wait is over. Returns the last status."""
    wifi = ctx.backend.get_wifi_status()
    deadline = time.monotonic() + max(0.0, wait_seconds)
    while not (wifi.connected and wifi.ssid) and time.monotonic() < deadline:
        time.sleep(1.5)
        wifi = ctx.backend.get_wifi_status()
    return wifi


def _scan_visible(ctx: ActionContext, wifi: Any) -> list[Any]:
    try:
        scan = getattr(ctx.backend, "scan_visible_wifi_networks", None)
        visible = list(scan()) if callable(scan) else []
    except Exception:  # noqa: BLE001
        visible = []
    if not visible:
        visible = list(getattr(wifi, "visible_networks", []) or [])
    return visible


def _request_fresh_scan(ctx: ActionContext) -> None:
    """Ask Windows for a fresh Wi-Fi scan; the cached list can be empty/stale after a disconnect."""
    try:
        request = getattr(ctx.backend, "request_wifi_scan", None)
        if callable(request):
            request()
    except Exception:  # noqa: BLE001
        pass


def _scan_until_saved_visible(
    ctx: ActionContext, wifi: Any, saved: list[str], last_used: str
) -> tuple[list[Any], str, list[str]]:
    """Request a fresh scan and poll until a saved profile is visible or the time is up.

    Returns (visible, best_saved_profile, visible_saved_profiles).
    """
    _request_fresh_scan(ctx)
    deadline = time.monotonic() + max(0.0, AUTO_CONNECT_SCAN_SECONDS)
    visible = _scan_visible(ctx, wifi)
    best, candidates = choose_best_saved_network(saved, visible, last_used=last_used)
    while not best and time.monotonic() < deadline:
        time.sleep(AUTO_CONNECT_SCAN_INTERVAL)
        visible = _scan_visible(ctx, wifi)
        best, candidates = choose_best_saved_network(saved, visible, last_used=last_used)
    return visible, best, candidates


def _try_connect(ctx: ActionContext, profile: str, force: bool, verify_seconds: float) -> Any | None:
    """Try to connect to a saved profile and verify it. Returns the connected status or None."""
    try:
        if force:
            outcome = ctx.backend.connect_wifi(profile, force=True)
        else:
            outcome = ctx.backend.connect_wifi(profile)
    except TypeError:
        # Backends that do not support the force flag.
        try:
            outcome = ctx.backend.connect_wifi(profile)
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001
        return None
    if outcome is None or not outcome.ok:
        return None
    wifi_after = _wait_for_wifi_connection(ctx, verify_seconds)
    if wifi_after.connected and wifi_after.ssid:
        return wifi_after
    return None


def _switch_hint(others: list[str]) -> str:
    if not others:
        return ""
    return (
        "\nVil du heller bruke et annet nettverk, si for eksempel «bytt nettverk til "
        + others[0]
        + "» – jeg spør alltid før jeg bytter."
    )


class TurnOnWifiAction(BaseAction):
    """Turn the Wi-Fi radio back on and reconnect (Level 1: harmless, never turns Wi-Fi off).

    If the radio is on but the PC is not connected to any network (e.g. after a manual
    disconnect, where Windows does not reconnect by itself), it connects automatically to the
    best saved network that is in range. This only uses networks already saved in Windows.

    Works offline, so it is also reachable through the local router when the AI service
    cannot be contacted (for example when Wi-Fi itself is off).
    """

    name = "turn_on_wifi"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        wifi = ctx.backend.get_wifi_status()
        state = _radio_state(wifi)
        if wifi.connected and wifi.ssid:
            return ActionResult(
                ok=True,
                message_no="Wi-Fi er allerede på. " + _wifi_connected_sentence(wifi),
            )
        if state == "no_adapter":
            return ActionResult(ok=False, message_no=_turn_on_failure_message(state))

        turned_on = False
        if state != "on":
            state_after, wifi = _turn_on_wifi_and_wait(ctx, wait_seconds=TURN_ON_RECONNECT_WAIT_SECONDS)
            if state_after != "on":
                _open_wifi_settings(ctx)
                return ActionResult(ok=False, message_no=_turn_on_failure_message(state_after), is_warning=True)
            turned_on = True
            if wifi.connected and wifi.ssid:
                return ActionResult(ok=True, message_no="Jeg har slått på Wi-Fi. " + _wifi_connected_sentence(wifi))
        else:
            # Radio already on but disconnected: give Windows a few seconds to reconnect by itself.
            wifi = _wait_for_wifi_connection(ctx, AUTO_CONNECT_WAIT_SECONDS)
            if wifi.connected and wifi.ssid:
                return ActionResult(ok=True, message_no="Wi-Fi er på. " + _wifi_connected_sentence(wifi))

        return self._auto_connect(ctx, wifi, turned_on)

    def _auto_connect(self, ctx: ActionContext, wifi: Any, turned_on: bool) -> ActionResult:
        intro = "Jeg har slått på Wi-Fi" if turned_on else "Wi-Fi er på"
        saved = list(wifi.saved_profiles)
        if not saved:
            return ActionResult(
                ok=True,
                message_no=(
                    intro + ", men PC-en er ikke koblet til noe Wi-Fi-nettverk, og jeg fant ingen "
                    "lagrede Wi-Fi-nettverk på denne PC-en. " + WIFI_MANUAL_CONNECT_GUIDE_NO
                ),
            )
        last_used = ""
        try:
            getter = getattr(ctx.backend, "get_last_used_wifi_profile", None)
            if callable(getter):
                last_used = str(getter() or "")
        except Exception:  # noqa: BLE001
            last_used = ""

        # 1) Fresh scan, then poll for a few seconds until a saved network shows up.
        _visible, best, candidates = _scan_until_saved_visible(ctx, wifi, saved, last_used)

        tried: list[str] = []
        if best:
            tried.append(best)
            wifi_after = _try_connect(ctx, best, force=False, verify_seconds=AUTO_CONNECT_VERIFY_SECONDS)
            if wifi_after is None:
                # The connect path refuses targets missing from its own cached visible list,
                # which can lag behind the fresh scan. Retry the same saved profile anyway.
                wifi_after = _try_connect(ctx, best, force=True, verify_seconds=AUTO_CONNECT_FALLBACK_VERIFY_SECONDS)
            if wifi_after is not None:
                others = [c for c in candidates if c.lower() != wifi_after.ssid.lower()]
                msg = f"{intro}, og PC-en er koblet til «{wifi_after.ssid}»."
                return ActionResult(ok=True, message_no=msg + _switch_hint(others))

        # 2) Fallback: the scan can be empty or stale, so try the most likely saved profiles
        #    anyway (last used first). Connecting to a saved profile is harmless.
        fallback = [
            p
            for p in fallback_saved_profiles(saved, last_used=last_used, limit=AUTO_CONNECT_FALLBACK_LIMIT)
            if p.lower() not in {t.lower() for t in tried}
        ]
        for profile in fallback:
            tried.append(profile)
            wifi_after = _try_connect(ctx, profile, force=True, verify_seconds=AUTO_CONNECT_FALLBACK_VERIFY_SECONDS)
            if wifi_after is not None:
                others = [s for s in saved if s.lower() != wifi_after.ssid.lower()][:1]
                msg = f"{intro}, og PC-en er koblet til «{wifi_after.ssid}»."
                return ActionResult(ok=True, message_no=msg + _switch_hint(others))

        if not best:
            return ActionResult(
                ok=True,
                message_no=(
                    intro + ", men PC-en er ikke koblet til noe Wi-Fi-nettverk, og jeg fikk ikke koblet "
                    "til noen av de lagrede nettverkene. Kanskje ingen av dem er innenfor rekkevidde "
                    "akkurat nå."
                    + _saved_profiles_sentence(saved)
                    + "\n" + WIFI_MANUAL_CONNECT_GUIDE_NO
                ),
                is_warning=True,
            )

        others = [c for c in candidates if c.lower() != best.lower()]
        msg = (
            f"{intro}, men jeg fikk dessverre ikke koblet PC-en til «{best}» automatisk. "
            "Prøv igjen om litt, eller " + WIFI_MANUAL_CONNECT_GUIDE_NO[0].lower() + WIFI_MANUAL_CONNECT_GUIDE_NO[1:]
        )
        if others:
            msg += "\nDu kan også prøve et annet nettverk, si for eksempel «bytt nettverk til " + others[0] + "»."
        return ActionResult(ok=False, message_no=msg, is_warning=True)


def _saved_profiles_sentence(saved: list[str]) -> str:
    """Norwegian sentence listing the saved Wi-Fi profiles ('' when there are none)."""
    if not saved:
        return ""
    return " Lagrede Wi-Fi-nettverk på denne PC-en: " + format_profile_list(saved) + "."


class NetworkHelpAction(BaseAction):
    """Report Wi-Fi status: connected network, signal/band, and saved profiles (Level 1)."""

    name = "network_help"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        wifi = ctx.backend.get_wifi_status()
        if wifi.connected and wifi.ssid:
            msg = _wifi_connected_sentence(wifi)
        elif _radio_is_off(wifi):
            msg = "Wi-Fi er slått av på denne PC-en. " + WIFI_OFF_HINT_NO
            if wifi.saved_profiles:
                msg += "\nLagrede Wi-Fi-nettverk på denne PC-en: " + format_profile_list(wifi.saved_profiles) + "."
            return ActionResult(ok=True, message_no=msg)
        else:
            msg = "PC-en er ikke koblet til Wi-Fi akkurat nå."
        if wifi.saved_profiles:
            msg += "\nLagrede Wi-Fi-nettverk på denne PC-en: " + format_profile_list(wifi.saved_profiles) + "."
            others = [p for p in wifi.saved_profiles if not (wifi.connected and p.lower() == wifi.ssid.lower())]
            if others:
                msg += (
                    "\nVil du bytte, kan du si for eksempel «bytt nettverk til "
                    + others[0]
                    + "» – jeg spør alltid før jeg bytter."
                )
        else:
            msg += "\nJeg fant ingen lagrede Wi-Fi-nettverk på denne PC-en."
        return ActionResult(ok=True, message_no=msg)


class SwitchWifiAction(BaseAction):
    """Level-2 action: switch to an already saved, visible Wi-Fi profile after confirmation.

    The requested name is matched fuzzily against the saved profiles ("telia 5g" -> "Telia-5GHZ"),
    and "fastest"/"raskeste"/bare "5g" picks the saved 5 GHz profile. The confirmation card always
    shows the exact resolved profile name.
    """

    name = "switch_wifi"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        requested = str(params.get("ssid") or params.get("network") or "").strip()
        wifi = ctx.backend.get_wifi_status()
        saved = list(wifi.saved_profiles)

        if confirmed:
            # After confirmation the pending params already hold the exact resolved profile name.
            resolved = str(params.get("ssid") or "").strip()
            exact = [p for p in saved if p == resolved] or [p for p in saved if p.lower() == resolved.lower()]
            if not exact:
                return ActionResult(
                    ok=False,
                    message_no=f"Nettverket «{resolved}» er ikke lagret på denne PC-en lenger, så jeg byttet ikke."
                    + _saved_profiles_sentence(saved),
                )
            prefix = ""
            if _radio_is_off(ctx.backend.get_wifi_status()):
                # Wi-Fi was switched off: turn the radio on first, then continue the switch.
                state_after, _wifi_after = _turn_on_wifi_and_wait(ctx, wait_seconds=6.0)
                if state_after != "on":
                    _open_wifi_settings(ctx)
                    return ActionResult(ok=False, message_no=_turn_on_failure_message(state_after), is_warning=True)
                prefix = "Jeg slo på Wi-Fi først. "
            outcome = ctx.backend.connect_wifi(exact[0])
            if not outcome.ok and (outcome.data or {}).get("radio_off"):
                state_after, _wifi_after = _turn_on_wifi_and_wait(ctx, wait_seconds=6.0)
                if state_after == "on":
                    prefix = "Jeg slo på Wi-Fi først. "
                    outcome = ctx.backend.connect_wifi(exact[0])
                else:
                    _open_wifi_settings(ctx)
                    return ActionResult(ok=False, message_no=_turn_on_failure_message(state_after), is_warning=True)
            return ActionResult(ok=outcome.ok, message_no=(prefix + outcome.message_no) if outcome.ok else outcome.message_no)

        if not saved:
            return ActionResult(
                ok=False,
                message_no=(
                    "Jeg fant ingen lagrede Wi-Fi-nettverk på denne PC-en. "
                    "EnkelPC kan bare bytte til nettverk som allerede er lagret i Windows."
                ),
            )

        match = resolve_wifi_request(
            requested,
            saved,
            current_ssid=wifi.ssid,
            connected=wifi.connected,
            visible_networks=list(wifi.visible_networks),
        )
        shown = requested.strip("«»\"'?.!, ")

        if match.status == MATCH_EMPTY:
            return ActionResult(ok=False, message_no="Jeg fant ingen lagrede Wi-Fi-nettverk på denne PC-en.")
        if match.status == MATCH_ALREADY:
            return ActionResult(
                ok=True,
                message_no=f"Du er allerede koblet til Wi-Fi-nettverket «{match.profile}».",
            )
        if match.status == MATCH_AMBIGUOUS:
            if requested and is_fastest_request(requested):
                intro = "Jeg klarte ikke å finne ett tydelig raskt (5 GHz) nettverk blant de lagrede. "
            else:
                intro = f"Jeg fant flere lagrede nettverk som kan passe til «{shown}». "
            return ActionResult(
                ok=True,
                message_no=intro
                + "Hvilket vil du bruke: "
                + format_profile_list(match.candidates)
                + "? Si for eksempel «bytt nettverk til "
                + match.candidates[0]
                + "».",
            )
        if match.status == MATCH_NOT_FOUND:
            if not shown:
                intro = "Hvilket Wi-Fi-nettverk vil du bytte til? "
            else:
                intro = f"Jeg fant ikke noe lagret Wi-Fi-nettverk som ligner på «{shown}». "
            return ActionResult(
                ok=True,
                message_no=intro
                + "Dette er de lagrede Wi-Fi-nettverkene på denne PC-en: "
                + format_profile_list(saved)
                + ". Si for eksempel «bytt nettverk til "
                + saved[0]
                + "».",
            )

        target = match.profile
        if _radio_is_off(wifi):
            # The radio is off, so nothing is visible. Offer the switch; Wi-Fi is turned on after confirmation.
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title="Slå på Wi-Fi og bytte nettverk?",
                confirmation_prompt=f"Wi-Fi er slått av. Vil du at jeg slår på Wi-Fi og bytter til «{target}»?",
                pending_action=self.name,
                pending_params={"ssid": target},
                message_no=(
                    f"Wi-Fi er slått av på denne PC-en. Jeg fant det lagrede nettverket «{target}». "
                    "Bekreft, så slår jeg på Wi-Fi og bytter til det."
                ),
            )
        plan = ctx.backend.plan_wifi_switch(target)
        if not plan.ok:
            return ActionResult(ok=False, message_no=plan.message_no + _saved_profiles_sentence(saved))
        note = ""
        if (
            shown
            and shown.lower() not in (target.lower(), "fastest")
            and not is_fastest_request(shown)
            and not is_24ghz_request(shown)
        ):
            note = f" («{shown}»)"
        return ActionResult(
            ok=True,
            requires_confirmation=True,
            confirmation_title="Bytte Wi-Fi-nettverk?",
            confirmation_prompt=f"Vil du bytte Wi-Fi til «{target}»?",
            pending_action=self.name,
            pending_params={"ssid": target},
            message_no=f"Jeg fant det lagrede nettverket «{target}»{note}. Bekreft at du vil bytte til det.",
        )


class SystemStatusAction(BaseAction):
    """Report compact PC status (Wi-Fi, storage, printer, volume)."""

    name = "system_status"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        st = ctx.backend.get_system_status()
        sound_text = "Dempet" if st.muted else f"{st.volume_percent} %"
        if st.disks:
            disk_lines = []
            for d in st.disks:
                free_s = f"{d.free_gb:.1f}".replace(".", ",")
                tot_s = f"{d.total_gb:.1f}".replace(".", ",")
                disk_lines.append(f"  - {d.display_name}: {free_s} GB ledig av {tot_s} GB")
            disk_block = "• Lagringsplass:\n" + "\n".join(disk_lines)
        else:
            free_s = f"{st.disk_free_gb:.1f}".replace(".", ",")
            tot_s = f"{st.disk_total_gb:.0f}"
            disk_block = f"• Lagringsplass: {free_s} GB ledig av {tot_s} GB"
        msg = (
            f"Her er status på PC-en din akkurat nå:\n"
            f"• Wi-Fi: {st.wifi_label}\n"
            f"{disk_block}\n"
            f"• Skriver: {st.printer_label}\n"
            f"• Lyd: {sound_text}"
        )
        return ActionResult(ok=True, message_no=msg)


class FindFilesAction(BaseAction):
    """Search user folders for matching files."""

    name = "find_files"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        query = str(params.get("query") or "").strip()
        category = str(params.get("category") or "all").strip().lower()
        entries = ctx.backend.search_files(query=query, category=category, limit=8)
        if not entries:
            return ActionResult(
                ok=True,
                message_no=f"Jeg fant ingen filer som passet med «{query}» i Dokumenter, Nedlastinger, Bilder eller Skrivebord.",
            )
        lines = [f"• {e.name} ({e.folder_label})" for e in entries[:6]]
        header = f"Jeg fant {len(entries)} filer" + (f" for «{query}»" if query else "") + ":"
        return ActionResult(
            ok=True,
            message_no=header + "\n" + "\n".join(lines) + "\n\nDu kan også åpne Filer-fanen til venstre for å åpne eller forklare dem.",
            data={"files": [e.path for e in entries]},
        )


class ScamCheckAction(BaseAction):
    """Run local static scam inspection on text/links and return safe official site if matched."""

    name = "scam_check"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        text = str(params.get("text") or "").strip()
        if not text:
            return ActionResult(
                ok=True,
                message_no="Gå til Trygghet-fanen for å ta skjermbilde eller lime inn en melding eller lenke du vil sjekke.",
                data={"open_tab": "safety"},
            )
        report = inspect_text_or_link(text, catalog=ctx.catalog, user_prefs=ctx.user_prefs)
        official = (
            resolve_safe_official_site(report.suspected_official_site, ctx.catalog, ctx.user_prefs)
            if report.suspected_official_site
            else None
        )
        parts = [report.summary_no]
        if report.findings:
            parts.append("Dette fant jeg:\n• " + "\n• ".join(report.findings))
        return ActionResult(
            ok=True,
            message_no="\n\n".join(parts),
            official_site=official,
            is_warning=report.risk_level in {"high", "medium"},
            data={"risk_level": report.risk_level, "findings": report.findings},
        )


class RemoteAccessWarningAction(BaseAction):
    """Firmly refuse remote-access tools and warn the user about phone scams."""

    name = "remote_access_warning"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        return ActionResult(ok=False, message_no=REMOTE_ACCESS_WARNING_TEXT, is_warning=True)


class SavePreferenceAction(BaseAction):
    """Update a safe user preference (theme, simple_mode, bank, email)."""

    name = "save_preference"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        updated = dict(ctx.user_prefs)
        changes: list[str] = []
        if "large_text" in params or "simple_mode" in params:
            val = bool(params.get("large_text", params.get("simple_mode", False)))
            updated["large_text"] = val
            changes.append("Stor tekst er nå på." if val else "Normal tekststørrelse er nå på.")
        if "theme" in params and params["theme"] in {"light", "dark"}:
            updated["theme"] = params["theme"]
            changes.append("Byttet til mørk modus." if params["theme"] == "dark" else "Byttet til lys modus.")
        if "bank" in params:
            updated["bank"] = str(params["bank"]).strip().lower()
            changes.append("Lagret standardbanken din.")
        if "email" in params:
            updated["email"] = str(params["email"]).strip().lower()
            changes.append("Lagret standard e-posttjeneste.")

        if not changes:
            return ActionResult(ok=False, message_no="Ingen innstillinger ble endret.")
        saved = save_user_prefs(updated)
        ctx.user_prefs.clear()
        ctx.user_prefs.update(saved)
        return ActionResult(ok=True, message_no=" ".join(changes), data={"prefs_changed": True})


class InstallAppAction(BaseAction):
    """Level-2 action: install an allowlisted winget app after confirmation (blocks remote-control)."""

    name = "install_app"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        app_key = str(params.get("app") or "").strip().lower()
        guard = check_remote_access_target(app_key)
        if guard.blocked:
            return ActionResult(ok=False, message_no=guard.warning_no, is_warning=True)

        winget_apps = ctx.catalog.get("winget_apps") or {}
        entry = winget_apps.get(app_key)
        if not isinstance(entry, dict):
            available = ", ".join(str(v.get("label", k)) for k, v in winget_apps.items())
            return ActionResult(
                ok=False,
                message_no=(
                    f"«{app_key}» står ikke på den godkjente installasjonslisten min. "
                    f"Jeg kan installere: {available}."
                ),
            )
        winget_id = str(entry["id"])
        label = str(entry.get("label") or app_key)
        if check_remote_access_target(winget_id).blocked or check_remote_access_target(label).blocked:
            return ActionResult(ok=False, message_no=REMOTE_ACCESS_WARNING_TEXT, is_warning=True)

        if not confirmed:
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title=f"Installere {label}?",
                confirmation_prompt=(
                    f"Vil du at jeg skal installere {label} ({winget_id}) via Windows winget? "
                    "Ingenting blir installert før du trykker Ja."
                ),
                pending_action=self.name,
                pending_params={"app": app_key},
                message_no=f"Jeg er klar til å installere {label}, men venter på bekreftelsen din først.",
            )

        outcome = ctx.backend.install_winget_app(winget_id, label)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


class PowerAction(BaseAction):
    """Level-2 action: lock, sleep, restart, or shut down after explicit confirmation."""

    name = "power_action"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        mode = str(params.get("mode") or "").strip().lower()
        labels = {
            "lock": ("Låse skjermen?", "Vil du låse skjermen nå?"),
            "sleep": ("Sette PC-en i hvilemodus?", "Vil du sette PC-en i hvilemodus nå?"),
            "restart": ("Starte PC-en på nytt?", "Husk å lagre arbeidet ditt først. Vil du starte PC-en på nytt nå?"),
            "shutdown": ("Slå av PC-en?", "Husk å lagre arbeidet ditt først. Vil du slå av PC-en nå?"),
        }
        if mode not in labels:
            return ActionResult(ok=False, message_no="Ukjent strømhandling.")
        title, prompt = labels[mode]
        if not confirmed:
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title=title,
                confirmation_prompt=prompt,
                pending_action=self.name,
                pending_params={"mode": mode},
                message_no="Venter på bekreftelsen din før jeg utfører strømhandlingen.",
            )
        outcome = ctx.backend.power_action(mode)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)


class PrintDocumentAction(BaseAction):
    """Level-2 action: print a text file after explicit confirmation."""

    name = "print_document"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        raw_path = str(params.get("path") or "").strip()
        if not raw_path:
            return ActionResult(ok=False, message_no="Velg en fil først hvis du vil skrive den ut.")
        path = Path(raw_path)
        if not path.exists():
            return ActionResult(ok=False, message_no=f"Fant ikke filen «{path.name}».")
        if not confirmed:
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title=f"Skrive ut {path.name}?",
                confirmation_prompt=f"Vil du sende «{path.name}» til standardskriveren din?",
                pending_action=self.name,
                pending_params={"path": str(path)},
                message_no=f"Bekreft at du vil skrive ut «{path.name}».",
            )
        outcome = ctx.backend.print_text_file(path)
        return ActionResult(ok=outcome.ok, message_no=outcome.message_no)
