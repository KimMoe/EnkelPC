"""Date-based photo search with EXIF metadata reading and OneDrive cloud-only protection."""

from __future__ import annotations

import ctypes
import os
import shutil
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from PIL import Image
except ImportError:  # pragma: no cover - Pillow is optional at import time
    Image = None  # type: ignore[assignment]

PHOTO_EXTENSIONS: frozenset[str] = frozenset({
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".heic",
})

# Windows file attribute flags indicating OneDrive cloud-only (unhydrated) placeholders.
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_CLOUD_ONLY_MASK = (
    FILE_ATTRIBUTE_OFFLINE
    | FILE_ATTRIBUTE_RECALL_ON_OPEN
    | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

# Windows attributes that mark hidden/system files and folders (skipped unless the user asks).
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
_HIDDEN_MASK = FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM


def is_hidden_or_system(path: str | Path) -> bool:
    """Return True if *path* is marked hidden or system on Windows (always False elsewhere)."""
    if sys.platform != "win32":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))  # type: ignore[attr-defined]
    except Exception:
        return False
    if attrs == _INVALID_FILE_ATTRIBUTES:
        return False
    return bool(attrs & _HIDDEN_MASK)


def wants_hidden_photos(text: str) -> bool:
    """True only when the user explicitly asks for hidden photos ("skjult"/"skjulte"/"skjulte")."""
    import re as _re

    return bool(_re.search(r"skjult(?:e)?", str(text or "").lower()))

_EXIF_SUBIFD_TAG = 0x8769
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_DATETIME = 306

_EXIF_DATE_RE = re.compile(r"(\d{4})[:\-/](\d{2})[:\-/](\d{2})")
_FILENAME_SEP_DATE_RE = re.compile(r"(?:^|[^0-9])(199\d|20[0-3]\d)[\-_](0[1-9]|1[0-2])[\-_](0[1-9]|[12]\d|3[01])(?:[^0-9]|$)")
_FILENAME_COMPACT_DATE_RE = re.compile(r"(?:^|[^0-9])(199\d|20[0-3]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?:[^0-9]|$)")
_FOLDER_YEAR_RE = re.compile(r"(?:^|[^0-9])(199\d|20[0-3]\d)(?:[^0-9]|$)")

_SKIP_DIR_NAMES: frozenset[str] = frozenset({
    "$recycle.bin",
    "system volume information",
    "@eadir",
    "__pycache__",
})


@dataclass
class PhotoMatch:
    """One photo matching a date/year search."""

    path: str
    name: str
    folder: str
    year: int
    month: int | None
    day: int | None
    date_display: str
    date_source: str  # "exif" | "filename" | "folder" | "mtime"
    is_cloud_only: bool
    sort_key: tuple[int, int, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "folder": self.folder,
            "year": self.year,
            "month": self.month,
            "day": self.day,
            "date_display": self.date_display,
            "date_source": self.date_source,
            "is_cloud_only": self.is_cloud_only,
        }


@dataclass
class PhotoSearchResult:
    """Paginated result of a photo date search."""

    items: list[PhotoMatch]
    total_matches: int
    scanned_count: int
    exif_count: int
    cloud_only_count: int
    root_folder: str
    available_years: list[int] = field(default_factory=list)


def format_date_no(year: int, month: int | None, day: int | None) -> str:
    """Format a photo date in Norwegian style (DD.MM.YYYY, MM.YYYY, or YYYY)."""
    if month is not None and day is not None:
        return f"{day:02d}.{month:02d}.{year}"
    if month is not None:
        return f"{month:02d}.{year}"
    return str(year)


def is_onedrive_cloud_only(path: str | Path) -> bool:
    """Return True if *path* is an unhydrated OneDrive cloud-only placeholder on Windows.

    Checking attributes via Win32 GetFileAttributesW does NOT trigger OneDrive to download
    the file, protecting the user from downloading gigabytes of cloud photos during a scan.
    """
    if sys.platform != "win32":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))  # type: ignore[attr-defined]
    except Exception:
        return False
    if attrs == _INVALID_FILE_ATTRIBUTES:
        return False
    return bool(attrs & _CLOUD_ONLY_MASK)


def _parse_exif_date_value(raw: Any) -> tuple[int, int, int] | None:
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", errors="ignore")
    m = _EXIF_DATE_RE.search(str(raw))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if 1980 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
        return y, mo, d
    return None


def _read_exif_date(path: Path) -> tuple[int, int, int] | None:
    if Image is None:
        return None
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if not exif:
                return None
            sub_ifd: Any = {}
            try:
                sub_ifd = exif.get_ifd(_EXIF_SUBIFD_TAG) or {}
            except Exception:
                sub_ifd = {}
            candidates = (
                sub_ifd.get(_TAG_DATETIME_ORIGINAL),
                sub_ifd.get(_TAG_DATETIME_DIGITIZED),
                exif.get(_TAG_DATETIME_ORIGINAL),
                exif.get(_TAG_DATETIME_DIGITIZED),
                exif.get(_TAG_DATETIME),
            )
            for raw in candidates:
                parsed = _parse_exif_date_value(raw)
                if parsed is not None:
                    return parsed
    except Exception:
        return None
    return None


