"""Everyday helper actions for EnkelPC:
1. close_hung_app (Level 2 confirmation before closing)
2. empty_recycle_bin (Level 2 confirmation before emptying)
3. screenshot_for_family (Level 1 safe capture + clipboard + Pictures folder)
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from actions.base import ActionContext, ActionResult, BaseAction
from platform_layer.base import (
    PROTECTED_SYSTEM_PROCESSES,
    RunningAppInfo,
    format_bytes_no,
)

_APP_LIST_TOKENS: frozenset[str] = frozenset(
    {"", "list", "liste", "alle", "oversikt", "vis", "hvilke", "programmer", "apper", "?"}
)

_PROTECTED_TARGET_WORDS: frozenset[str] = frozenset(
    {
        "enkelpc",
        "explorer",
        "explorer.exe",
        "filutforsker",
        "utforsker",
        "windows",
        "system",
        "dwm",
        "csrss",
        "svchost",
        "lsass",
        "winlogon",
        "taskmgr",
        "oppgavebehandling",
        "systemsettings",
    }
)

_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "notisblokk": ("notepad", "notisblokk"),
    "notepad": ("notepad", "notisblokk"),
    "nettleser": ("chrome", "msedge", "edge", "firefox"),
    "chrome": ("chrome", "google chrome"),
    "edge": ("msedge", "edge", "microsoft edge"),
    "firefox": ("firefox",),
    "word": ("winword", "word"),
    "excel": ("excel",),
    "outlook": ("outlook",),
    "spotify": ("spotify",),
    "steam": ("steam",),
    "kalkulator": ("calc", "calculator", "kalkulator"),
    "paint": ("mspaint", "paint"),
    "bilder": ("photos", "bilder"),
    "vlc": ("vlc",),
    "discord": ("discord",),
    "zoom": ("zoom",),
}


def _is_protected_target(target_lower: str) -> bool:
    if not target_lower:
        return False
    if target_lower in _PROTECTED_TARGET_WORDS or target_lower in PROTECTED_SYSTEM_PROCESSES:
        return True
    if f"{target_lower}.exe" in PROTECTED_SYSTEM_PROCESSES:
        return True
    return False


_FRIENDLY_PROCESS_NAMES: dict[str, str] = {
    "msedge.exe": "Microsoft Edge",
    "chrome.exe": "Google Chrome",
    "firefox.exe": "Firefox",
    "notepad.exe": "Notisblokk",
    "winword.exe": "Word",
    "excel.exe": "Excel",
    "spotify.exe": "Spotify",
    "video.ui.exe": "Filmer og TV",
}


def _short_app_name(app: RunningAppInfo) -> str:
    """Return a short, clean display name for examples like «Lukk Microsoft Edge»."""
    proc = (app.process_name or "").casefold()
    if proc in _FRIENDLY_PROCESS_NAMES:
        return _FRIENDLY_PROCESS_NAMES[proc]
    title = " ".join((app.window_title or "").replace("​", "").split())
    if " - " in title:
        title = title.rsplit(" - ", 1)[1].strip()
    if title and len(title) <= 40:
        return title
    return (app.process_name or title).removesuffix(".exe").removesuffix(".EXE") or title


def _format_running_apps_no(apps: list[RunningAppInfo]) -> str:
    lines: list[str] = []
    for app in apps:
        title = app.window_title or app.process_name
        status = " — **⚠️ Svarer ikke**" if not app.responding else ""
        lines.append(f"• **{title}** ({app.process_name}){status}")
    return "\n".join(lines)


def _match_running_apps(target: str, apps: list[RunningAppInfo]) -> list[RunningAppInfo]:
    query = target.strip().casefold()
    if not query:
        return []
    exact = [
        a
        for a in apps
        if a.window_title.casefold() == query
        or a.process_name.casefold() == query
        or a.process_name.casefold().removesuffix(".exe") == query
        or _short_app_name(a).casefold() == query
    ]
    if exact:
        return exact

    search_terms = _APP_ALIASES.get(query, (query,))
    matches: list[RunningAppInfo] = []
    for app in apps:
        haystack = f"{app.window_title} {app.process_name} {_short_app_name(app)}".casefold()
        if any(term in haystack for term in search_terms):
            matches.append(app)
    return matches


class CloseHungAppAction(BaseAction):
    """Level-2 action: list open user apps or close a frozen/hung program after confirmation."""

    name = "close_hung_app"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        raw_target = str(params.get("target") or params.get("app") or params.get("name") or "").strip()
        target_lower = raw_target.casefold().strip('?.!«»"')
        raw_pid = params.get("pid")

        if _is_protected_target(target_lower):
            return ActionResult(
                ok=False,
                message_no=(
                    f"Jeg kan ikke lukke «{raw_target}» fordi det er en viktig del av Windows (eller EnkelPC selv)."
                ),
            )

        apps = ctx.backend.list_user_window_apps()
        if not apps:
            return ActionResult(
                ok=True,
                message_no="Jeg fant ingen åpne brukerprogrammer akkurat nå.",
            )

        chosen: RunningAppInfo | None = None
        if raw_pid is not None:
            try:
                pid_int = int(raw_pid)
            except (TypeError, ValueError):
                pid_int = -1
            chosen = next((a for a in apps if a.pid == pid_int), None)
            if chosen is None:
                return ActionResult(
                    ok=False,
                    message_no="Programmet er allerede lukket, eller jeg finner det ikke lenger.",
                )
        else:
            if target_lower in _APP_LIST_TOKENS:
                hung_count = sum(1 for a in apps if not a.responding)
                intro = (
                    f"Her er programmene som er åpne nå ({hung_count} svarer ikke):"
                    if hung_count
                    else "Her er programmene som er åpne nå:"
                )
                example = _short_app_name(apps[0])
                return ActionResult(
                    ok=True,
                    message_no=(
                        f"{intro}\n"
                        f"{_format_running_apps_no(apps)}\n\n"
                        f"Hvilket program vil du lukke? Skriv for eksempel «Lukk {example}»."
                    ),
                )

            matches = _match_running_apps(raw_target, apps)
            if not matches:
                return ActionResult(
                    ok=False,
                    message_no=(
                        f"Jeg fant ingen åpent program som passer med «{raw_target}».\n\n"
                        "Her er programmene som er åpne nå:\n"
                        f"{_format_running_apps_no(apps)}\n\n"
                        "Skriv navnet på hvilket av dem du vil lukke."
                    ),
                )
            if len(matches) > 1:
                return ActionResult(
                    ok=True,
                    message_no=(
                        f"Jeg fant flere programmer som passer med «{raw_target}»:\n"
                        f"{_format_running_apps_no(matches)}\n\n"
                        "Hvilket av dem vil du lukke? Skriv gjerne det fulle navnet."
                    ),
                )
            chosen = matches[0]

        display_name = chosen.window_title or chosen.process_name
        force_close = bool(params.get("force", not chosen.responding))

        if not confirmed:
            hung_note = (
                " Dette programmet er merket som **Svarer ikke**, så det lukkes med tvang."
                if not chosen.responding
                else ""
            )
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title=f"Lukke {display_name}?",
                confirmation_prompt=(
                    f"Vil du lukke programmet «{display_name}» ({chosen.process_name})?{hung_note}\n"
                    "Eventuelt arbeid som ikke er lagret i dette programmet kan gå tapt."
                ),
                pending_action=self.name,
                pending_params={
                    "pid": chosen.pid,
                    "target": display_name,
                    "force": force_close,
                },
                message_no=f"Bekreft at du vil lukke «{display_name}» ({chosen.process_name}).",
            )

        outcome = ctx.backend.close_app_process(chosen.pid, force=force_close)
        if outcome.ok:
            return ActionResult(ok=True, message_no=f"Lukket programmet **{display_name}** ({chosen.process_name}).")
        return ActionResult(ok=False, message_no=outcome.message_no)


class EmptyRecycleBinAction(BaseAction):
    """Level-2 action: inspect Recycle Bin and empty it after explicit confirmation."""

    name = "empty_recycle_bin"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        status = ctx.backend.get_recycle_bin_status()
        if status.item_count <= 0 and status.size_bytes <= 0:
            return ActionResult(ok=True, message_no="Papirkurven er allerede tom!")

        count_label = "1 fil" if status.item_count == 1 else f"{status.item_count} filer"
        size_label = format_bytes_no(status.size_bytes)

        if not confirmed:
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title="Tømme papirkurven?",
                confirmation_prompt=(
                    f"Papirkurven inneholder {count_label} ({size_label}).\n"
                    "Hvis du tømmer papirkurven, blir disse filene slettet permanent og kan ikke hentes tilbake."
                ),
                pending_action=self.name,
                pending_params={},
                message_no=f"Papirkurven inneholder **{count_label} ({size_label})**. Bekreft hvis du vil slette dem permanent.",
            )

        outcome = ctx.backend.empty_recycle_bin()
        if outcome.ok:
            return ActionResult(
                ok=True,
                message_no=f"Papirkurven er nå tømt! Slettet {count_label} og frigjorde **{size_label}**.",
            )
        return ActionResult(ok=False, message_no=outcome.message_no)


def _count_no(n: int) -> str:
    return "1 fil" if n == 1 else f"{n} filer"


CLEANUP_REASSURANCE_NO = "Ingen dokumenter, bilder, programmer eller innlogginger/cookies i nettleseren blir rørt."


def build_cleanup_preview_text(report: Any) -> str:
    """Build the Norwegian confirmation breakdown for the safe cleanup."""
    lines = [
        f"• Papirkurven: {_count_no(report.recycle_bin_items)} ({format_bytes_no(report.recycle_bin_bytes)})",
        f"• Midlertidige filer: {_count_no(report.temp_files)} ({format_bytes_no(report.temp_bytes)})",
        f"• Gamle installasjonsfiler i Nedlastinger (over 30 dager): "
        f"{_count_no(len(report.old_installer_paths))} ({format_bytes_no(report.old_installer_bytes)})",
    ]
    names = [Path(p).name for p in report.old_installer_paths[:5]]
    for n in names:
        lines.append(f"    – {n}")
    extra = len(report.old_installer_paths) - len(names)
    if extra > 0:
        lines.append(f"    – og {extra} til")
    lines.append("")
    lines.append(f"Totalt som kan ryddes trygt: {format_bytes_no(report.total_bytes)}")
    lines.append("")
    lines.append(CLEANUP_REASSURANCE_NO)
    return "\n".join(lines)


class CleanupPcAction(BaseAction):
    """Level-2 action: safe cleanup of Recycle Bin, temp files and old installers after confirmation."""

    name = "cleanup_pc"
    safety_level = 2

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        if not confirmed:
            report = ctx.backend.scan_safe_cleanup()
            if report.total_items <= 0 and report.total_bytes <= 0:
                return ActionResult(
                    ok=True,
                    message_no="PC-en din er allerede ryddig! Det er ingenting å rydde akkurat nå. 😊",
                )
            preview = build_cleanup_preview_text(report)
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title="Rydde plass på PC-en?",
                confirmation_prompt=preview + "\n\nVil du at EnkelPC skal rydde dette nå?",
                pending_action=self.name,
                pending_params={},
                message_no=(
                    "Jeg har sjekket PC-en din. Dette kan ryddes trygt:\n\n" + preview
                    + "\n\nTrykk **Ja** hvis du vil rydde."
                ),
            )

        result = ctx.backend.run_safe_cleanup()
        parts = [f"Ferdig! Jeg frigjorde **{format_bytes_no(result.freed_bytes)}** på PC-en din. 🎉", ""]
        if result.recycle_bin_items:
            parts.append(f"• Papirkurven er tømt ({_count_no(result.recycle_bin_items)}).")
        elif not result.recycle_bin_ok:
            parts.append("• Papirkurven kunne ikke tømmes akkurat nå.")
        parts.append(f"• Midlertidige filer slettet: {_count_no(result.temp_removed)}.")
        parts.append(f"• Gamle installasjonsfiler slettet: {_count_no(result.installers_removed)}.")
        if result.skipped_in_use:
            parts.append(
                f"• {_count_no(result.skipped_in_use)} ble hoppet over fordi de er i bruk akkurat nå. "
                "Det er helt normalt – de blir ofte ryddet neste gang."
            )
        parts.append("")
        parts.append(
            "Vil du rydde enda mer (for eksempel gamle Windows-oppdateringer), kan du åpne "
            "Windows sin «Lagringssensor» – bare spør meg om det."
        )
        return ActionResult(ok=True, message_no="\n".join(parts))


def build_family_screenshot_path(pictures_dir: Path, now: datetime | None = None) -> Path:
    """Build the dated PNG path under <Pictures>/EnkelPC-skjermbilder/."""
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")
    return Path(pictures_dir) / "EnkelPC-skjermbilder" / f"Skjermbilde_{stamp}.png"


def save_family_screenshot_bytes(
    png_bytes: bytes,
    pictures_dir: Path,
    now: datetime | None = None,
) -> Path:
    """Save screenshot PNG bytes to <Pictures>/EnkelPC-skjermbilder/ and return the saved path."""
    target = build_family_screenshot_path(pictures_dir, now=now)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(png_bytes)
    return target


def format_family_screenshot_saved_no(saved_path: Path) -> str:
    """Friendly Norwegian confirmation after saving and copying a family help screenshot."""
    return (
        f"Skjermbildet er lagret i Bilder-mappen ({saved_path}) og kopiert til utklippstavlen.\n\n"
        "Nå kan du gå til e-post, Messenger eller WhatsApp og trykke **Ctrl + V** for å lime det rett inn!"
    )


class ScreenshotForFamilyAction(BaseAction):
    """Level-1 safe action: capture the screen, save to Pictures, and copy to clipboard."""

    name = "screenshot_for_family"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        pictures_dir = ctx.backend.get_known_folder("pictures")
        save_dir = pictures_dir / "EnkelPC-skjermbilder"
        return ActionResult(
            ok=True,
            message_no=(
                f"Tar et skjermbilde og lagrer det i Bilder-mappen ({save_dir}), "
                "samtidig som det kopieres til utklippstavlen."
            ),
            data={
                "ui_event": "capture_family_screenshot",
                "save_dir": str(save_dir),
            },
        )



INSTALLED_APPS_TIP_NO = (
    "Lurer du på hva et av programmene er? Bare spør meg, f.eks. «Hva er Audacity?» — "
    "eller skriv «Avinstaller [navn]» hvis du vil fjerne et program."
)


def _app_line_no(app) -> str:
    from platform_layer.installed_apps import format_size_kb_no

    size = format_size_kb_no(app.estimated_size_kb) or "størrelse ukjent"
    extra = [x for x in (size, app.publisher) if x]
    return f"• **{app.name}** ({', '.join(extra)})"


# Pagination words Gemini/users may wrongly put in "query"; they are never app names.
_BOGUS_QUERY_RE = re.compile(
    r"^(?:next|neste|page|side|all|alle|more|mer|flere|resten|rest)(?:[\s_\-]*\d+)?$"
    r"|^(?:next|page)[_\-]?\d+$|^\d+$"
)


def _int_param(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class ListInstalledAppsAction(BaseAction):
    """Level-1 read-only action: list user-installed programs with offset/limit pagination."""

    name = "list_installed_apps"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        query = str(params.get("query") or "").strip().lower()
        if _BOGUS_QUERY_RE.match(query):
            query = ""
        offset = max(0, _int_param(params.get("offset"), 0))
        limit = max(1, min(100, _int_param(params.get("limit"), 20)))
        apps = list(ctx.backend.list_installed_apps())
        if query:
            apps = [a for a in apps if query in a.name.lower() or query in a.publisher.lower()]
        total = len(apps)
        if not apps:
            msg = (f"Jeg fant ingen installerte programmer som passer med «{query}»." if query
                   else "Jeg fant ingen vanlige installerte programmer på PC-en.")
            return ActionResult(ok=True, message_no=msg, data={"count": 0})
        if offset >= total:
            return ActionResult(
                ok=True,
                message_no=(f"Det er bare {total} programmer i listen, så det er ingen flere å vise. "
                            "Skriv «Vis alle programmer» for å se hele listen."),
                data={"count": total, "offset": offset, "shown": 0},
            )
        page = apps[offset: offset + limit]
        what = f"programmer som passer med «{query}»" if query else "programmer"
        lines = [
            f"Viser {offset + 1}–{offset + len(page)} av {total} {what} (programmer med kjent størrelse "
            "vises øverst; mange spill og programmer oppgir ikke størrelse til Windows og ligger lenger "
            "ned i listen). Windows-deler og drivere er ikke tatt med:",
            "",
        ]
        lines += [_app_line_no(a) for a in page]
        remaining = total - (offset + len(page))
        if remaining > 0:
            lines.append(f"… og {remaining} til. Skriv «Vis de 20 neste» eller «Vis alle programmer» for å se resten.")
        lines += ["", INSTALLED_APPS_TIP_NO]
        return ActionResult(ok=True, message_no="\n".join(lines),
                            data={"count": total, "offset": offset, "shown": len(page)})


class UninstallAppAction(BaseAction):
    """Level-2 action: open an app's own interactive uninstaller after confirmation."""

    name = "uninstall_app"
    safety_level = 2

    _REFUSE_NO = (
        "Jeg fant ikke «{q}» blant de vanlige programmene du har installert. EnkelPC hjelper bare med å "
        "avinstallere vanlige programmer du selv har lastet ned – aldri Windows-deler, drivere eller "
        "systemprogrammer. Skriv «vis installerte programmer» for å se listen."
    )

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        from platform_layer.installed_apps import find_matching_apps, format_size_kb_no

        query = str(params.get("app_name") or "").strip()
        if not query:
            return ActionResult(ok=False, message_no="Hvilket program vil du avinstallere? Skriv f.eks. «Avinstaller Audacity».")
        matches = find_matching_apps(list(ctx.backend.list_installed_apps()), query)
        if not matches:
            return ActionResult(ok=False, is_warning=True, message_no=self._REFUSE_NO.format(q=query))
        if len(matches) > 1:
            lines = [f"Jeg fant flere programmer som passer med «{query}»:", ""]
            lines += [_app_line_no(a) for a in matches[:10]]
            lines += ["", "Skriv det nøyaktige navnet, f.eks. «Avinstaller " + matches[0].name + "»."]
            return ActionResult(ok=True, message_no="\n".join(lines))
        app = matches[0]
        if not confirmed:
            details = [f"Program: {app.name}"]
            if app.publisher:
                details.append(f"Utgiver: {app.publisher}")
            size = format_size_kb_no(app.estimated_size_kb)
            if size:
                details.append(f"Størrelse: ca. {size}")
            reassure = (
                f"Dette åpner Windows sin vanlige avinstallering for **{app.name}**. "
                "Ingen av dine egne dokumenter eller bilder slettes. "
                "Trykk **Ja** hvis du vil starte avinstalleringen."
            )
            body = "\n".join(details) + "\n\n" + reassure
            return ActionResult(
                ok=True,
                requires_confirmation=True,
                confirmation_title=f"Avinstallere {app.name}?",
                confirmation_prompt=body,
                pending_action=self.name,
                pending_params={"app_name": app.name},
                message_no=body,
            )
        outcome = ctx.backend.uninstall_app(app.name)
        mode = outcome.data.get("mode") if outcome.data else None
        if mode == "uninstaller":
            msg = (f"Jeg har åpnet avinstalleringen for **{app.name}**. Følg stegene i vinduet som kom opp "
                   "(det kan ligge bak EnkelPC). Du kan avbryte der hvis du ombestemmer deg.")
        elif mode == "settings" and outcome.ok:
            msg = (f"Jeg kunne ikke starte avinstalleringen direkte, så jeg har åpnet Windows sin side "
                   f"«Installerte apper». Finn **{app.name}** i listen, trykk på de tre prikkene ved siden av "
                   "og velg «Avinstaller».")
        else:
            return ActionResult(ok=False, is_warning=True,
                                message_no=f"Jeg fikk ikke startet avinstalleringen av {app.name}. {outcome.message_no}")
        return ActionResult(ok=True, message_no=msg, data={"mode": mode})


