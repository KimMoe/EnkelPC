"""Privacy-safe bug report builder for EnkelPC (no keys, passwords, user names or emails)."""

from __future__ import annotations

import os
import platform
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from config.paths import find_voice_dirs, is_frozen
from config.settings import APP_VERSION, load_user_prefs

VOICE_MODEL_REL = Path("data") / "voices" / "no_NO-talesyntese-medium.onnx"
LOG_REL = Path("data") / "enkelpc.log"
MAILTO_MAX_LEN = 1600


def _voice_installed(app_root: Path) -> bool:
    """Return True when the Piper voice exists in the app folder or any known voices folder."""
    candidates = [Path(app_root) / VOICE_MODEL_REL]
    try:
        from config.paths import get_app_home

        # Only consult the real user/bundled voice folders for the real app home
        # (callers may pass a temporary root, e.g. in tests).
        if Path(app_root).resolve() == get_app_home().resolve():
            candidates += [d / VOICE_MODEL_REL.name for d in find_voice_dirs()]
    except Exception:  # noqa: BLE001
        pass
    return any(c.exists() for c in candidates)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"https://(?:discord|discordapp)\.com/api/webhooks/\d+/[^\s'\"]+"), "<SKJULT_WEBHOOK_URL>"),
    (re.compile(r"(?i)\b(BUG_REPORT_WEBHOOK_URL)\s*[:=]\s*[^\s,'\"]+"), r"\1=<SKJULT>"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "<SKJULT_API_NØKKEL>"),
    (re.compile(r"sk-[0-9A-Za-z\-_]{16,}"), "<SKJULT_API_NØKKEL>"),
    (re.compile(r"(?i)\b(GEMINI_API_KEY|OPENAI_API_KEY|API_KEY|TOKEN|SECRET|PASSWORD)\s*[:=]\s*[^\s,'\"]+"), r"\1=<SKJULT>"),
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*"), "Bearer <SKJULT>"),
    (re.compile(r"(?i)([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\s'\"]+)"), r"\1<bruker>"),
    (re.compile(r"(/home/)([^/\s'\"]+)"), r"\1<bruker>"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<e-post>"),
]


def sanitize_report_text(text: str) -> str:
    """Remove secrets, user names in profile paths and email addresses.

    Secrets (configured AI key, key=... query parameters, x-goog-api-key, Google keys,
    Bearer tokens, Discord webhooks) are removed by the central redaction function first.
    """
    from config.redaction import redact_secrets

    out = redact_secrets(text or "")
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    # Also hide the current login name if it appears anywhere else.
    for var in ("USERNAME", "USER"):
        name = os.environ.get(var, "")
        if len(name) >= 3 and name.lower() not in {"root", "user", "admin", "bruker"}:
            out = re.sub(re.escape(name), "<bruker>", out, flags=re.IGNORECASE)
    return out


def _pyside_version() -> str:
    try:
        import PySide6

        return str(PySide6.__version__)
    except Exception:  # noqa: BLE001
        return "ukjent"


def _read_log_lines(path: Path) -> list[str]:
    """Read a log file as lines; return [] when missing or unreadable."""
    try:
        if not path.is_file():
            return []
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _log_tail(path: Path, max_lines: int) -> str:
    """Return the last *max_lines* log lines.

    The log is rotated (enkelpc.log, enkelpc.log.1, enkelpc.log.2). When the current
    file has fewer than *max_lines* lines (e.g. just after a rotation), older lines
    are taken from the rotated files, newest backup first.
    """
    path = Path(path)
    rotated = [path.with_name(path.name + f".{i}") for i in (1, 2)]
    if not path.exists() and not any(p.exists() for p in rotated):
        return "(ingen loggfil funnet)"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
    except OSError as exc:
        lines = []
        if not any(p.exists() for p in rotated):
            return f"(kunne ikke lese loggen: {exc})"
    if len(lines) < max_lines:
        for old_path in rotated:
            if len(lines) >= max_lines:
                break
            older = _read_log_lines(old_path)
            if older:
                lines = older[-(max_lines - len(lines)):] + lines
    return "\n".join(lines[-max_lines:]) if lines else "(loggen er tom)"