def _extract_filename_date(name: str) -> tuple[int, int, int] | None:
    for rx in (_FILENAME_SEP_DATE_RE, _FILENAME_COMPACT_DATE_RE):
        m = rx.search(name)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1990 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
                return y, mo, d
    return None


def _extract_folder_year(path: Path, root_folder: Path | None) -> int | None:
    parents: list[str] = []
    if root_folder is not None:
        try:
            rel_parts = path.parent.relative_to(root_folder).parts
            parents = list(reversed(rel_parts))
        except ValueError:
            parents = [path.parent.name]
    else:
        parents = [path.parent.name]

    for part in parents:
        m = _FOLDER_YEAR_RE.search(part)
        if m:
            y = int(m.group(1))
            if 1990 <= y <= 2035:
                return y
    return None


def extract_photo_date(
    path: str | Path,
    *,
    root_folder: str | Path | None = None,
    is_cloud_only: bool = False,
) -> tuple[int, int | None, int | None, str]:
    """Extract (year, month, day, source) for a photo.

    Priority order:
      1. EXIF DateTimeOriginal / DateTimeDigitized / DateTime (skipped when is_cloud_only=True)
      2. Date pattern in filename (YYYY-MM-DD, YYYY_MM_DD, YYYYMMDD)
      3. 4-digit year in parent folder name relative to root_folder
      4. File modification timestamp (mtime)
    """
    p = Path(path)
    root = Path(root_folder) if root_folder is not None else None

    if not is_cloud_only:
        exif_date = _read_exif_date(p)
        if exif_date is not None:
            return exif_date[0], exif_date[1], exif_date[2], "exif"

    fn_date = _extract_filename_date(p.stem)
    if fn_date is not None:
        return fn_date[0], fn_date[1], fn_date[2], "filename"

    folder_year = _extract_folder_year(p, root)
    if folder_year is not None:
        return folder_year, None, None, "folder"

    try:
        mtime = os.stat(p).st_mtime
        dt = datetime.fromtimestamp(mtime)
        return dt.year, dt.month, dt.day, "mtime"
    except OSError:
        now = datetime.now()
        return now.year, now.month, now.day, "mtime"


def _month_matches(
    photo_month: int | None,
    month: int | None,
    month_from: int | None,
    month_to: int | None,
) -> bool:
    if month is None and month_from is None and month_to is None:
        return True
    if photo_month is None:
        return False
    if month is not None and photo_month != month:
        return False
    if month_from is not None and month_to is not None:
        if month_from <= month_to:
            if not (month_from <= photo_month <= month_to):
                return False
        else:
            # Wrap-around range such as winter (December..February: 12..2)
            if not (photo_month >= month_from or photo_month <= month_to):
                return False
    elif month_from is not None and photo_month < month_from:
        return False
    elif month_to is not None and photo_month > month_to:
        return False
    return True