_MONTH_NAMES_NO: dict[int, str] = {
    1: "januar",
    2: "februar",
    3: "mars",
    4: "april",
    5: "mai",
    6: "juni",
    7: "juli",
    8: "august",
    9: "september",
    10: "oktober",
    11: "november",
    12: "desember",
}

_BOGUS_PHOTO_QUERY_RE = re.compile(
    r"^(?:next(?:[_\s-]?\d+)?|neste(?:[_\s-]?\d+)?|more|flere|all|alle|page\s*\d*|side\s*\d*|bilder|bildene|photos?)$",
    re.IGNORECASE,
)


def _opt_int_param(value: Any, min_val: int, max_val: int) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    if min_val <= n <= max_val:
        return n
    return None


def _describe_photo_period_no(
    *,
    year: int | None,
    year_from: int | None,
    year_to: int | None,
    month: int | None,
    month_from: int | None,
    month_to: int | None,
    query: str,
) -> str:
    parts: list[str] = []
    if month is not None:
        m_name = _MONTH_NAMES_NO.get(month, str(month))
        if year is not None:
            parts.append(f"fra {m_name} {year}")
        else:
            parts.append(f"fra {m_name}")
    elif month_from is not None and month_to is not None:
        m1 = _MONTH_NAMES_NO.get(month_from, str(month_from))
        m2 = _MONTH_NAMES_NO.get(month_to, str(month_to))
        if year is not None:
            parts.append(f"fra {m1}–{m2} {year}")
        else:
            parts.append(f"fra {m1}–{m2}")
    elif year is not None:
        parts.append(f"fra {year}")
    elif year_from is not None and year_to is not None:
        parts.append(f"fra {year_from}–{year_to}")
    elif year_from is not None:
        parts.append(f"fra {year_from} og nyere")
    elif year_to is not None:
        parts.append(f"fra {year_to} og eldre")

    if query:
        parts.append(f"som passer med «{query}»")

    return " ".join(parts) if parts else "i Bilder-mappen din"