def build_bug_report(app_root: Path, user_note: str = "", error_traceback: str = "", max_log_lines: int = 120) -> str:
    """Assemble a sanitized plain-text bug report."""
    app_root = Path(app_root)
    try:
        prefs = load_user_prefs(app_root / "data" / "user_prefs.json")
    except Exception:  # noqa: BLE001
        prefs = {}
    parts = [
        "=== EnkelPC feilrapport ===",
        f"Versjon: {APP_VERSION}",
        f"Tidspunkt: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"System: {platform.platform()}",
        f"Python: {sys.version.split()[0]}",
        f"PySide6: {_pyside_version()}",
        f"AI-leverandør: {os.environ.get('AI_PROVIDER', 'gemini') or 'gemini'}",
        f"AI-modell: {os.environ.get('GEMINI_MODEL', 'standard') or 'standard'}",
        f"Norsk stemme (Piper): {'installert' if _voice_installed(app_root) else 'mangler'}",
        f"Kjøremodus: {'installert versjon (EnkelPC.exe)' if is_frozen() else 'kildekode'}",
        f"Stor tekst: {bool(prefs.get('large_text', False))}",
        f"Tema: {prefs.get('theme', 'light')}",
        f"Kom i gang fullført: {bool(prefs.get('onboarding_completed', False))}",
    ]
    note = (user_note or "").strip()
    parts += ["", "--- Hva brukeren prøvde å gjøre ---", note or "(ikke oppgitt)"]
    if (error_traceback or "").strip():
        parts += ["", "--- Feilmelding ---", error_traceback.strip()]
    parts += ["", f"--- Siste {max_log_lines} linjer av loggen ---", _log_tail(app_root / LOG_REL, max_log_lines)]
    return sanitize_report_text("\n".join(parts) + "\n")


WEBHOOK_OK_MSG = "Takk! Feilrapporten er sendt."
WEBHOOK_FAIL_MSG = (
    "Kunne ikke sende akkurat nå (sjekk internettforbindelsen). "
    "Rapporten er lagret på PC-en, og du kan også trykke Kopier."
)


def get_bug_report_webhook_url() -> str:
    return os.getenv("BUG_REPORT_WEBHOOK_URL", "").strip()


def send_bug_report_webhook(
    report_text: str,
    webhook_url: str,
    app_version: str = APP_VERSION,
    user_note: str = "",
    timeout_seconds: int = 15,
) -> tuple[bool, str]:
    """Post a short summary plus the full sanitized report as a .txt attachment. Never logs the URL."""
    if not (webhook_url or "").startswith("https://"):
        return False, WEBHOOK_FAIL_MSG
    now = datetime.now()
    lines = [
        f"**EnkelPC feilrapport (v{app_version})**",
        f"Tidspunkt: {now.strftime('%Y-%m-%d %H:%M:%S')}",
        f"System: {platform.platform()}",
    ]
    note = sanitize_report_text((user_note or "").strip())
    if note:
        lines.append(f"Notat: {note[:1200]}")
    summary = "\n".join(lines)[:1800]
    filename = f"EnkelPC-feilrapport_{now.strftime('%Y-%m-%d_%H-%M-%S')}.txt"
    try:
        import requests

        resp = requests.post(
            webhook_url,
            data={"content": summary},
            files={"file": (filename, sanitize_report_text(report_text or "").encode("utf-8"), "text/plain; charset=utf-8")},
            timeout=timeout_seconds,
        )
        status = int(getattr(resp, "status_code", 0))
    except Exception as exc:  # noqa: BLE001
        _safe_log(f"Bug report webhook failed: {type(exc).__name__}")
        return False, WEBHOOK_FAIL_MSG
    if 200 <= status < 300:
        _safe_log("Bug report webhook sent")
        return True, WEBHOOK_OK_MSG
    _safe_log(f"Bug report webhook HTTP {status}")
    return False, WEBHOOK_FAIL_MSG


def _safe_log(msg: str) -> None:
    try:
        from config.settings import get_logger

        get_logger().info(msg)
    except Exception:  # noqa: BLE001
        pass


def save_bug_report(report_text: str, reports_dir: Path) -> Path:
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = reports_dir / f"EnkelPC-feilrapport_{stamp}.txt"
    n = 1
    while path.exists():
        n += 1
        path = reports_dir / f"EnkelPC-feilrapport_{stamp}_{n}.txt"
    path.write_text(report_text, encoding="utf-8")
    return path


def build_mailto_url(report_text: str, saved_path: Path | None = None, app_version: str = APP_VERSION) -> str:
    """Build a mailto: URL whose total length stays within MAILTO_MAX_LEN."""
    subject = quote(f"EnkelPC feilrapport (versjon {app_version})")
    prefix = f"mailto:?subject={subject}&body="
    body = report_text or ""
    full = prefix + quote(body)
    if len(full) <= MAILTO_MAX_LEN:
        return full
    note = "\n\n[Rapporten er forkortet. Hele rapporten er lagret"
    note += f" i filen: {sanitize_report_text(str(saved_path))}]" if saved_path else ". Lim inn med Ctrl + V for hele teksten.]"
    note_enc = quote(note)
    budget = MAILTO_MAX_LEN - len(prefix) - len(note_enc)
    lo, hi = 0, len(body)
    while lo < hi:  # largest prefix of body that fits when encoded
        mid = (lo + hi + 1) // 2
        if len(quote(body[:mid])) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return prefix + quote(body[:lo]) + note_enc