def search_photos_by_date(
    root_folder: str | Path,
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
) -> PhotoSearchResult:
    """Recursively scan *root_folder* for photos matching the requested date/text filters.

    Hidden/system files and folders are skipped unless *include_hidden* is True.
    """
    root = Path(root_folder)
    include_hidden = bool(include_hidden)
    offset = max(0, int(offset))
    limit = max(1, min(48, int(limit)))
    q = str(query or "").strip().lower()

    if not root.exists() or not root.is_dir():
        return PhotoSearchResult(
            items=[],
            total_matches=0,
            scanned_count=0,
            exif_count=0,
            cloud_only_count=0,
            root_folder=str(root),
            available_years=[],
        )

    matches: list[PhotoMatch] = []
    scanned_count = 0
    exif_count = 0
    cloud_only_count = 0
    years_seen: set[int] = set()

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Skip hidden, system, and symlink directories in-place.
        kept_dirs: list[str] = []
        for dname in dirnames:
            low = dname.lower()
            if dname.startswith("$") or low in _SKIP_DIR_NAMES:
                continue
            if not include_hidden and dname.startswith("."):
                continue
            full_dir = os.path.join(dirpath, dname)
            if os.path.islink(full_dir):
                continue
            if not include_hidden and is_hidden_or_system(full_dir):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in filenames:
            if not include_hidden and fname.startswith("."):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in PHOTO_EXTENSIONS:
                continue
            full_path = os.path.join(dirpath, fname)
            if os.path.islink(full_path):
                continue
            if not include_hidden and is_hidden_or_system(full_path):
                continue

            scanned_count += 1
            cloud = is_onedrive_cloud_only(full_path)
            if cloud:
                cloud_only_count += 1

            y, mo, d, source = extract_photo_date(
                full_path,
                root_folder=root,
                is_cloud_only=cloud,
            )
            if source == "exif":
                exif_count += 1
            years_seen.add(y)

            if year is not None and y != year:
                continue
            if year_from is not None and y < year_from:
                continue
            if year_to is not None and y > year_to:
                continue
            if not _month_matches(mo, month, month_from, month_to):
                continue
            if q:
                try:
                    rel = os.path.relpath(full_path, root).lower()
                except ValueError:
                    rel = fname.lower()
                if q not in fname.lower() and q not in rel:
                    continue

            sort_key = (y, mo or 0, d or 0)
            matches.append(
                PhotoMatch(
                    path=full_path,
                    name=fname,
                    folder=dirpath,
                    year=y,
                    month=mo,
                    day=d,
                    date_display=format_date_no(y, mo, d),
                    date_source=source,
                    is_cloud_only=cloud,
                    sort_key=sort_key,
                )
            )

    matches.sort(key=lambda m: (-m.sort_key[0], -m.sort_key[1], -m.sort_key[2], m.name.lower()))
    page = matches[offset : offset + limit]

    return PhotoSearchResult(
        items=page,
        total_matches=len(matches),
        scanned_count=scanned_count,
        exif_count=exif_count,
        cloud_only_count=cloud_only_count,
        root_folder=str(root),
        available_years=sorted(years_seen, reverse=True),
    )


# ---------------------------------------------------------------------------------------------
# Safe photo organizing: copy (default) or move found photos into ONE subfolder inside Pictures.
# Never deletes, never overwrites, never leaves the Pictures folder.
# ---------------------------------------------------------------------------------------------

# Alias kept for readability in the organize helpers.
is_cloud_only_placeholder = is_onedrive_cloud_only

_ILLEGAL_FOLDER_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WIN_NAMES: frozenset[str] = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_MAX_FOLDER_NAME_LEN = 80
_MAX_ORGANIZE_PHOTOS = 5000

# Lightweight session cache of the most recent photo search (for follow-ups like
# "Kan du kopiere dem i en egen mappe for 2015?").
LAST_PHOTO_SEARCH: dict[str, Any] = {}


def remember_photo_search(
    *,
    root_folder: str,
    filters: dict[str, Any],
    label: str,
    total_matches: int,
) -> None:
    """Store the filters of the latest photo search (called by SearchPhotosAction)."""
    LAST_PHOTO_SEARCH.clear()
    LAST_PHOTO_SEARCH.update(
        {
            "root_folder": str(root_folder),
            "filters": dict(filters),
            "label": str(label),
            "total_matches": int(total_matches),
        }
    )


def get_last_photo_search() -> dict[str, Any] | None:
    """Return a copy of the latest photo search info, or None if there was none."""
    return dict(LAST_PHOTO_SEARCH) if LAST_PHOTO_SEARCH else None


def clear_last_photo_search() -> None:
    LAST_PHOTO_SEARCH.clear()


def sanitize_subfolder_name(name: str) -> str:
    """Clean a user folder name into ONE safe subfolder name, or return '' when unsafe.

    Rejects empty names, '.', '..', path separators / traversal, drive letters, leading
    slashes, illegal Windows characters and reserved device names.
    """
    raw = str(name or "").strip().strip("«»\"'“”‘’").strip()
    if not raw or raw in (".", ".."):
        return ""
    if ".." in raw:
        return ""
    if raw.startswith(("/", "\\", "~")):
        return ""
    if re.match(r"^[A-Za-z]:", raw):
        return ""
    if _ILLEGAL_FOLDER_CHARS_RE.search(raw):
        return ""
    cleaned = raw.rstrip(" .")
    if not cleaned or cleaned in (".", ".."):
        return ""
    if cleaned.split(".")[0].strip().lower() in _RESERVED_WIN_NAMES:
        return ""
    if len(cleaned) > _MAX_FOLDER_NAME_LEN:
        return ""
    return cleaned