class SearchPhotosAction(BaseAction):
    """Level-1 read-only action: search user photos by EXIF/fallback date with clickable thumbnails."""

    name = "search_photos"
    safety_level = 1

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        year = _opt_int_param(params.get("year"), 1980, 2035)
        year_from = _opt_int_param(params.get("year_from"), 1980, 2035)
        year_to = _opt_int_param(params.get("year_to"), 1980, 2035)
        month = _opt_int_param(params.get("month"), 1, 12)
        month_from = _opt_int_param(params.get("month_from"), 1, 12)
        month_to = _opt_int_param(params.get("month_to"), 1, 12)
        offset = max(0, _int_param(params.get("offset"), 0))
        limit = max(1, min(48, _int_param(params.get("limit"), 12)))

        query = str(params.get("query") or "").strip()
        if _BOGUS_PHOTO_QUERY_RE.match(query) or _BOGUS_QUERY_RE.match(query.lower()):
            query = ""
        # Hidden photos are only included when the request explicitly asked for them.
        include_hidden = _truthy_param(params.get("include_hidden"))

        res = ctx.backend.search_photos(
            year=year,
            year_from=year_from,
            year_to=year_to,
            month=month,
            month_from=month_from,
            month_to=month_to,
            query=query,
            offset=offset,
            limit=limit,
            include_hidden=include_hidden,
        )
        period_no = _describe_photo_period_no(
            year=year,
            year_from=year_from,
            year_to=year_to,
            month=month,
            month_from=month_from,
            month_to=month_to,
            query=query,
        )

        # Remember this search so a follow-up like "kopier dem til en egen mappe" knows which photos.
        from platform_layer import photo_search as _ps

        remembered: dict[str, Any] = {}
        for k, v in (
            ("year", year),
            ("year_from", year_from),
            ("year_to", year_to),
            ("month", month),
            ("month_from", month_from),
            ("month_to", month_to),
        ):
            if v is not None:
                remembered[k] = v
        if query:
            remembered["query"] = query
        if include_hidden:
            remembered["include_hidden"] = True

        if res.total_matches == 0:
            _ps.clear_last_photo_search()
            if res.scanned_count == 0:
                msg = (
                    f"Jeg fant ingen bilder i Bilder-mappen din ({res.root_folder}). "
                    "Hvis bildene ligger i en annen mappe, kan du prøve Filer-fanen."
                )
            else:
                msg = f"Jeg fant ingen bilder {period_no} i Bilder-mappen din."
                if res.available_years:
                    # Show ALL available years so the user never has to guess (no truncation with …).
                    years_str = ", ".join(str(y) for y in res.available_years)
                    msg += f"\n\nJeg fant bilder fra disse årene: **{years_str}**."
            return ActionResult(
                ok=True,
                message_no=msg,
                data={
                    "photos": [],
                    "total_matches": 0,
                    "offset": offset,
                    "limit": limit,
                    "root_folder": res.root_folder,
                    "available_years": res.available_years,
                },
            )

        if not res.items:
            return ActionResult(
                ok=True,
                message_no=(
                    f"Det var ingen flere bilder {period_no} "
                    f"(du har allerede sett alle {res.total_matches})."
                ),
                data={
                    "photos": [],
                    "total_matches": res.total_matches,
                    "offset": offset,
                    "limit": limit,
                    "root_folder": res.root_folder,
                },
            )

        _ps.remember_photo_search(
            root_folder=res.root_folder,
            filters=remembered,
            label=period_no,
            total_matches=res.total_matches,
        )

        start = offset + 1
        end = offset + len(res.items)
        noun = "bilde" if res.total_matches == 1 else "bilder"
        hidden_note = " inkludert skjulte bilder" if include_hidden else ""
        lines = [
            f"Fant **{res.total_matches}** {noun} {period_no}{hidden_note} (viser {start}–{end}). "
            "Klikk på et bilde for å åpne det i full størrelse."
        ]
        if res.cloud_only_count > 0:
            lines.append(
                f"({res.cloud_only_count} bilder i OneDrive ligger kun i skyen og ble ikke lastet ned.)"
            )

        search_params: dict[str, Any] = {}
        for k, v in (
            ("year", year),
            ("year_from", year_from),
            ("year_to", year_to),
            ("month", month),
            ("month_from", month_from),
            ("month_to", month_to),
        ):
            if v is not None:
                search_params[k] = v
        if query:
            search_params["query"] = query
        if include_hidden:
            search_params["include_hidden"] = True

        return ActionResult(
            ok=True,
            message_no="\n".join(lines),
            data={
                "photos": [m.to_dict() for m in res.items],
                "total_matches": res.total_matches,
                "offset": offset,
                "limit": limit,
                "root_folder": res.root_folder,
                "search_params": search_params,
            },
        )


