"""Safe in-app .env key store for EnkelPC.

Lets the user enter the Gemini API key, the Discord bug-report webhook and the GitHub
update repository from Settings. Existing lines and comments are preserved, writes are
atomic, and os.environ is updated immediately so no restart is needed.

load_env_status only returns booleans and the non-secret repository name; raw
secrets are never returned for display.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

GEMINI_KEY_NAME = "GEMINI_API_KEY"
WEBHOOK_KEY_NAME = "BUG_REPORT_WEBHOOK_URL"
UPDATE_REPO_KEY_NAME = "UPDATE_GITHUB_REPO"

_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_WEBHOOK_RE = re.compile(r"^https://(?:canary\.|ptb\.)?(?:discord|discordapp)\.com/api/webhooks/\d+/[A-Za-z0-9_-]+/?$")


def _strip_value(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    # Drop inline comments only when the value is unquoted and separated by whitespace.
    return re.split(r"\s+#", value, maxsplit=1)[0].strip()


def read_env_file(env_path: Path) -> dict[str, str]:
    """Parse key/value pairs from an .env file (missing file -> empty dict)."""
    values: dict[str, str] = {}
    path = Path(env_path)
    if not path.is_file():
        return values
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return values
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE_RE.match(raw_line)
        if match:
            values[match.group(1)] = _strip_value(match.group(2))
    return values


def load_env_status(env_path: Path) -> dict[str, object]:
    """Return which secrets are configured (booleans) and the non-secret update repo.

    The .env file is checked first; values already present in os.environ also count.
    """
    values = read_env_file(env_path)

    def _get(name: str) -> str:
        return (values.get(name) or os.environ.get(name, "") or "").strip()

    return {
        "has_gemini_key": bool(_get(GEMINI_KEY_NAME)),
        "has_webhook_url": bool(_get(WEBHOOK_KEY_NAME)),
        "update_repo": _get(UPDATE_REPO_KEY_NAME),
    }


def validate_gemini_key(value: str) -> str | None:
    """Return a Norwegian error message, or None when the key looks usable."""
    if any(ch.isspace() for ch in value):
        return "Gemini-nøkkelen inneholder mellomrom. Kopier hele nøkkelen på nytt."
    if len(value) < 10:
        return "Gemini-nøkkelen ser for kort ut. Kopier hele nøkkelen på nytt."
    return None


def validate_webhook_url(value: str) -> str | None:
    if not _WEBHOOK_RE.match(value):
        return "Webhook-adressen ser ikke ut som en Discord-webhook (den skal starte med https://discord.com/api/webhooks/)."
    return None


def normalize_repo(value: str) -> str:
    """Accept 'owner/repo' or a full GitHub URL and return 'owner/repo'."""
    repo = value.strip().rstrip("/")
    repo = re.sub(r"^https?://(www\.)?github\.com/", "", repo, flags=re.IGNORECASE)
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return repo


def validate_update_repo(value: str) -> str | None:
    if value and not _REPO_RE.match(value):
        return "GitHub-repoet må skrives som brukernavn/enkelpc."
    return None


def _format_line(name: str, value: str) -> str:
    if value and (value != value.strip() or "#" in value or '"' in value):
        value = '"' + value.replace('"', "") + '"'
    return f"{name}={value}"


def write_env_updates(env_path: Path, updates: dict[str, str]) -> None:
    """Write key updates into the .env file atomically, preserving all other lines."""
    path = Path(env_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if path.is_file():
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        match = _LINE_RE.match(line)
        if match and match.group(1) in updates:
            name = match.group(1)
            if name in remaining:
                new_lines.append(_format_line(name, remaining.pop(name)))
            # Drop duplicate later definitions of the same key.
            continue
        new_lines.append(line)
    for name, value in remaining.items():
        new_lines.append(_format_line(name, value))
    content = "\n".join(new_lines) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_env_values(
    env_path: Path,
    gemini_api_key: str | None = None,
    webhook_url: str | None = None,
    update_repo: str | None = None,
) -> dict[str, object]:
    """Save provided values (None or blank secret = keep existing) and update os.environ.

    update_repo may be an empty string to clear the repository.
    Returns the new status dict, or raises ValueError with a Norwegian message.
    """
    updates: dict[str, str] = {}

    if gemini_api_key is not None and gemini_api_key.strip():
        key = gemini_api_key.strip()
        error = validate_gemini_key(key)
        if error:
            raise ValueError(error)
        updates[GEMINI_KEY_NAME] = key

    if webhook_url is not None and webhook_url.strip():
        url = webhook_url.strip()
        error = validate_webhook_url(url)
        if error:
            raise ValueError(error)
        updates[WEBHOOK_KEY_NAME] = url

    if update_repo is not None:
        repo = normalize_repo(update_repo)
        error = validate_update_repo(repo)
        if error:
            raise ValueError(error)
        updates[UPDATE_REPO_KEY_NAME] = repo

    if updates:
        write_env_updates(env_path, updates)
        for name, value in updates.items():
            os.environ[name] = value
    return load_env_status(env_path)
