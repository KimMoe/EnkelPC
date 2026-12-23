"""Safe overview of user-installed programs and confirmed, interactive uninstall.

Safety rules:
- Windows system components, updates, drivers, runtimes, security software and EnkelPC
  itself are never listed and can never be uninstalled through EnkelPC.
- Uninstall commands from the registry are never run through a shell. They are parsed
  into an argv list, shell/script hosts are rejected, and MSI uninstalls always use the
  interactive Windows Installer UI (never /quiet or /qn).
- When a command cannot be built safely, the caller falls back to ms-settings:appsfeatures.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass

APPS_SETTINGS_URI = "ms-settings:appsfeatures"

_GUID_RE = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
_STRICT_GUID_RE = re.compile(r"^" + _GUID_RE.pattern + r"$")

EXCLUDED_RELEASE_TYPES: frozenset[str] = frozenset({"update", "hotfix", "security update", "servicepack"})

PROTECTED_NAME_SUBSTRINGS: tuple[str, ...] = (
    "microsoft visual c++", "windows sdk", "windows software development kit", ".net ", "dotnet",
    "asp.net", "microsoft edge", "webview2", "microsoft onedrive", "microsoft update health",
    "windows driver", "nvidia graphics driver", "nvidia hd audio", "nvidia physx", "nvidia usbc",
    "nvidia frameview", "nvidia backend", "realtek", "intel(r)", "intel ", "amd ", "vulkan",
    "directx", "openal", "khronos", "hp support", "omen gaming hub sdk", "windows defender",
    "microsoft defender", "security update", "update for ", "hotfix", "enkelpc",
    # Extra runtimes, frameworks and OEM/system helpers found on real PCs.
    "runtime", "redistributable", "application compatibility", "microsoft gameinput", "xbox service",
    "vs_", "common components", "epic online services", "sdk", "hp audio switch",
    "hp connection optimizer", "hp documentation", "omen gaming hub",
)

# Built-in Windows apps that show up as Uninstall entries (exact names, case-insensitive).
PROTECTED_EXACT_NAMES: frozenset[str] = frozenset({"photos", "copilot", "xbox", "microsoft store"})

DANGEROUS_HOSTS: frozenset[str] = frozenset(
    {"cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe"}
)


@dataclass
class InstalledApp:
    name: str
    publisher: str = ""
    version: str = ""
    install_date: str = ""
    estimated_size_kb: int = 0
    uninstall_string: str = ""
    msi_product_code: str = ""


def normalize_install_date(raw: object) -> str:
    """Return YYYY-MM-DD when raw is YYYYMMDD, else an empty string."""
    text = str(raw or "").strip()
    if re.fullmatch(r"\d{8}", text):
        return f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    return ""


def is_valid_guid(value: str) -> bool:
    return bool(_STRICT_GUID_RE.match((value or "").strip()))


def is_protected_or_system_app(
    name: str,
    publisher: str = "",
    system_component: object = 0,
    parent_key_name: str = "",
    release_type: str = "",
) -> bool:
    """True when the entry must never be listed or uninstalled by EnkelPC."""
    if not (name or "").strip():
        return True
    try:
        if int(system_component or 0) == 1:
            return True
    except (TypeError, ValueError):
        pass
    if (parent_key_name or "").strip():
        return True
    if (release_type or "").strip().lower() in EXCLUDED_RELEASE_TYPES:
        return True
    if name.strip().lower() in PROTECTED_EXACT_NAMES:
        return True
    lower = " " + name.lower() + " "
    for sub in PROTECTED_NAME_SUBSTRINGS:
        if sub == ".net ":
            # Word-level match only, so "Battle.net" is not treated as the .NET runtime.
            if re.search(r"(?:^|\s)\.net\s", lower):
                return True
        elif sub in lower:
            return True
    return False


def _better(a: InstalledApp, b: InstalledApp) -> InstalledApp:
    if b.estimated_size_kb > a.estimated_size_kb:
        return b
    if b.estimated_size_kb == a.estimated_size_kb and b.install_date and not a.install_date:
        return b
    return a


def dedupe_and_sort(apps: list[InstalledApp]) -> list[InstalledApp]:
    """Deduplicate by (name, publisher) and sort by size desc, then name asc."""
    seen: dict[tuple[str, str], InstalledApp] = {}
    for app in apps:
        key = (app.name.strip().lower(), app.publisher.strip().lower())
        seen[key] = _better(seen[key], app) if key in seen else app
    return sorted(seen.values(), key=lambda a: (-a.estimated_size_kb, a.name.lower()))


def app_from_values(values: dict[str, object], key_name: str = "") -> InstalledApp | None:
    """Build an InstalledApp from registry values, or None if it is protected/system."""
    name = str(values.get("DisplayName") or "").strip()
    publisher = str(values.get("Publisher") or "").strip()
    if is_protected_or_system_app(
        name,
        publisher,
        values.get("SystemComponent") or 0,
        str(values.get("ParentKeyName") or ""),
        str(values.get("ReleaseType") or ""),
    ):
        return None
    uninstall = str(values.get("UninstallString") or "").strip()
    if not uninstall:
        return None  # Nothing Windows can uninstall from here.
    try:
        size = max(0, int(values.get("EstimatedSize") or 0))
    except (TypeError, ValueError):
        size = 0
    msi = ""
    try:
        windows_installer = int(values.get("WindowsInstaller") or 0) == 1
    except (TypeError, ValueError):
        windows_installer = False
    if windows_installer and is_valid_guid(key_name):
        msi = key_name.strip()
    return InstalledApp(
        name=name,
        publisher=publisher,
        version=str(values.get("DisplayVersion") or "").strip(),
        install_date=normalize_install_date(values.get("InstallDate")),
        estimated_size_kb=size,
        uninstall_string=uninstall,
        msi_product_code=msi,
    )


def list_installed_apps_windows() -> list[InstalledApp]:
    """Read the Uninstall registry keys (read-only) and return safe user-installed apps."""
    import winreg  # type: ignore[import-not-found]

    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    wanted = ("DisplayName", "Publisher", "DisplayVersion", "InstallDate", "EstimatedSize",
              "UninstallString", "SystemComponent", "ParentKeyName", "ReleaseType", "WindowsInstaller")
    apps: list[InstalledApp] = []
    for hive, path in roots:
        try:
            root = winreg.OpenKey(hive, path, 0, winreg.KEY_READ)
        except OSError:
            continue
        with root:
            index = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root, sub_name, 0, winreg.KEY_READ) as sub:
                        values: dict[str, object] = {}
                        for v in wanted:
                            try:
                                values[v] = winreg.QueryValueEx(sub, v)[0]
                            except OSError:
                                pass
                except OSError:
                    continue
                app = app_from_values(values, sub_name)
                if app is not None:
                    apps.append(app)
    return dedupe_and_sort(apps)


def _split_exe_and_args(command: str) -> tuple[str, list[str]] | None:
    cmd = command.strip()
    if not cmd:
        return None
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        if end <= 1:
            return None
        exe, rest = cmd[1:end], cmd[end + 1:]
    else:
        m = re.search(r"\.exe(?=\s|$)", cmd, re.IGNORECASE)
        if not m:
            return None
        exe, rest = cmd[: m.end()], cmd[m.end():]
    try:
        args = [a.strip('"') for a in shlex.split(rest, posix=False)]
    except ValueError:
        return None
    return exe.strip(), [a for a in args if a]


def build_safe_uninstall_argv(app: InstalledApp, check_exists: bool | None = None) -> list[str] | None:
    """Return a safe argv for the app's interactive uninstaller, or None to fall back."""
    if check_exists is None:
        check_exists = os.name == "nt"
    if is_valid_guid(app.msi_product_code):
        return ["msiexec.exe", "/x", app.msi_product_code.strip()]
    cmd = (app.uninstall_string or "").strip()
    if not cmd:
        return None
    if re.match(r'^"?(?:[^"]*[\\/])?msiexec(?:\.exe)?"?(?:\s|$)', cmd, re.IGNORECASE):
        m = _GUID_RE.search(cmd)
        return ["msiexec.exe", "/x", m.group(0)] if m else None
    parsed = _split_exe_and_args(cmd)
    if parsed is None:
        return None
    exe, args = parsed
    if not exe.lower().endswith(".exe"):
        return None
    base = re.split(r"[\\/]", exe)[-1].lower()
    if base in DANGEROUS_HOSTS:
        return None
    if any(re.split(r"[\\/]", a)[-1].lower() in DANGEROUS_HOSTS for a in args):
        return None
    if check_exists and not os.path.isfile(exe):
        return None
    return [exe, *args]


def find_matching_apps(apps: list[InstalledApp], query: str) -> list[InstalledApp]:
    """Exact (case-insensitive) name match first, else substring matches."""
    q = (query or "").strip().lower()
    if not q:
        return []
    exact = [a for a in apps if a.name.lower() == q]
    if exact:
        return exact
    return [a for a in apps if q in a.name.lower()]


def format_size_kb_no(size_kb: int) -> str:
    if size_kb <= 0:
        return ""
    mb = size_kb / 1024
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB".replace(".", ",")
    if mb >= 1:
        return f"{mb:.0f} MB"
    return f"{size_kb} kB"
