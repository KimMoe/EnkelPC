"""1-click updater for EnkelPC via GitHub Releases.

Checks the latest GitHub release of the configured repository, compares versions and
downloads the EnkelPC-Setup*.exe installer to a temporary folder (streamed, atomic rename).
All network problems produce calm Norwegian messages instead of exceptions.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from config.settings import APP_VERSION

GITHUB_API_LATEST = "https://api.github.com/repos/{repo}/releases/latest"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ALLOWED_DOWNLOAD_HOSTS = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

MSG_NOT_CONFIGURED = (
    "Oppdateringer er ikke satt opp ennå. Legg inn GitHub-repoet under "
    "«AI-nøkkel og feilrapport» i Innstillinger."
)
MSG_OFFLINE = "Jeg fikk ikke kontakt med oppdateringstjenesten. Sjekk internettforbindelsen og prøv igjen senere."
MSG_RATE_LIMIT = "Oppdateringstjenesten er opptatt akkurat nå. Prøv igjen om en liten stund."
MSG_NOT_FOUND = "Fant ingen utgitt versjon av EnkelPC å sammenligne med ennå."
MSG_UP_TO_DATE = "Du har den nyeste versjonen av EnkelPC ({version})."
MSG_AVAILABLE = "Ny versjon {version} er klar!"
MSG_NO_INSTALLER = "Den nye versjonen er ikke klar for nedlasting ennå. Prøv igjen senere."
MSG_DOWNLOAD_FAILED = "Kunne ikke laste ned oppdateringen. Sjekk internettforbindelsen og prøv igjen senere."


@dataclass
class UpdateCheckResult:
    ok: bool
    update_available: bool = False
    latest_version: str = ""
    download_url: str = ""
    asset_name: str = ""
    message_no: str = ""
    release_notes: str = ""


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse 'v0.9.1', '0.9.1', '1.0.0' (pre-release suffixes ignored) into an int tuple."""
    text = (version_str or "").strip()
    text = re.sub(r"^[vV]", "", text)
    text = re.split(r"[-+\s]", text, maxsplit=1)[0]
    parts: list[int] = []
    for piece in text.split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        parts.append(int(match.group(0)))
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts) if parts else (0,)


def is_newer_version(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    width = max(len(a), len(b))
    a = a + (0,) * (width - len(a))
    b = b + (0,) * (width - len(b))
    return a > b


def _pick_installer_asset(assets: list[dict]) -> tuple[str, str]:
    exe_assets = [a for a in assets if isinstance(a, dict) and str(a.get("name", "")).lower().endswith(".exe")]
    preferred = [a for a in exe_assets if str(a.get("name", "")).lower().startswith("enkelpc-setup")]
    chosen = (preferred or exe_assets or [None])[0]
    if not chosen:
        return "", ""
    return str(chosen.get("browser_download_url", "") or ""), str(chosen.get("name", "") or "")


def check_github_release(repo: str, current_version: str = APP_VERSION, timeout_seconds: int = 10) -> UpdateCheckResult:
    """Check GitHub Releases for a newer EnkelPC version."""
    import requests

    repo = (repo or "").strip().strip("/")
    if not repo or not _REPO_RE.match(repo):
        return UpdateCheckResult(ok=False, message_no=MSG_NOT_CONFIGURED)
    url = GITHUB_API_LATEST.format(repo=repo)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"EnkelPC/{current_version}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=timeout_seconds)
    except Exception:  # noqa: BLE001
        return UpdateCheckResult(ok=False, message_no=MSG_OFFLINE)

    status = getattr(resp, "status_code", 0)
    if status in (403, 429):
        return UpdateCheckResult(ok=False, message_no=MSG_RATE_LIMIT)
    if status == 404:
        return UpdateCheckResult(ok=False, message_no=MSG_NOT_FOUND)
    if status != 200:
        return UpdateCheckResult(ok=False, message_no=MSG_OFFLINE)
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return UpdateCheckResult(ok=False, message_no=MSG_OFFLINE)
    if not isinstance(data, dict):
        return UpdateCheckResult(ok=False, message_no=MSG_OFFLINE)

    tag = str(data.get("tag_name", "") or data.get("name", "") or "").strip()
    latest = re.sub(r"^[vV]", "", tag)
    notes = str(data.get("body", "") or "")
    download_url, asset_name = _pick_installer_asset(list(data.get("assets") or []))

    if not is_newer_version(tag, current_version):
        return UpdateCheckResult(
            ok=True,
            update_available=False,
            latest_version=latest,
            message_no=MSG_UP_TO_DATE.format(version=current_version),
            release_notes=notes,
        )
    if not download_url:
        return UpdateCheckResult(
            ok=True,
            update_available=False,
            latest_version=latest,
            message_no=MSG_NO_INSTALLER,
            release_notes=notes,
        )
    return UpdateCheckResult(
        ok=True,
        update_available=True,
        latest_version=latest,
        download_url=download_url,
        asset_name=asset_name,
        message_no=MSG_AVAILABLE.format(version=latest),
        release_notes=notes,
    )


def is_safe_download_url(download_url: str) -> bool:
    """Only allow https downloads from GitHub hosts."""
    try:
        parsed = urlparse(download_url or "")
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (host in _ALLOWED_DOWNLOAD_HOSTS or host.endswith(".githubusercontent.com"))


def download_update_installer(download_url: str, dest_dir: Path | None = None, timeout_seconds: int = 60) -> Path:
    """Download the installer .exe over https to a temp dir using streaming + atomic rename."""
    import requests

    if not is_safe_download_url(download_url):
        raise ValueError(MSG_DOWNLOAD_FAILED)
    target_dir = Path(dest_dir) if dest_dir is not None else Path(tempfile.gettempdir()) / "EnkelPC-oppdatering"
    target_dir.mkdir(parents=True, exist_ok=True)
    name = Path(urlparse(download_url).path).name or "EnkelPC-Setup.exe"
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    if not name.lower().endswith(".exe"):
        name += ".exe"
    final_path = target_dir / name
    part_path = target_dir / (name + ".part")
    try:
        with requests.get(
            download_url,
            stream=True,
            timeout=timeout_seconds,
            headers={"User-Agent": f"EnkelPC/{APP_VERSION}"},
        ) as resp:
            resp.raise_for_status()
            with open(part_path, "wb") as out:
                for block in resp.iter_content(chunk_size=1024 * 256):
                    if block:
                        out.write(block)
        with open(part_path, "rb") as check:
            magic = check.read(2)
        if magic != b"MZ":
            raise ValueError("Downloaded file is not a Windows executable")
        os.replace(part_path, final_path)
    except Exception as exc:  # noqa: BLE001
        try:
            part_path.unlink()
        except OSError:
            pass
        raise RuntimeError(MSG_DOWNLOAD_FAILED) from exc
    return final_path
