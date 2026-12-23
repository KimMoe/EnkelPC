"""Safe PC cleanup helpers (Part 1): Recycle Bin, user temp files, old installers in Downloads.

Strict safety rules:
- Never touches the registry, browser profiles/cookies, documents, photos or installed programs.
- Never follows symlinks or directory junctions.
- Only top-level .exe/.msi files in Downloads older than the age limit are removed.
- Locked/in-use files are skipped silently.
"""

from __future__ import annotations

import os
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

INSTALLER_EXTENSIONS: frozenset[str] = frozenset({".exe", ".msi"})
PROTECTED_TEMP_PREFIXES: tuple[str, ...] = ("enkelpc_play_", "enkelpc_rec_")
DEFAULT_INSTALLER_MIN_AGE_DAYS = 30


@dataclass
class CleanupScanReport:
    """Read-only preview of what the safe cleanup would remove."""

    recycle_bin_items: int = 0
    recycle_bin_bytes: int = 0
    temp_files: int = 0
    temp_bytes: int = 0
    old_installer_paths: list[str] = field(default_factory=list)
    old_installer_bytes: int = 0

    @property
    def old_installer_count(self) -> int:
        return len(self.old_installer_paths)

    @property
    def total_bytes(self) -> int:
        return self.recycle_bin_bytes + self.temp_bytes + self.old_installer_bytes

    @property
    def total_items(self) -> int:
        return self.recycle_bin_items + self.temp_files + self.old_installer_count


@dataclass
class CleanupResult:
    """Outcome of a safe cleanup run."""

    ok: bool = True
    freed_bytes: int = 0
    removed_items: int = 0
    skipped_in_use: int = 0
    temp_removed: int = 0
    temp_freed_bytes: int = 0
    installers_removed: int = 0
    installers_freed_bytes: int = 0
    recycle_bin_items: int = 0
    recycle_bin_bytes: int = 0
    recycle_bin_ok: bool = True
    removed_dirs: int = 0


def _is_link_or_junction(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        isjunction = getattr(os.path, "isjunction", None)
        if isjunction is not None and isjunction(path):
            return True
        st = os.lstat(path)
        # Windows reparse points (junctions, mount points, OneDrive placeholders)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return True
    except OSError:
        return True
    return False


def _is_protected_temp_name(name: str) -> bool:
    lower = name.lower()
    return lower.startswith(PROTECTED_TEMP_PREFIXES)


def _iter_temp_files(temp_dir: Path):
    """Yield (path, size) for regular, non-link, non-protected files under temp_dir."""
    for root, dirs, files in os.walk(str(temp_dir), topdown=True, followlinks=False, onerror=lambda e: None):
        dirs[:] = [d for d in dirs if not _is_link_or_junction(os.path.join(root, d))]
        for name in files:
            if _is_protected_temp_name(name):
                continue
            full = os.path.join(root, name)
            try:
                if _is_link_or_junction(full):
                    continue
                st = os.lstat(full)
                if not stat.S_ISREG(st.st_mode):
                    continue
                yield full, int(st.st_size)
            except OSError:
                continue


def _is_old_installer(full: str, cutoff: float) -> tuple[bool, int]:
    name = os.path.basename(full)
    if os.path.splitext(name)[1].lower() not in INSTALLER_EXTENSIONS:
        return False, 0
    try:
        if _is_link_or_junction(full):
            return False, 0
        st = os.lstat(full)
        if not stat.S_ISREG(st.st_mode):
            return False, 0
        if st.st_mtime >= cutoff:
            return False, 0
        return True, int(st.st_size)
    except OSError:
        return False, 0


def _iter_old_installers(downloads_dir: Path, min_age_days: int):
    """Yield (path, size) for top-level old .exe/.msi files only (never subfolders)."""
    cutoff = time.time() - max(1, int(min_age_days)) * 86400
    try:
        entries = list(os.scandir(str(downloads_dir)))
    except OSError:
        return
    for entry in entries:
        ok, size = _is_old_installer(entry.path, cutoff)
        if ok:
            yield entry.path, size


def _valid_dir(path: Path | None) -> Path | None:
    if path is None:
        return None
    p = Path(path)
    try:
        if _is_link_or_junction(str(p)) or not p.is_dir():
            return None
    except OSError:
        return None
    return p


def scan_cleanup_dirs(temp_dir: Path | None, downloads_dir: Path | None,
                      installer_min_age_days: int = DEFAULT_INSTALLER_MIN_AGE_DAYS) -> CleanupScanReport:
    """Read-only scan of temp + Downloads (no Recycle Bin)."""
    report = CleanupScanReport()
    t = _valid_dir(temp_dir)
    if t is not None:
        for _path, size in _iter_temp_files(t):
            report.temp_files += 1
            report.temp_bytes += size
    d = _valid_dir(downloads_dir)
    if d is not None:
        for path, size in _iter_old_installers(d, installer_min_age_days):
            report.old_installer_paths.append(path)
            report.old_installer_bytes += size
    report.old_installer_paths.sort(key=lambda p: os.path.basename(p).lower())
    return report


def clean_cleanup_dirs(temp_dir: Path | None, downloads_dir: Path | None,
                       installer_min_age_days: int = DEFAULT_INSTALLER_MIN_AGE_DAYS) -> CleanupResult:
    """Delete safe temp files and old top-level installers (no Recycle Bin)."""
    result = CleanupResult()
    t = _valid_dir(temp_dir)
    if t is not None:
        for path, size in list(_iter_temp_files(t)):
            try:
                if _is_link_or_junction(path):
                    continue
                os.unlink(path)
                result.temp_removed += 1
                result.temp_freed_bytes += size
            except OSError:
                result.skipped_in_use += 1
        # Remove empty subdirectories bottom-up; never temp root, never links/junctions
        root_str = os.path.normcase(os.path.abspath(str(t)))
        for root, dirs, _files in os.walk(str(t), topdown=False, followlinks=False, onerror=lambda e: None):
            for d in dirs:
                full = os.path.join(root, d)
                if os.path.normcase(os.path.abspath(full)) == root_str:
                    continue
                if _is_link_or_junction(full):
                    continue
                try:
                    os.rmdir(full)  # only succeeds when empty
                    result.removed_dirs += 1
                except OSError:
                    pass
    d = _valid_dir(downloads_dir)
    if d is not None:
        cutoff = time.time() - max(1, int(installer_min_age_days)) * 86400
        for path, _size in list(_iter_old_installers(d, installer_min_age_days)):
            ok, size = _is_old_installer(path, cutoff)  # re-verify right before unlinking
            if not ok or os.path.dirname(os.path.abspath(path)) != os.path.abspath(str(d)):
                continue
            try:
                os.unlink(path)
                result.installers_removed += 1
                result.installers_freed_bytes += size
            except OSError:
                result.skipped_in_use += 1
    result.freed_bytes = result.temp_freed_bytes + result.installers_freed_bytes
    result.removed_items = result.temp_removed + result.installers_removed
    return result


def default_temp_dir() -> Path:
    return Path(tempfile.gettempdir())