def resolve_pictures_subfolder(pictures_root: Path, folder_name: str) -> Path | None:
    """Return the resolved destination folder only if it lies strictly inside pictures_root."""
    clean = sanitize_subfolder_name(folder_name)
    if not clean:
        return None
    try:
        root = Path(pictures_root).resolve()
        dest = (root / clean).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if dest == root:
        return None
    try:
        rel = dest.relative_to(root)
    except ValueError:
        return None
    # Exactly one level below the Pictures root (never nested, never escaping).
    if len(rel.parts) != 1 or dest.parent != root:
        return None
    return dest


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def collect_all_matching_photos(
    root_folder: str | Path,
    *,
    year: int | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    month: int | None = None,
    month_from: int | None = None,
    month_to: int | None = None,
    query: str = "",
    include_hidden: bool = False,
) -> list[PhotoMatch]:
    """Return ALL photos matching the filters (search_photos_by_date pages at most 48 per call)."""
    items: list[PhotoMatch] = []
    offset = 0
    while True:
        res = search_photos_by_date(
            root_folder,
            year=year,
            year_from=year_from,
            year_to=year_to,
            month=month,
            month_from=month_from,
            month_to=month_to,
            query=query,
            offset=offset,
            limit=48,
            include_hidden=include_hidden,
        )
        if not res.items:
            break
        items.extend(res.items)
        offset += len(res.items)
        if offset >= res.total_matches or offset >= _MAX_ORGANIZE_PHOTOS:
            break
    return items


@dataclass
class PhotoOrganizePlan:
    """Preview of a copy/move operation, shown on the Level-2 confirmation card."""

    mode: str  # "copy" | "move"
    dest_dir: Path
    folder_name: str
    pictures_root: Path
    actionable: list[PhotoMatch] = field(default_factory=list)
    already_in_dest: list[PhotoMatch] = field(default_factory=list)
    cloud_only: list[PhotoMatch] = field(default_factory=list)
    outside_root: list[PhotoMatch] = field(default_factory=list)
    total_bytes: int = 0

    @property
    def total_mb(self) -> float:
        return self.total_bytes / (1024 * 1024)


def plan_photo_organize(
    photos: list[PhotoMatch],
    pictures_root: Path,
    folder_name: str,
    mode: str = "copy",
) -> PhotoOrganizePlan | None:
    """Partition photos into actionable / already in destination / cloud-only. Returns None if unsafe."""
    mode_norm = str(mode or "copy").strip().lower()
    if mode_norm not in ("copy", "move"):
        mode_norm = "copy"
    dest = resolve_pictures_subfolder(pictures_root, folder_name)
    if dest is None:
        return None
    root = Path(pictures_root).resolve()
    plan = PhotoOrganizePlan(
        mode=mode_norm,
        dest_dir=dest,
        folder_name=dest.name,
        pictures_root=root,
    )
    seen: set[str] = set()
    for photo in photos:
        src = Path(photo.path)
        key = os.path.normcase(str(src))
        if key in seen:
            continue
        seen.add(key)
        try:
            parent = src.parent.resolve()
            resolved = src.resolve()
        except (OSError, RuntimeError):
            plan.outside_root.append(photo)
            continue
        if not _is_inside(resolved, root):
            plan.outside_root.append(photo)
            continue
        if parent == dest:
            plan.already_in_dest.append(photo)
            continue
        if photo.is_cloud_only or is_cloud_only_placeholder(src):
            plan.cloud_only.append(photo)
            continue
        plan.actionable.append(photo)
        try:
            plan.total_bytes += os.path.getsize(src)
        except OSError:
            pass
    return plan


def unique_destination_path(dest_dir: Path, filename: str) -> Path:
    """Return dest_dir/filename, or dest_dir/<stem>_2<suffix>, _3, ... if the name is taken."""
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    n = 2
    while True:
        candidate = dest_dir / f"{stem}_{n}{suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def execute_photo_organize(plan: PhotoOrganizePlan) -> dict[str, Any]:
    """Carry out a planned copy/move. Never overwrites and never deletes anything."""
    summary: dict[str, Any] = {
        "mode": plan.mode,
        "dest_dir": str(plan.dest_dir),
        "copied_or_moved": 0,
        "already_in_dest": len(plan.already_in_dest),
        "cloud_only_skipped": len(plan.cloud_only),
        "errors": [],
        "results": [],
    }
    # Re-verify the destination is still strictly inside Pictures right before writing.
    safe_dest = resolve_pictures_subfolder(plan.pictures_root, plan.folder_name)
    if safe_dest is None or safe_dest != plan.dest_dir:
        summary["errors"].append("Ugyldig målmappe.")
        return summary
    try:
        plan.dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        summary["errors"].append(f"Kunne ikke lage mappen: {exc}")
        return summary

    for photo in plan.actionable:
        src = Path(photo.path)
        try:
            if not src.is_file():
                summary["errors"].append(f"{photo.name}: filen finnes ikke lenger")
                continue
            if is_cloud_only_placeholder(src):
                summary["cloud_only_skipped"] += 1
                continue
            dst = unique_destination_path(plan.dest_dir, src.name)
            if plan.mode == "move":
                shutil.move(str(src), str(dst))
            else:
                shutil.copy2(src, dst)
            summary["copied_or_moved"] += 1
            summary["results"].append(str(dst))
        except (OSError, shutil.Error) as exc:
            summary["errors"].append(f"{photo.name}: {exc}")
    return summary
