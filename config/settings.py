"""Configuration, user preferences, routines, pinned Home shortcuts, and logging for EnkelPC."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
from pathlib import Path
from typing import Any

from config.paths import get_bundle_root, get_env_file_path, get_user_data_dir

# Read-only bundled files live in the bundle root; writable runtime files live in the user data dir.
# In source mode both point to the repository folder (unchanged behaviour).
PROJECT_ROOT = get_bundle_root()
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = get_user_data_dir()
CATALOG_PATH = CONFIG_DIR / "catalog.json"
DEFAULT_ROUTINES_PATH = CONFIG_DIR / "routines.json"
USER_PREFS_PATH = DATA_DIR / "user_prefs.json"
USER_ROUTINES_PATH = DATA_DIR / "routines.json"
LOG_PATH = DATA_DIR / "enkelpc.log"
PINNED_SHORTCUTS_PATH = DATA_DIR / "pinned_shortcuts.json"
# Log rotation: enkelpc.log plus at most 2 old files (enkelpc.log.1, enkelpc.log.2), ~1 MB each.
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 2
MAX_PINNED_SHORTCUTS = 6
_PIN_LABEL_MAX = 34

APP_VERSION = "0.9.1"

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

# GitHub repository ("owner/repo") used by "Se etter oppdatering".
# Used when UPDATE_GITHUB_REPO is not set or is empty in .env; a custom value in .env overrides it.
DEFAULT_UPDATE_GITHUB_REPO = "KimMoe/EnkelPC"

DEFAULT_USER_PREFS: dict[str, Any] = {
    "theme": "light",
    "large_text": False,
    "text_scale": 1.0,
    "hotkey_enabled": True,
    "email": "outlook_web",
    "bank": "sparebank1",
    "onboarding_completed": False,
}

ACTION_SAFETY_LEVELS: dict[str, int] = {
    "open_url": 1,
    "pay_bills": 1,
    "open_setting": 1,
    "open_folder": 1,
    "launch_app": 1,
    "audio_control": 1,
    "switch_audio_output": 1,
    "printer_help": 1,
    "network_help": 1,
    "turn_on_wifi": 1,
    "system_status": 1,
    "find_files": 1,
    "scam_check": 1,
    "remote_access_warning": 1,
    "save_preference": 1,
    "run_routine": 1,
    "screenshot_for_family": 1,
    "switch_wifi": 2,
    "install_app": 2,
    "power_action": 2,
    "print_document": 2,
    "close_hung_app": 2,
    "empty_recycle_bin": 2,
    "cleanup_pc": 2,
    "list_installed_apps": 1,
    "search_photos": 1,
    "organize_photos": 2,
    "uninstall_app": 2,
}

ALLOWED_ROUTINE_ACTIONS: frozenset[str] = frozenset({
    "open_url",
    "open_folder",
    "open_setting",
    "launch_app",
    "audio_control",
    "switch_audio_output",
})

_env_loaded = False
_logger: logging.Logger | None = None


class _SafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """RotatingFileHandler that never loses the log stream when rotation fails.

    On Windows, renaming the log fails if another EnkelPC process (or antivirus)
    keeps the file open. The base class would then leave the stream closed until
    the next record; here the current file is reopened right away so logging
    continues, and the record is still written by emit().
    """

    def doRollover(self) -> None:  # noqa: N802 - logging API name
        try:
            super().doRollover()
        except OSError:
            if self.stream is None and not self.delay:
                try:
                    self.stream = self._open()
                except OSError:
                    pass


def ensure_data_dir() -> Path:
    """Create the runtime data directory if it does not exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def get_logger() -> logging.Logger:
    """Return a configured file logger writing to data/enkelpc.log (rotated at ~1 MB, 2 backups)."""
    global _logger
    if _logger is not None:
        return _logger

    ensure_data_dir()
    logger = logging.getLogger("enkelpc")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = _SafeRotatingFileHandler(
            LOG_PATH,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    # Central secret redaction: every record (messages, args, tracebacks) is scrubbed.
    from config.redaction import RedactingFormatter, install_redaction

    install_redaction(logger)
    for handler in logger.handlers:
        if not isinstance(handler.formatter, RedactingFormatter):  # pragma: no cover - safety net
            handler.setFormatter(RedactingFormatter("%(asctime)s [%(levelname)s] %(message)s"))
    _logger = logger
    return logger


def _parse_env_file_fallback(env_path: Path) -> None:
    """Minimal stdlib .env loader used when python-dotenv is not installed."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        return


def load_env(env_path: Path | None = None) -> None:
    """Load optional .env settings without ever failing if the file is absent."""
    global _env_loaded
    if _env_loaded and env_path is None:
        return
    target = env_path or get_env_file_path()
    if target.is_file():
        try:
            from dotenv import load_dotenv  # type: ignore[import-not-found]
            load_dotenv(dotenv_path=target, override=False)
        except Exception:
            _parse_env_file_fallback(target)
    if env_path is None:
        _env_loaded = True


def get_gemini_api_key() -> str:
    """Return the configured Gemini API key, or an empty string if unset."""
    load_env()
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_gemini_model() -> str:
    """Return the configured Gemini model name."""
    load_env()
    return os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL


def has_gemini_key() -> bool:
    """Return True when a Gemini API key is configured."""
    return bool(get_gemini_api_key())


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    """Load the allowlisted catalog from config/catalog.json."""
    target = path or CATALOG_PATH
    with target.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("catalog.json must contain a JSON object.")
    return data


def load_user_prefs(path: Path | None = None) -> dict[str, Any]:
    """Load user preferences merged with safe defaults."""
    target = path or USER_PREFS_PATH
    prefs = dict(DEFAULT_USER_PREFS)
    raw_data: dict[str, Any] = {}
    if target.is_file():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw_data = raw
                prefs.update(raw)
        except (OSError, ValueError):
            get_logger().warning("Could not parse user_prefs.json; using defaults.")
    prefs["theme"] = "dark" if prefs.get("theme") == "dark" else "light"
    if "large_text" in raw_data:
        prefs["large_text"] = bool(raw_data.get("large_text", False))
    elif "simple_mode" in raw_data:
        prefs["large_text"] = bool(raw_data.get("simple_mode", False))
    else:
        prefs["large_text"] = bool(prefs.get("large_text", False))
    prefs.pop("simple_mode", None)
    prefs["hotkey_enabled"] = bool(prefs.get("hotkey_enabled", True))
    prefs["onboarding_completed"] = bool(prefs.get("onboarding_completed", False))
    try:
        scale = float(prefs.get("text_scale", 1.0))
    except (TypeError, ValueError):
        scale = 1.0
    prefs["text_scale"] = max(0.9, min(1.8, scale))
    return prefs


def save_user_prefs(prefs: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Persist user preferences to data/user_prefs.json."""
    target = path or USER_PREFS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    merged = dict(DEFAULT_USER_PREFS)
    merged.update(prefs)
    merged["theme"] = "dark" if merged.get("theme") == "dark" else "light"
    if "large_text" in prefs:
        merged["large_text"] = bool(prefs.get("large_text", False))
    elif "simple_mode" in prefs:
        merged["large_text"] = bool(prefs.get("simple_mode", False))
    else:
        merged["large_text"] = bool(merged.get("large_text", False))
    merged.pop("simple_mode", None)
    merged["hotkey_enabled"] = bool(merged.get("hotkey_enabled", True))
    merged["onboarding_completed"] = bool(merged.get("onboarding_completed", False))
    target.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged


def validate_routine(routine: dict[str, Any]) -> tuple[bool, str]:
    """Validate that a routine only contains safe, reversible Level-1 actions."""
    if not isinstance(routine, dict):
        return False, "Rutinen må være et gyldig objekt."
    name = str(routine.get("name") or "").strip()
    if not name:
        return False, "Rutinen må ha et navn."
    steps = routine.get("steps")
    if not isinstance(steps, list) or not steps:
        return False, "Rutinen må ha minst ett steg."
    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            return False, f"Steg {idx} har ugyldig format."
        action = str(step.get("action") or "").strip()
        if action not in ALLOWED_ROUTINE_ACTIONS:
            return (
                False,
                f"Handlingen «{action}» er ikke tillatt i 1-klikks rutiner. "
                "Kun trygge handlinger uten endringer i filer eller strøm tillates.",
            )
        params = step.get("params")
        if not isinstance(params, dict):
            return False, f"Steg {idx} mangler innstillinger."
    return True, ""


def load_routines(path: Path | None = None) -> list[dict[str, Any]]:
    """Load routines from data/routines.json, falling back to config/routines.json."""
    target = path or USER_ROUTINES_PATH
    source = target if target.is_file() else DEFAULT_ROUTINES_PATH
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = []
    routines: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            ok, _ = validate_routine(item)
            if ok:
                routines.append(item)
    return routines


def save_routines(routines: list[dict[str, Any]], path: Path | None = None) -> list[dict[str, Any]]:
    """Validate and persist routines to data/routines.json."""
    validated: list[dict[str, Any]] = []
    for item in routines:
        ok, err = validate_routine(item)
        if not ok:
            raise ValueError(err)
        validated.append(item)
    target = path or USER_ROUTINES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(validated, ensure_ascii=False, indent=2), encoding="utf-8")
    return validated


