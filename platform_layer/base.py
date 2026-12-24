"""Abstract platform backend interface and shared data models for EnkelPC."""

from __future__ import annotations

import os
import time
from collections import deque
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

_IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic"})
_DOC_EXTS: frozenset[str] = frozenset(
    {".doc", ".docx", ".txt", ".md", ".odt", ".rtf", ".xlsx", ".xls", ".csv", ".pptx"}
)
_SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        "windows",
        "program files",
        "program files (x86)",
        "programdata",
        "$recycle.bin",
        "system volume information",
        "appdata",
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "recovery",
        "perflogs",
        "msocache",
        "intel",
        "amd",
        "nvidia",
        "$windows.~bt",
        "$windows.~ws",
        "config.msi",
        "boot",
        "windowsapps",
    }
)


@dataclass
class DiskInfo:
    """Represents a fixed local drive and its storage usage."""

    drive: str        # e.g. "C:"
    root_path: str    # e.g. "C:\\"
    label: str        # Volume label, e.g. "Windows" or ""
    free_gb: float
    total_gb: float

    @property
    def used_gb(self) -> float:
        return max(0.0, round(self.total_gb - self.free_gb, 1))

    @property
    def used_percent(self) -> int:
        if self.total_gb <= 0:
            return 0
        return max(0, min(100, int((self.used_gb / self.total_gb) * 100)))

    @property
    def display_name(self) -> str:
        return f"{self.drive} ({self.label})" if self.label else self.drive


@dataclass
class PrinterStatus:
    """Summary of the default or available physical printer."""

    name: str
    state_no: str
    jobs: int = 0
    is_ready: bool = True
    details_no: str = ""


@dataclass
class WifiStatus:
    """Summary of the current Wi-Fi connection and saved profiles."""

    connected: bool
    ssid: str
    signal_percent: int
    saved_profiles: list[str] = field(default_factory=list)
    visible_networks: list[str] = field(default_factory=list)
    details_no: str = ""
    band: str = ""  # e.g. "5 GHz" / "2,4 GHz" when Windows reports it
    radio_state: str = "unknown"  # "on" | "off" | "disabled" | "no_adapter" | "denied" | "unknown"


@dataclass
class SystemStatus:
    """Compact PC status shown in the live status strip."""

    wifi_label: str
    wifi_ok: bool
    disk_free_gb: float
    disk_total_gb: float
    printer_label: str
    printer_ok: bool
    volume_percent: int
    muted: bool = False
    disks: list[DiskInfo] = field(default_factory=list)


@dataclass
class FileEntry:
    """Represents a user file discovered during search or disk overview."""

    name: str
    path: str
    folder_label: str
    size_bytes: int
    modified_ts: float
    extension: str



@dataclass
class AudioOutputDevice:
    """Represents an active audio playback (output) device."""

    device_id: str
    name: str
    is_default: bool = False
    form_factor: str = "unknown"



PROTECTED_SYSTEM_PROCESSES: frozenset[str] = frozenset(
    {
        "explorer.exe",
        "dwm.exe",
        "csrss.exe",
        "svchost.exe",
        "lsass.exe",
        "winlogon.exe",
        "taskmgr.exe",
        "searchhost.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
        "textinputhost.exe",
        "applicationframehost.exe",
        "systemsettings.exe",
        "smss.exe",
        "wininit.exe",
        "services.exe",
        "system",
        "idle",
        "fontdrvhost.exe",
        "sihost.exe",
        "ctfmon.exe",
        "runtimebroker.exe",
    }
)


@dataclass
class RunningAppInfo:
    """Represents a visible top-level user application window."""

    pid: int
    process_name: str
    window_title: str
    responding: bool = True


@dataclass
class RecycleBinStatus:
    """Represents the current item count and total size of the Recycle Bin."""

    item_count: int
    size_bytes: int


def format_bytes_no(size_bytes: int) -> str:
    """Format byte counts in Norwegian with decimal comma (e.g. '245,3 MB')."""
    size = max(0, int(size_bytes))
    if size < 1024:
        return f"{size} B"
    kb = size / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f}".replace(".", ",") + " KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f}".replace(".", ",") + " MB"
    gb = mb / 1024.0
    return f"{gb:.1f}".replace(".", ",") + " GB"


@dataclass
class ActionOutcome:
    """Result returned by backend operations."""

    ok: bool
    message_no: str
    data: dict[str, object] = field(default_factory=dict)


def format_gb_no(value: float, decimals: int = 1) -> str:
    """Format gigabytes with Norwegian decimal comma."""
    if decimals == 0:
        return f"{value:.0f}"
    return f"{value:.{decimals}f}".replace(".", ",")