_SEASON_MONTHS: dict[str, tuple[int, int]] = {
    "sommer": (6, 8), "sommeren": (6, 8), "summer": (6, 8),
    "vår": (3, 5), "våren": (3, 5), "var": (3, 5), "varen": (3, 5), "spring": (3, 5),
    "høst": (9, 11), "høsten": (9, 11), "host": (9, 11), "hosten": (9, 11), "autumn": (9, 11), "fall": (9, 11),
    "vinter": (12, 2), "vinteren": (12, 2), "winter": (12, 2),
}


def _format_mb_no(total_bytes: int) -> str:
    mb = total_bytes / (1024 * 1024)
    if 0 < mb < 0.1:
        return "under 0,1"
    text = f"{mb:.1f}".replace(".", ",")
    if text.endswith(",0"):
        text = text[:-2]
    return text


def _truthy_param(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("true", "1", "ja", "yes")


def _photos_noun(n: int) -> str:
    return "bilde" if n == 1 else "bilder"


class OrganizePhotosAction(BaseAction):
    """Level-2: copy (default) or move found photos into ONE subfolder inside Pictures.

    Never deletes, never overwrites, never writes outside the Pictures folder.
    """

    name = "organize_photos"
    safety_level = 2

    @staticmethod
    def _normalize_mode(value: Any) -> str:
        mode = str(value or "copy").strip().lower()
        return "move" if mode in ("move", "flytt", "flytte") else "copy"

    @staticmethod
    def _filters_from_params(params: dict[str, Any]) -> dict[str, Any]:
        filters: dict[str, Any] = {}
        for key, lo, hi in (
            ("year", 1980, 2035),
            ("year_from", 1980, 2035),
            ("year_to", 1980, 2035),
            ("month", 1, 12),
            ("month_from", 1, 12),
            ("month_to", 1, 12),
        ):
            v = _opt_int_param(params.get(key), lo, hi)
            if v is not None:
                filters[key] = v
        season = str(params.get("season") or "").strip().lower()
        if season in _SEASON_MONTHS and "month" not in filters and "month_from" not in filters:
            filters["month_from"], filters["month_to"] = _SEASON_MONTHS[season]
        query = str(params.get("query") or "").strip()
        if query and not (_BOGUS_PHOTO_QUERY_RE.match(query) or _BOGUS_QUERY_RE.match(query.lower())):
            filters["query"] = query
        if _truthy_param(params.get("include_hidden")):
            filters["include_hidden"] = True
        return filters

    def execute(self, params: dict[str, Any], ctx: ActionContext, confirmed: bool = False) -> ActionResult:
        from platform_layer import photo_search as ps

        mode = self._normalize_mode(params.get("mode"))
        verb_inf = "flytte" if mode == "move" else "kopiere"
        pictures_root = Path(ctx.backend.get_known_folder("pictures"))

        filters = self._filters_from_params(params)
        source_label = ""
        last = ps.get_last_photo_search()
        if not filters and last and os_path_same(last.get("root_folder", ""), pictures_root):
            # Follow-up like "kopier dem ...": reuse the filters of the latest photo search.
            filters = dict(last.get("filters") or {})
            source_label = str(last.get("label") or "")
            if not filters:
                # The last search had no filters at all -> it covered every photo in Pictures.
                filters = {"all": True}

        if not filters:
            return ActionResult(
                ok=True,
                message_no=(
                    f"Hvilke bilder vil du {verb_inf}? Søk først etter bildene, for eksempel "
                    "«finn alle bilder fra 2015», og si så «kopier dem til en egen mappe for 2015». "
                    "Du kan også si for eksempel «kopier bildene fra 2015 til en mappe som heter 2015»."
                ),
            )

        if not source_label:
            source_label = _describe_photo_period_no(
                year=filters.get("year"),
                year_from=filters.get("year_from"),
                year_to=filters.get("year_to"),
                month=filters.get("month"),
                month_from=filters.get("month_from"),
                month_to=filters.get("month_to"),
                query=str(filters.get("query") or ""),
            )

        folder_raw = str(params.get("folder_name") or params.get("folder") or "").strip()
        if not folder_raw:
            if filters.get("year") is not None:
                folder_raw = str(filters["year"])
            elif last and not params.get("folder_name"):
                last_year = (last.get("filters") or {}).get("year")
                last_filters = {k: v for k, v in (last.get("filters") or {}).items() if k != "include_hidden"}
                if last_year is not None and {k: v for k, v in filters.items() if k != "include_hidden"} == last_filters:
                    folder_raw = str(last_year)
        if not folder_raw:
            return ActionResult(
                ok=True,
                message_no=(
                    f"Hva skal mappen hete? Si for eksempel «{verb_inf} dem til en mappe som heter Ferie»."
                ),
            )

        dest = ps.resolve_pictures_subfolder(pictures_root, folder_raw)
        if dest is None:
            return ActionResult(
                ok=False,
                message_no=(
                    f"Jeg kan ikke bruke «{folder_raw}» som mappenavn. Velg et enkelt navn uten "
                    "skråstrek eller spesialtegn, for eksempel «2015» eller «Ferie 2015». "
                    "Mappen lages alltid inne i Bilder-mappen din."
                ),
                is_warning=True,
            )
        folder_name = dest.name

        photos = ps.collect_all_matching_photos(
            pictures_root,
            **{k: v for k, v in filters.items() if k not in ("all", "include_hidden")},
            include_hidden=bool(filters.get("include_hidden")),
        )
        if not photos:
            return ActionResult(
                ok=True,
                message_no=(
                    f"Jeg fant ingen bilder {source_label} i Bilder-mappen din, så det er ingenting å {verb_inf}."
                ),
            )

        plan = ps.plan_photo_organize(photos, pictures_root, folder_name, mode=mode)
        if plan is None:
            return ActionResult(ok=False, message_no="Jeg klarte ikke å lage en trygg plan for mappen.", is_warning=True)

        n = len(plan.actionable)
        rel_folder = f"Bilder\\{folder_name}"

        if n == 0:
            if plan.already_in_dest and not plan.cloud_only:
                all_n = len(plan.already_in_dest)
                return ActionResult(
                    ok=True,
                    message_no=(
                        f"Alle de {all_n} bildene {source_label} ligger allerede i mappen `{rel_folder}`. "
                        "Ingenting trenger å endres."
                        if all_n != 1
                        else f"Bildet ligger allerede i mappen `{rel_folder}`. Ingenting trenger å endres."
                    ),
                )
            if plan.cloud_only:
                return ActionResult(
                    ok=True,
                    message_no=(
                        f"Bildene {source_label} ligger bare i OneDrive-skyen og er ikke lastet ned til PC-en, "
                        f"så jeg kan ikke {verb_inf} dem nå."
                    ),
                )
            return ActionResult(
                ok=True,
                message_no=f"Jeg fant ingen bilder {source_label} som jeg kan {verb_inf}.",
            )

        notes: list[str] = []
        if plan.already_in_dest:
            k = len(plan.already_in_dest)
            notes.append(
                f"{k} {_photos_noun(k)} ligger allerede i mappen og blir ikke rørt."
                if k != 1
                else "1 bilde ligger allerede i mappen og blir ikke rørt."
            )
        if plan.cloud_only:
            k = len(plan.cloud_only)
            notes.append(
                f"{k} {_photos_noun(k)} ligger bare i OneDrive-skyen og hoppes over."
            )

        if not confirmed:
            if mode == "move":
                prompt = (
                    f"Vil du **flytte** {n} {_photos_noun(n)} til mappen `{rel_folder}`? "
                    "Bildene flyttes ut av sine gamle mapper (ingen duplikater og ingenting slettes)."
                )
                title = f"Flytte {n} {_photos_noun(n)} til {folder_name}?"
            else:
                prompt = (
                    f"Vil du **kopiere** {n} {_photos_noun(n)} til mappen `{rel_folder}` "
                    f"(ca. {_format_mb_no(plan.total_bytes)} MB ekstra plass)? "
                    "Originalbildene blir liggende der de er."
                )
                title = f"Kopiere {n} {_photos_noun(n)} til {folder_name}?"
            if notes:
                prompt += "\n\n" + " ".join(notes)
            pending = {k: v for k, v in filters.items() if k != "all"}
            pending["folder_name"] = folder_name
            pending["mode"] = mode
            return ActionResult(
                ok=True,
                message_no=prompt + "\n\nTrykk **Ja** for å fortsette, eller **Nei** for å avbryte.",
                requires_confirmation=True,
                confirmation_title=title,
                confirmation_prompt=prompt,
                pending_action=self.name,
                pending_params=pending,
                data={"organize_plan": {"count": n, "mode": mode, "folder": folder_name, "total_bytes": plan.total_bytes}},
            )

        summary = ps.execute_photo_organize(plan)
        done = int(summary["copied_or_moved"])
        errors = list(summary["errors"])
        lines: list[str] = []
        if done:
            if mode == "move":
                lines.append(
                    f"Ferdig! Jeg flyttet **{done}** {_photos_noun(done)} til mappen `{rel_folder}`. "
                    "Ingenting ble slettet."
                )
            else:
                lines.append(
                    f"Ferdig! Jeg kopierte **{done}** {_photos_noun(done)} til mappen `{rel_folder}`. "
                    "Originalbildene ligger fortsatt der de var."
                )
            try:
                outcome = ctx.backend.open_folder(plan.dest_dir, label=folder_name)
                if getattr(outcome, "ok", False):
                    lines.append("Jeg åpnet mappen for deg.")
            except Exception:
                pass
        else:
            lines.append(f"Jeg klarte dessverre ikke å {verb_inf} bildene til `{rel_folder}`.")
        skipped_cloud = int(summary["cloud_only_skipped"])
        if summary["already_in_dest"]:
            k = int(summary["already_in_dest"])
            lines.append(f"{k} {_photos_noun(k)} lå allerede i mappen.")
        if skipped_cloud:
            lines.append(f"{skipped_cloud} {_photos_noun(skipped_cloud)} i OneDrive-skyen ble hoppet over.")
        if errors:
            lines.append(f"{len(errors)} {_photos_noun(len(errors))} kunne ikke behandles.")
        return ActionResult(
            ok=done > 0,
            message_no=" ".join(lines),
            is_warning=done == 0,
            data={"organize_summary": {k: v for k, v in summary.items() if k != "results"}, "dest_dir": str(plan.dest_dir)},
        )


def os_path_same(a: Any, b: Any) -> bool:
    import os

    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except (OSError, RuntimeError, ValueError):
        return str(a) == str(b)