# --- Pinned Home shortcuts ("Fest på Hjem") ---
def _normalize_query(query: str) -> str:
    return " ".join(str(query or "").split()).casefold()


def make_pin_label(query: str) -> str:
    """Build a short, friendly button label from the user's own words."""
    text = " ".join(str(query or "").split())
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    if len(text) > _PIN_LABEL_MAX:
        text = text[: _PIN_LABEL_MAX - 1].rstrip() + "…"
    return text


def _sanitize_pins(items: Any) -> list[dict[str, str]]:
    clean: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(items, list):
        return clean
    for item in items:
        if not isinstance(item, dict):
            continue
        query = " ".join(str(item.get("query") or "").split())
        key = _normalize_query(query)
        if not key or key in seen:
            continue
        seen.add(key)
        label = str(item.get("label") or "").strip() or make_pin_label(query)
        clean.append({"label": make_pin_label(label), "query": query})
        if len(clean) >= MAX_PINNED_SHORTCUTS:
            break
    return clean


def load_pinned_shortcuts(path: Path | None = None) -> list[dict[str, str]]:
    target = path or PINNED_SHORTCUTS_PATH
    if not target.is_file():
        return []
    try:
        return _sanitize_pins(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def save_pinned_shortcuts(items: list[dict[str, str]], path: Path | None = None) -> list[dict[str, str]]:
    target = path or PINNED_SHORTCUTS_PATH
    clean = _sanitize_pins(items)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean


def is_query_pinned(query: str, items: list[dict[str, str]]) -> bool:
    key = _normalize_query(query)
    return bool(key) and any(_normalize_query(i.get("query", "")) == key for i in items)


def pin_shortcut(query: str, path: Path | None = None) -> tuple[list[dict[str, str]], bool]:
    """Pin a query. Returns (items, added); added is False if duplicate, empty, or the list is full."""
    items = load_pinned_shortcuts(path)
    clean_query = " ".join(str(query or "").split())
    if not clean_query or is_query_pinned(clean_query, items) or len(items) >= MAX_PINNED_SHORTCUTS:
        return items, False
    items.append({"label": make_pin_label(clean_query), "query": clean_query})
    return save_pinned_shortcuts(items, path), True


def unpin_shortcut(query: str, path: Path | None = None) -> list[dict[str, str]]:
    key = _normalize_query(query)
    items = [i for i in load_pinned_shortcuts(path) if _normalize_query(i.get("query", "")) != key]
    return save_pinned_shortcuts(items, path)



def get_update_github_repo() -> str:
    """Return the GitHub repository (owner/repo) for update checks.

    A non-empty UPDATE_GITHUB_REPO (from .env or the environment) wins; otherwise the
    built-in default DEFAULT_UPDATE_GITHUB_REPO is used.
    """
    load_env()
    return os.getenv("UPDATE_GITHUB_REPO", DEFAULT_UPDATE_GITHUB_REPO).strip() or DEFAULT_UPDATE_GITHUB_REPO