# Browsers block external edge:// / chrome:// launches (verified on Edge 159), so EnkelPC only explains where passwords are.
BROWSER_PASSWORDS_GUIDE_NO = (
    "Du finner lagrede passord og brukernavn i nettleseren din:\n"
    "• **Microsoft Edge:** Klikk på de tre prikkene (…) øverst til høyre → Innstillinger → Passord og autofyll → Passord.\n"
    "• **Google Chrome:** Klikk på de tre prikkene (⋮) øverst til høyre → Passord og autofyll → Google Passordbehandling.\n"
    "• **Firefox:** Klikk på menyen (☰) øverst til høyre → Passord.\n"
    "Windows kan be om PIN-koden din for å vise selve passordene. "
    "EnkelPC lagrer aldri passord selv, og du skal aldri skrive passord her i chatten."
)


class PlatformBackend(ABC):
    """Platform abstraction separating Windows 11 APIs from Linux/test mocks."""

    @property
    @abstractmethod
    def is_mock(self) -> bool:
        """Return True when running on the mock/demo backend."""

    def create_desktop_shortcut(self) -> tuple[bool, str]:
        """Create (or update) the EnkelPC shortcut on the user's Desktop."""
        return False, "Snarvei på skrivebordet kan bare lages på Windows."

    def has_desktop_shortcut(self) -> bool:
        """Return True when EnkelPC.lnk already exists on the Desktop."""
        return False

    @abstractmethod
    def get_known_folder(self, folder_key: str) -> Path:
        """Return the resolved path for pictures/documents/downloads/desktop/music/videos."""

    @abstractmethod
    def get_all_disks(self) -> list[DiskInfo]:
        """Return all fixed local drives with volume labels and free/total space."""

    @abstractmethod
    def open_url(self, url: str) -> ActionOutcome:
        """Open a validated https/http URL in the user's default browser."""

    @abstractmethod
    def open_setting(self, uri: str, label: str = "") -> ActionOutcome:
        """Open a Windows ms-settings: URI."""

    def open_file(self, path: Path) -> ActionOutcome:
        """Open a local file with the default system viewer."""
        return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne {path.name}.")

    @abstractmethod
    def open_folder(self, path: Path, label: str = "") -> ActionOutcome:
        """Open a folder in Explorer."""

    @abstractmethod
    def reveal_in_folder(self, file_path: Path) -> ActionOutcome:
        """Open Explorer with the given file highlighted."""

    @abstractmethod
    def launch_app(self, target: str, label: str = "") -> ActionOutcome:
        """Launch an allowlisted app or Start Menu shortcut."""

    @abstractmethod
    def get_system_status(self) -> SystemStatus:
        """Return compact live status for Wi-Fi, all fixed disks, printer, and sound."""

    @abstractmethod
    def get_printer_status(self) -> PrinterStatus:
        """Return detailed physical printer status."""

    @abstractmethod
    def open_printer_queue(self) -> ActionOutcome:
        """Open the Windows Printers & Scanners settings view."""

    @abstractmethod
    def print_text_file(self, file_path: Path) -> ActionOutcome:
        """Send a text file to the default printer after explicit confirmation."""

    @abstractmethod
    def get_wifi_status(self) -> WifiStatus:
        """Return current Wi-Fi status, saved profiles, and visible networks."""

    @abstractmethod
    def plan_wifi_switch(self, target_ssid: str) -> ActionOutcome:
        """Validate whether target_ssid is a saved, visible Wi-Fi profile."""

    @abstractmethod
    def connect_wifi(self, target_ssid: str, force: bool = False) -> ActionOutcome:
        """Connect to a saved Wi-Fi profile (never exposing credentials).

        force=True skips the "target not visible in the cached scan" check, for automatic
        reconnect attempts to saved profiles when the scan list is empty or stale.
        """

    def scan_visible_wifi_networks(self) -> list:
        """Visible Wi-Fi networks with signal/band (VisibleNetwork objects).

        Default: plain names from get_wifi_status(), without signal or band information.
        """
        from platform_layer.wifi_select import VisibleNetwork

        return [VisibleNetwork(ssid=n) for n in self.get_wifi_status().visible_networks]

    def request_wifi_scan(self) -> bool:
        """Ask the Wi-Fi adapter to scan for nearby networks now (asynchronous, read-only).

        'netsh wlan show networks' only returns the cached scan list, which can be incomplete
        or empty shortly after a disconnect. Default: not supported.
        """
        return False

    def get_last_used_wifi_profile(self) -> str:
        """Name of the most recently connected saved Wi-Fi profile ('' when unknown)."""
        return ""

    def get_wifi_radio_state(self) -> str:
        """Return the Wi-Fi radio state: on / off / disabled / no_adapter / denied / unknown."""
        return "unknown"

    def turn_on_wifi_radio(self) -> ActionOutcome:
        """Switch the Wi-Fi radio on (never off). Default: not supported on this platform."""
        return ActionOutcome(
            ok=False,
            message_no="Jeg kan ikke slå på Wi-Fi automatisk på denne maskinen.",
            data={"state": "unknown"},
        )

    @abstractmethod
    def set_volume(self, mode: str, level: int | None = None) -> ActionOutcome:
        """Adjust system volume: mode in {'up', 'down', 'mute', 'unmute', 'set'}."""

    @abstractmethod
    def list_audio_output_devices(self) -> list[AudioOutputDevice]:
        """Return all active audio playback (output) devices, marking the current default."""

    @abstractmethod
    def set_default_audio_output(self, device_id: str) -> ActionOutcome:
        """Set the default audio playback device by device_id."""

    @abstractmethod
    def power_action(self, mode: str) -> ActionOutcome:
        """Execute a confirmed power action: 'sleep', 'restart', 'shutdown', or 'lock'."""

    @abstractmethod
    def install_winget_app(self, winget_id: str, label: str) -> ActionOutcome:
        """Install an allowlisted app via winget after confirmation."""

    @abstractmethod
    def list_user_window_apps(self) -> list[RunningAppInfo]:
        """Return visible top-level user application windows (non-responding first)."""

    @abstractmethod
    def close_app_process(self, pid: int, force: bool = False) -> ActionOutcome:
        """Close a user application process by PID (never EnkelPC or protected Windows processes)."""

    @abstractmethod
    def get_recycle_bin_status(self) -> RecycleBinStatus:
        """Return item count and byte size currently in the Recycle Bin."""

    @abstractmethod
    def empty_recycle_bin(self) -> ActionOutcome:
        """Permanently empty the Recycle Bin after explicit user confirmation."""

    def search_photos(
        self,
        *,
        year: int | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        month: int | None = None,
        month_from: int | None = None,
        month_to: int | None = None,
        query: str = "",
        offset: int = 0,
        limit: int = 12,
        include_hidden: bool = False,
    ):
        """Search photos in the user's Pictures folder by date/EXIF metadata (read-only).

        Hidden/system photos are skipped unless include_hidden is True.
        """
        from platform_layer.photo_search import search_photos_by_date

        return search_photos_by_date(
            self.get_known_folder("pictures"),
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

    def list_installed_apps(self) -> list:
        """Return safe user-installed apps (read-only). Default: none."""
        return []

    def _launch_uninstaller(self, argv: list[str]) -> None:
        """Start an interactive uninstaller from a pre-validated argv (never via a shell)."""
        raise NotImplementedError

    def uninstall_app(self, app_name: str) -> ActionOutcome:
        """Open the app's own interactive uninstaller, or Windows «Installerte apper» as fallback."""
        from platform_layer.installed_apps import APPS_SETTINGS_URI, build_safe_uninstall_argv

        wanted = (app_name or "").strip().lower()
        app = next((a for a in self.list_installed_apps() if a.name.lower() == wanted), None)
        if app is None:
            return ActionOutcome(False, "Fant ikke programmet blant vanlige installerte programmer.",
                                 data={"mode": "not_found"})
        argv = build_safe_uninstall_argv(app)
        if argv:
            try:
                self._launch_uninstaller(argv)
                return ActionOutcome(True, f"Åpnet avinstalleringen for {app.name}.",
                                     data={"mode": "uninstaller", "argv": argv})
            except Exception:
                pass
        outcome = self.open_setting(APPS_SETTINGS_URI, "Installerte apper")
        return ActionOutcome(bool(outcome.ok), outcome.message_no, data={"mode": "settings"})

    def scan_safe_cleanup(self, temp_dir=None, downloads_dir=None, installer_min_age_days: int = 30):
        """Read-only preview of the safe cleanup (Recycle Bin, user temp, old Downloads installers)."""
        from platform_layer.cleanup import default_temp_dir, scan_cleanup_dirs

        temp = Path(temp_dir) if temp_dir is not None else default_temp_dir()
        if downloads_dir is None:
            try:
                downloads_dir = self.get_known_folder("downloads")
            except Exception:
                downloads_dir = None
        report = scan_cleanup_dirs(temp, downloads_dir, installer_min_age_days)
        try:
            rb = self.get_recycle_bin_status()
            report.recycle_bin_items = max(0, int(rb.item_count))
            report.recycle_bin_bytes = max(0, int(rb.size_bytes))
        except Exception:
            pass
        return report

    def run_safe_cleanup(self, temp_dir=None, downloads_dir=None, installer_min_age_days: int = 30):
        """Delete only safe items: temp files, old top-level installers, and empty the Recycle Bin."""
        from platform_layer.cleanup import clean_cleanup_dirs, default_temp_dir

        temp = Path(temp_dir) if temp_dir is not None else default_temp_dir()
        if downloads_dir is None:
            try:
                downloads_dir = self.get_known_folder("downloads")
            except Exception:
                downloads_dir = None
        result = clean_cleanup_dirs(temp, downloads_dir, installer_min_age_days)
        try:
            rb = self.get_recycle_bin_status()
            if rb.item_count > 0 or rb.size_bytes > 0:
                outcome = self.empty_recycle_bin()
                result.recycle_bin_ok = bool(outcome.ok)
                if outcome.ok:
                    result.recycle_bin_items = max(0, int(rb.item_count))
                    result.recycle_bin_bytes = max(0, int(rb.size_bytes))
        except Exception:
            result.recycle_bin_ok = False
        result.freed_bytes += result.recycle_bin_bytes
        result.removed_items += result.recycle_bin_items
        result.ok = True
        return result

    @abstractmethod
    def register_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> tuple[bool, str]:
        """Register Ctrl+Shift+Space globally on Windows (graceful no-op on Linux)."""

    @abstractmethod
    def unregister_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> None:
        """Unregister the global hotkey if registered."""

    @staticmethod
    def _matches_filters(name: str, ext: str, query_lower: str, category: str) -> bool:
        if query_lower and query_lower not in name.lower():
            return False
        if category == "pdf" and ext != ".pdf":
            return False
        if category == "images" and ext not in _IMAGE_EXTS:
            return False
        if category == "docs" and ext not in _DOC_EXTS and ext != ".pdf":
            return False
        return True

    def _extra_user_root_candidates(self) -> list[tuple[Path, str]]:
        """Extra user folders to search (e.g. OneDrive fallbacks). Backends may override."""
        return []

    def _user_search_roots(self) -> list[tuple[Path, str]]:
        """Return the user's Known Folders plus non-duplicate OneDrive/local fallbacks."""
        candidates: list[tuple[Path, str]] = []
        for key, label in (
            ("documents", "Dokumenter"),
            ("downloads", "Nedlastinger"),
            ("pictures", "Bilder"),
            ("desktop", "Skrivebord"),
        ):
            try:
                candidates.append((self.get_known_folder(key), label))
            except Exception:
                continue
        candidates.extend(self._extra_user_root_candidates())

        roots: list[tuple[Path, str]] = []
        seen: set[str] = set()
        for path, label in candidates:
            try:
                if not path.is_dir():
                    continue
                key = os.path.normcase(os.path.realpath(path))
            except OSError:
                continue
            if key in seen:
                continue
            seen.add(key)
            roots.append((path, label))
        return roots

    def _walk_root_safely(
        self,
        root: Path,
        drive_prefix: str,
        query_lower: str,
        category: str,
        seen_paths: set[str],
        results: list[FileEntry],
        *,
        max_depth: int = 4,
        max_dirs: int = 1500,
        max_candidates: int = 600,
        deadline: float | None = None,
        visited_dirs: set[str] | None = None,
    ) -> None:
        """Breadth-first walk of a root, skipping OS/cache folders and honoring time/depth limits.

        max_candidates is an absolute cap on len(results); only matching files are appended.
        Directory links/junctions are not followed (follow_symlinks=False), and visited real
        paths are tracked so the same folder is never scanned twice.
        """
        try:
            if not root.is_dir():
                return
        except OSError:
            return

        if visited_dirs is None:
            visited_dirs = set()
        root_str = str(root)
        dirs_scanned = 0
        queue: deque[tuple[str, int]] = deque([(root_str, 0)])

        while queue:
            if deadline is not None and time.monotonic() > deadline:
                break
            if dirs_scanned >= max_dirs or len(results) >= max_candidates:
                break
            current_dir, depth = queue.popleft()
            try:
                real_key = os.path.normcase(os.path.realpath(current_dir))
            except OSError:
                continue
            if real_key in visited_dirs:
                continue
            visited_dirs.add(real_key)
            dirs_scanned += 1
            try:
                with os.scandir(current_dir) as it:
                    entries = list(it)
            except OSError:
                continue

            for entry in entries:
                if deadline is not None and time.monotonic() > deadline:
                    break
                name = entry.name
                if name.startswith(".") or name.startswith("$"):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if depth < max_depth and name.lower() not in _SKIP_DIR_NAMES:
                            queue.append((entry.path, depth + 1))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if not self._matches_filters(name, ext, query_lower, category):
                        continue
                    resolved = os.path.normcase(os.path.abspath(entry.path))
                    if resolved in seen_paths:
                        continue
                    seen_paths.add(resolved)
                    st = entry.stat(follow_symlinks=False)
                    rel_parent = os.path.relpath(current_dir, root_str)
                    if rel_parent in (".", ""):
                        folder_label = drive_prefix
                    else:
                        short_rel = rel_parent.replace("/", "\\")
                        if len(short_rel) > 36:
                            short_rel = "…" + short_rel[-35:]
                        folder_label = f"{drive_prefix} · {short_rel}"
                    results.append(
                        FileEntry(
                            name=name,
                            path=entry.path,
                            folder_label=folder_label,
                            size_bytes=st.st_size,
                            modified_ts=st.st_mtime,
                            extension=ext,
                        )
                    )
                    if len(results) >= max_candidates:
                        break
                except OSError:
                    continue

    @staticmethod
    def _is_on_root(folder: Path, root: str) -> bool:
        folder_drive = os.path.splitdrive(str(folder))[0]
        root_drive = os.path.splitdrive(root)[0]
        if folder_drive or root_drive:
            return folder_drive.lower() == root_drive.lower()
        try:
            Path(os.path.realpath(folder)).relative_to(os.path.realpath(root))
            return True
        except ValueError:
            return False

    def _scan_user_roots(
        self,
        q: str,
        category: str,
        seen_paths: set[str],
        results: list[FileEntry],
        visited_dirs: set[str],
        *,
        drive_filter: str | None = None,
        budget_s: float = 3.0,
    ) -> None:
        deadline = time.monotonic() + budget_s
        for folder, label in self._user_search_roots():
            if drive_filter is not None and not self._is_on_root(folder, drive_filter):
                continue
            self._walk_root_safely(
                folder,
                label,
                q,
                category,
                seen_paths,
                results,
                max_depth=12,
                max_dirs=4000,
                max_candidates=len(results) + 3000,
                deadline=deadline,
                visited_dirs=visited_dirs,
            )

    def search_files(
        self,
        query: str = "",
        category: str = "all",
        sort_by: str = "recent",
        limit: int = 60,
        scope: str = "known",
    ) -> list[FileEntry]:
        """Search user files in Known Folders ('known'), all fixed disks ('all_disks'), or a specific drive root.

        Known Folders (incl. OneDrive) are always scanned first and recursively, so user files are
        never starved by system folders on the drive scans.
        """
        q = query.strip().lower()
        results: list[FileEntry] = []
        seen_paths: set[str] = set()
        visited_dirs: set[str] = set()

        if scope == "known" or not scope:
            self._scan_user_roots(q, category, seen_paths, results, visited_dirs, budget_s=3.0)
        elif scope == "all_disks":
            self._scan_user_roots(q, category, seen_paths, results, visited_dirs, budget_s=2.5)
            deadline = time.monotonic() + 4.0
            for disk in self.get_all_disks():
                self._walk_root_safely(
                    Path(disk.root_path),
                    disk.drive,
                    q,
                    category,
                    seen_paths,
                    results,
                    max_depth=6,
                    max_dirs=1500,
                    max_candidates=len(results) + 600,
                    deadline=deadline,
                    visited_dirs=visited_dirs,
                )
        else:
            disks = self.get_all_disks()
            matched_disk = next(
                (d for d in disks if d.root_path.lower() == scope.lower() or d.drive.lower() == scope.lower()),
                None,
            )
            root_path = Path(matched_disk.root_path) if matched_disk else Path(scope)
            drive_prefix = matched_disk.drive if matched_disk else str(root_path)
            self._scan_user_roots(
                q, category, seen_paths, results, visited_dirs, drive_filter=str(root_path), budget_s=2.5
            )
            deadline = time.monotonic() + 3.5
            self._walk_root_safely(
                root_path,
                drive_prefix,
                q,
                category,
                seen_paths,
                results,
                max_depth=6,
                max_dirs=2000,
                max_candidates=len(results) + 600,
                deadline=deadline,
                visited_dirs=visited_dirs,
            )

        if sort_by == "largest":
            results.sort(key=lambda e: e.size_bytes, reverse=True)
        else:
            results.sort(key=lambda e: e.modified_ts, reverse=True)
        return results[:limit]
