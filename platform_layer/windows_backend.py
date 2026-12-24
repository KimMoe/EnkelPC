"""Windows 11 PlatformBackend implementation using native Win32/Known Folder APIs."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from ctypes import wintypes
from pathlib import Path

from platform_layer.windows_audio import (
    list_windows_audio_output_devices,
    set_windows_default_audio_output,
)
from platform_layer.base import (
    PROTECTED_SYSTEM_PROCESSES,
    ActionOutcome,
    AudioOutputDevice,
    DiskInfo,
    PlatformBackend,
    PrinterStatus,
    RecycleBinStatus,
    RunningAppInfo,
    SystemStatus,
    WifiStatus,
)

# Windows Known Folder GUIDs (resolves OneDrive-redirected folders like OneDrive\Bilder)
_KNOWN_FOLDER_GUIDS: dict[str, str] = {
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}

_FALLBACK_FOLDER_NAMES: dict[str, str] = {
    "pictures": "Pictures",
    "documents": "Documents",
    "downloads": "Downloads",
    "desktop": "Desktop",
    "music": "Music",
    "videos": "Videos",
}

_VIRTUAL_PRINTER_KEYWORDS = (
    "microsoft print to pdf",
    "microsoft xps",
    "onenote",
    "fax",
    "root print queue",
    "send to onenote",
)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


def _guid_from_string(guid_str: str) -> _GUID:
    clean = guid_str.strip("{}")
    parts = clean.split("-")
    data1 = int(parts[0], 16)
    data2 = int(parts[1], 16)
    data3 = int(parts[2], 16)
    tail = bytes.fromhex(parts[3] + parts[4])
    arr = (wintypes.BYTE * 8)(*tail)
    return _GUID(data1, data2, data3, arr)


def _get_windows_known_folder(folder_key: str) -> Path | None:
    """Resolve a Windows Known Folder via shell32.SHGetKnownFolderPath."""
    guid_str = _KNOWN_FOLDER_GUIDS.get(folder_key)
    if not guid_str:
        return None
    try:
        guid = _guid_from_string(guid_str)
        ptr = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr))
        if hr == 0 and ptr.value:
            resolved = Path(ptr.value)
            ole32.CoTaskMemFree(ptr)
            if resolved.exists():
                return resolved
    except Exception:
        return None
    return None



def parse_netsh_interfaces(output: str) -> tuple[bool, str, int]:
    """Parse 'netsh wlan show interfaces' output into (connected, ssid, signal_percent)."""
    ssid = ""
    signal = 0
    connected = False
    for line in output.splitlines():
        low = line.lower().strip()
        if low.startswith("state") or low.startswith("tilstand"):
            if "connected" in low or "tilkoblet" in low:
                connected = True
        elif re.match(r"^\s*ssid\s*:", line, re.IGNORECASE):
            ssid = line.split(":", 1)[1].strip()
        elif "signal" in low and "%" in line:
            m = re.search(r"(\d+)\s*%", line)
            if m:
                signal = int(m.group(1))
    return connected, ssid, signal


def parse_netsh_band(output: str) -> str:
    """Best-effort Wi-Fi band from 'netsh wlan show interfaces' ('' when unknown).

    Uses an explicit Band/Bånd line when present, otherwise infers from the channel number
    (1-14 = 2.4 GHz, 32-177 = 5 GHz).
    """
    channel = None
    for line in output.splitlines():
        low = line.lower().strip()
        if (low.startswith("band") or low.startswith("bånd")) and ":" in line:
            val = line.split(":", 1)[1].strip().lower()
            if "2.4" in val or "2,4" in val:
                return "2,4 GHz"
            if val.startswith("5"):
                return "5 GHz"
            if val.startswith("6"):
                return "6 GHz"
        m = re.match(r"^\s*(?:channel|kanal)\s*:\s*(\d+)", line, re.IGNORECASE)
        if m:
            channel = int(m.group(1))
    if channel is not None:
        if 1 <= channel <= 14:
            return "2,4 GHz"
        if 32 <= channel <= 177:
            return "5 GHz"
    return ""


def parse_netsh_profiles(output: str) -> list[str]:
    """Parse 'netsh wlan show profiles' output into saved Wi-Fi profile names."""
    saved_profiles: list[str] = []
    for line in output.splitlines():
        if ":" in line and ("profile" in line.lower() or "profil" in line.lower()):
            val = line.split(":", 1)[1].strip()
            if val and val not in saved_profiles:
                saved_profiles.append(val)
    return saved_profiles


def parse_netsh_networks(output: str) -> list[str]:
    """Parse 'netsh wlan show networks' output into visible SSID names."""
    visible: list[str] = []
    for line in output.splitlines():
        if re.match(r"^\s*ssid\s+\d+\s*:", line, re.IGNORECASE):
            val = line.split(":", 1)[1].strip()
            if val and val not in visible:
                visible.append(val)
    return visible


class WindowsBackend(PlatformBackend):
    """Real Windows 11 backend."""

    def __init__(self) -> None:
        self._volume_estimate = 50
        self._muted = False

    @property
    def is_mock(self) -> bool:
        return False

    def _extra_user_root_candidates(self) -> list[tuple[Path, str]]:
        """OneDrive and local profile folders, in case Known Folders point elsewhere."""
        home = Path.home()
        onedrive_env = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        onedrive = Path(onedrive_env) if onedrive_env else home / "OneDrive"
        pairs = [
            ("Dokumenter", "Dokumenter"), ("Documents", "Dokumenter"),
            ("Bilder", "Bilder"), ("Pictures", "Bilder"),
            ("Skrivebord", "Skrivebord"), ("Desktop", "Skrivebord"),
        ]
        out = [(onedrive / sub, label) for sub, label in pairs]
        out += [(home / sub, label) for sub, label in (("Documents", "Dokumenter"), ("Pictures", "Bilder"), ("Desktop", "Skrivebord"))]
        return out

    def create_desktop_shortcut(self) -> tuple[bool, str]:
        from config.settings import PROJECT_ROOT
        from platform_layer.shortcut import create_desktop_shortcut_windows

        return create_desktop_shortcut_windows(Path(PROJECT_ROOT), self.get_known_folder("desktop"))

    def has_desktop_shortcut(self) -> bool:
        from platform_layer.shortcut import get_desktop_shortcut_path

        try:
            return get_desktop_shortcut_path(self.get_known_folder("desktop")).exists()
        except Exception:  # noqa: BLE001
            return False

    def get_known_folder(self, folder_key: str) -> Path:
        key = folder_key.strip().lower()
        known = _get_windows_known_folder(key)
        if known is not None:
            return known
        fallback_name = _FALLBACK_FOLDER_NAMES.get(key, "Documents")
        return Path.home() / fallback_name

    def open_url(self, url: str) -> ActionOutcome:
        try:
            webbrowser.open(url, new=2)
            return ActionOutcome(ok=True, message_no=f"Åpnet {url} i nettleseren.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne nettsiden: {exc}")

    def list_installed_apps(self) -> list:
        from platform_layer.installed_apps import list_installed_apps_windows

        try:
            return list_installed_apps_windows()
        except Exception:
            return []

    def _launch_uninstaller(self, argv: list[str]) -> None:
        # argv is pre-validated by build_safe_uninstall_argv; never shell=True.
        subprocess.Popen(argv, shell=False, close_fds=True)

    def open_setting(self, uri: str, label: str = "") -> ActionOutcome:
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            shown = label or uri
            return ActionOutcome(ok=True, message_no=f"Åpnet Windows-innstillinger for {shown}.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne innstillingene: {exc}")

    def open_file(self, path: Path) -> ActionOutcome:
        try:
            if not path.exists():
                return ActionOutcome(ok=False, message_no=f"Fant ikke filen {path.name}.")
            os.startfile(str(path))  # type: ignore[attr-defined]
            return ActionOutcome(ok=True, message_no=f"Åpnet {path.name}.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne filen: {exc}")

    def open_folder(self, path: Path, label: str = "") -> ActionOutcome:
        try:
            if not path.exists():
                return ActionOutcome(ok=False, message_no=f"Fant ikke mappen {path}.")
            os.startfile(str(path))  # type: ignore[attr-defined]
            shown = label or path.name
            return ActionOutcome(ok=True, message_no=f"Åpnet mappen {shown} ({path}).")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne mappen: {exc}")

    def reveal_in_folder(self, file_path: Path) -> ActionOutcome:
        try:
            if not file_path.exists():
                return ActionOutcome(ok=False, message_no=f"Fant ikke filen {file_path.name}.")
            subprocess.Popen(["explorer.exe", f"/select,{file_path}"])
            return ActionOutcome(ok=True, message_no=f"Viste {file_path.name} i Filutforsker.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne Filutforsker: {exc}")

    def _find_start_menu_shortcut(self, app_name: str) -> Path | None:
        query = app_name.strip().lower()
        if not query:
            return None
        roots = [
            Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
        ]
        for root in roots:
            if not root.exists():
                continue
            try:
                for lnk in root.rglob("*.lnk"):
                    if query in lnk.stem.lower():
                        return lnk
            except OSError:
                continue
        return None

    def launch_app(self, target: str, label: str = "") -> ActionOutcome:
        shown = label or target
        try:
            os.startfile(target)  # type: ignore[attr-defined]
            return ActionOutcome(ok=True, message_no=f"Åpnet {shown}.")
        except OSError:
            shortcut = self._find_start_menu_shortcut(label or target)
            if shortcut is not None:
                try:
                    os.startfile(str(shortcut))  # type: ignore[attr-defined]
                    return ActionOutcome(ok=True, message_no=f"Åpnet {shown}.")
                except OSError as exc:
                    return ActionOutcome(ok=False, message_no=f"Kunne ikke åpne {shown}: {exc}")
            return ActionOutcome(ok=False, message_no=f"Fant ikke programmet {shown} på PC-en.")

    def _run_cmd(self, args: list[str], timeout: int = 8) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")
        except Exception as exc:
            return 1, str(exc)

    def get_printer_status(self) -> PrinterStatus:
        """Read installed physical printers via PowerShell Get-Printer (no virtual PDF printers)."""
        code, out = self._run_cmd(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "Get-Printer | Select-Object Name,PrinterStatus,JobCount | ConvertTo-Json -Compress",
            ],
            timeout=6,
        )
        if code == 0 and out.strip():
            import json

            try:
                parsed = json.loads(out.strip())
                items = parsed if isinstance(parsed, list) else [parsed]
                physical = [
                    p
                    for p in items
                    if isinstance(p, dict)
                    and not any(v in str(p.get("Name", "")).lower() for v in _VIRTUAL_PRINTER_KEYWORDS)
                ]
                if physical:
                    p = physical[0]
                    name = str(p.get("Name") or "Skriver")
                    jobs = int(p.get("JobCount") or 0)
                    raw_status = str(p.get("PrinterStatus") or "Normal")
                    ok = raw_status.lower() in {"normal", "0", "idle", "3"}
                    state_no = "Klar" if ok else f"Status: {raw_status}"
                    if jobs > 0:
                        state_no += f" ({jobs} i kø)"
                    return PrinterStatus(
                        name=name,
                        state_no=state_no,
                        jobs=jobs,
                        is_ready=ok,
                        details_no=f"Skriveren {name} er {state_no.lower()}.",
                    )
            except Exception:
                pass
        return PrinterStatus(
            name="Ingen fysisk skriver funnet",
            state_no="Ikke tilkoblet",
            jobs=0,
            is_ready=False,
            details_no="Jeg fant ingen fysisk skriver som er koblet til akkurat nå.",
        )

    def open_printer_queue(self) -> ActionOutcome:
        return self.open_setting("ms-settings:printers", "Skrivere og skannere")

    def print_text_file(self, file_path: Path) -> ActionOutcome:
        try:
            os.startfile(str(file_path), "print")  # type: ignore[attr-defined]
            return ActionOutcome(ok=True, message_no=f"Sendte {file_path.name} til standardskriveren.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke skrive ut filen: {exc}")

    def get_wifi_radio_state(self) -> str:
        """Wi-Fi radio state via the Windows Runtime Radios API (read-only)."""
        from platform_layer.wifi_radio import get_wifi_radio_state

        try:
            return get_wifi_radio_state()
        except Exception:  # noqa: BLE001
            return "unknown"

    def turn_on_wifi_radio(self) -> ActionOutcome:
        """Turn the Wi-Fi radio on via Windows.Devices.Radios (no admin needed). Never turns it off."""
        from platform_layer.wifi_radio import turn_on_wifi_radio

        try:
            info = turn_on_wifi_radio()
        except Exception as exc:  # noqa: BLE001
            info = {"state": "unknown", "error": str(exc)}
        state = info.get("state", "unknown")
        return ActionOutcome(ok=state == "on", message_no="", data={"state": state, "set": info.get("set", "")})

    def get_wifi_status(self) -> WifiStatus:
        """Query current Wi-Fi status via netsh wlan (NEVER calling key=clear)."""
        _, iface_out = self._run_cmd(["netsh", "wlan", "show", "interfaces"])
        connected, ssid, signal = parse_netsh_interfaces(iface_out)
        radio_state = "on" if connected else self.get_wifi_radio_state()

        _, prof_out = self._run_cmd(["netsh", "wlan", "show", "profiles"])
        saved_profiles = parse_netsh_profiles(prof_out)

        _, net_out = self._run_cmd(["netsh", "wlan", "show", "networks"])
        visible = parse_netsh_networks(net_out)

        band = parse_netsh_band(iface_out) if connected else ""
        details = (
            f"Tilkoblet {ssid} ({signal} % signal{', ' + band if band else ''})."
            if connected and ssid
            else "Ikke koblet til Wi-Fi akkurat nå."
        )
        return WifiStatus(
            connected=connected,
            ssid=ssid,
            signal_percent=signal,
            saved_profiles=saved_profiles,
            visible_networks=visible,
            details_no=details,
            band=band,
            radio_state=radio_state,
        )

    def get_last_used_wifi_profile(self) -> str:
        """Most recently connected Wi-Fi profile, from the latest WLAN-AutoConfig event 8001.

        Read-only. Returns '' when the log is unavailable.
        """
        from platform_layer.wifi_select import parse_wlan_event_profile

        code, out = self._run_cmd(
            [
                "wevtutil",
                "qe",
                "Microsoft-Windows-WLAN-AutoConfig/Operational",
                "/q:*[System[(EventID=8001)]]",
                "/c:1",
                "/rd:true",
                "/f:xml",
            ]
        )
        if code != 0:
            return ""
        return parse_wlan_event_profile(out)

    def request_wifi_scan(self) -> bool:
        """Ask every Wi-Fi interface to scan now via WlanScan (wlanapi.dll). Read-only, asynchronous.

        Returns True when at least one scan request was accepted by Windows.
        """
        if sys.platform != "win32":
            return False

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class _InterfaceInfo(ctypes.Structure):
            _fields_ = [
                ("InterfaceGuid", _GUID),
                ("strInterfaceDescription", wintypes.WCHAR * 256),
                ("isState", ctypes.c_int),
            ]

        try:
            api = ctypes.WinDLL("wlanapi")
            handle = wintypes.HANDLE()
            negotiated = wintypes.DWORD()
            if api.WlanOpenHandle(2, None, ctypes.byref(negotiated), ctypes.byref(handle)) != 0:
                return False
            accepted = False
            try:
                p_list = ctypes.c_void_p()
                if api.WlanEnumInterfaces(handle, None, ctypes.byref(p_list)) != 0 or not p_list.value:
                    return False
                try:
                    count = ctypes.cast(p_list, ctypes.POINTER(wintypes.DWORD))[0]
                    base = p_list.value + 2 * ctypes.sizeof(wintypes.DWORD)
                    for i in range(count):
                        info = _InterfaceInfo.from_address(base + i * ctypes.sizeof(_InterfaceInfo))
                        rc = api.WlanScan(handle, ctypes.byref(info.InterfaceGuid), None, None, None)
                        # ERROR_BUSY (170) means a scan is already running, which is fine.
                        if rc in (0, 170):
                            accepted = True
                finally:
                    api.WlanFreeMemory(p_list)
            finally:
                api.WlanCloseHandle(handle, None)
            return accepted
        except Exception:  # noqa: BLE001
            return False

    def scan_visible_wifi_networks(self) -> list:
        """Visible Wi-Fi networks with signal strength and band (netsh ... mode=bssid)."""
        from platform_layer.wifi_select import VisibleNetwork, parse_netsh_networks_bssid

        _, out = self._run_cmd(["netsh", "wlan", "show", "networks", "mode=bssid"])
        nets = parse_netsh_networks_bssid(out)
        if nets:
            return nets
        _, plain = self._run_cmd(["netsh", "wlan", "show", "networks"])
        return [VisibleNetwork(ssid=n) for n in parse_netsh_networks(plain)]

    def plan_wifi_switch(self, target_ssid: str) -> ActionOutcome:
        status = self.get_wifi_status()
        target = target_ssid.strip()
        if not target:
            return ActionOutcome(ok=False, message_no="Du må oppgi navnet på Wi-Fi-nettverket.")
        if target not in status.saved_profiles:
            return ActionOutcome(
                ok=False,
                message_no=(
                    f"Nettverket «{target}» er ikke lagret i Windows fra før. "
                    "Av sikkerhetshensyn kan EnkelPC bare bytte til allerede lagrede nettverk."
                ),
            )
        if status.visible_networks and target not in status.visible_networks:
            return ActionOutcome(
                ok=False,
                message_no=f"Nettverket «{target}» er lagret, men ikke synlig i nærheten akkurat nå.",
            )
        return ActionOutcome(
            ok=True,
            message_no=f"Klar til å bytte til det lagrede Wi-Fi-nettverket «{target}».",
            data={"ssid": target},
        )

    def connect_wifi(self, target_ssid: str, force: bool = False) -> ActionOutcome:
        if force:
            target = target_ssid.strip()
            saved = self.get_wifi_status().saved_profiles
            if target not in saved:
                return ActionOutcome(
                    ok=False,
                    message_no=(
                        f"Nettverket «{target}» er ikke lagret i Windows fra før. "
                        "Av sikkerhetshensyn kan EnkelPC bare bytte til allerede lagrede nettverk."
                    ),
                )
        else:
            plan = self.plan_wifi_switch(target_ssid)
            if not plan.ok:
                return plan
        code, out = self._run_cmd(["netsh", "wlan", "connect", f"name={target_ssid}"])
        if code == 0:
            return ActionOutcome(ok=True, message_no=f"Koblet til Wi-Fi-nettverket «{target_ssid}».")
        # Never show raw technical (English) errors to the user.
        from platform_layer.wifi_radio import is_radio_off_error

        if is_radio_off_error(out) or self.get_wifi_radio_state() in ("off", "disabled"):
            return ActionOutcome(
                ok=False,
                message_no=(
                    "Wi-Fi er slått av på denne PC-en, så jeg fikk ikke byttet nettverk. "
                    "Skriv «skru på Wi-Fi», så slår jeg det på."
                ),
                data={"radio_off": True},
            )
        return ActionOutcome(
            ok=False,
            message_no=(
                f"Jeg fikk dessverre ikke byttet til Wi-Fi-nettverket «{target_ssid}» akkurat nå. "
                "Prøv igjen om litt, eller skriv «åpne Wi-Fi-innstillinger» for å bytte selv."
            ),
        )

    def set_volume(self, mode: str, level: int | None = None) -> ActionOutcome:
        """Adjust system volume safely via Win32 media keys."""
        try:
            user32 = ctypes.windll.user32
            vk_mute = 0xAD
            vk_down = 0xAE
            vk_up = 0xAF
            keyeventf_keyup = 0x0002

            def tap(vk: int, times: int = 1) -> None:
                for _ in range(times):
                    user32.keybd_event(vk, 0, 0, 0)
                    user32.keybd_event(vk, 0, keyeventf_keyup, 0)

            if mode == "mute":
                tap(vk_mute, 1)
                self._muted = True
                return ActionOutcome(ok=True, message_no="Dempet lyden på PC-en.")
            if mode == "unmute":
                tap(vk_mute, 1)
                self._muted = False
                return ActionOutcome(ok=True, message_no="Skrudde på lyden igjen.")
            if mode == "up":
                tap(vk_up, 5)
                self._volume_estimate = min(100, self._volume_estimate + 10)
                return ActionOutcome(ok=True, message_no="Skrudde opp lyden litt.")
            if mode == "down":
                tap(vk_down, 5)
                self._volume_estimate = max(0, self._volume_estimate - 10)
                return ActionOutcome(ok=True, message_no="Skrudde ned lyden litt.")
            if mode == "set" and level is not None:
                target = max(0, min(100, int(level)))
                # Normalize down to 0, then step up in 2% increments
                tap(vk_down, 50)
                steps = round(target / 2)
                if steps > 0:
                    tap(vk_up, steps)
                self._volume_estimate = target
                self._muted = target == 0
                return ActionOutcome(ok=True, message_no=f"Satte lydnivået til omtrent {target} %.")
        except Exception as exc:
            return ActionOutcome(ok=False, message_no=f"Kunne ikke endre lyden: {exc}")
        return ActionOutcome(ok=False, message_no="Ukjent lydkommando.")

    def list_audio_output_devices(self) -> list[AudioOutputDevice]:
        return list_windows_audio_output_devices()

    def set_default_audio_output(self, device_id: str) -> ActionOutcome:
        ok, detail = set_windows_default_audio_output(device_id)
        if ok:
            return ActionOutcome(ok=True, message_no="Byttet standard lydenhet.")
        return ActionOutcome(ok=False, message_no=f"Kunne ikke bytte lydenhet automatisk ({detail}).")

    def power_action(self, mode: str) -> ActionOutcome:
        if mode == "lock":
            try:
                ctypes.windll.user32.LockWorkStation()
                return ActionOutcome(ok=True, message_no="Låste skjermen.")
            except Exception as exc:
                return ActionOutcome(ok=False, message_no=f"Kunne ikke låse skjermen: {exc}")
        if mode == "sleep":
            code, _ = self._run_cmd(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return ActionOutcome(ok=code == 0, message_no="Setter PC-en i hvilemodus.")
        if mode == "restart":
            code, _ = self._run_cmd(["shutdown.exe", "/r", "/t", "5"])
            return ActionOutcome(ok=code == 0, message_no="Starter PC-en på nytt om 5 sekunder.")
        if mode == "shutdown":
            code, _ = self._run_cmd(["shutdown.exe", "/s", "/t", "5"])
            return ActionOutcome(ok=code == 0, message_no="Slår av PC-en om 5 sekunder.")
        return ActionOutcome(ok=False, message_no="Ukjent strømhandling.")

    def install_winget_app(self, winget_id: str, label: str) -> ActionOutcome:
        code, out = self._run_cmd(
            [
                "winget",
                "install",
                "--exact",
                "--id",
                winget_id,
                "--accept-package-agreements",
                "--accept-source-agreements",
            ],
            timeout=180,
        )
        if code == 0:
            return ActionOutcome(ok=True, message_no=f"{label} er nå installert.")
        return ActionOutcome(ok=False, message_no=f"Installasjonen av {label} feilet: {out.strip()[:300]}")

    def get_all_disks(self) -> list[DiskInfo]:
        """Enumerate all fixed local drives (C:, D:, E:, ...) with volume labels and usage."""
        disks: list[DiskInfo] = []
        DRIVE_FIXED = 3
        try:
            kernel32 = ctypes.windll.kernel32
            bitmask = int(kernel32.GetLogicalDrives())
        except Exception:
            bitmask = 0

        if bitmask:
            for idx in range(26):
                if not (bitmask & (1 << idx)):
                    continue
                letter = chr(ord("A") + idx)
                root = f"{letter}:\\"
                try:
                    drive_type = int(kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))
                except Exception:
                    continue
                if drive_type != DRIVE_FIXED:
                    continue
                try:
                    usage = shutil.disk_usage(root)
                    free_gb = round(usage.free / (1024 ** 3), 1)
                    total_gb = round(usage.total / (1024 ** 3), 1)
                except OSError:
                    continue
                label = ""
                try:
                    vol_buf = ctypes.create_unicode_buffer(261)
                    ok = kernel32.GetVolumeInformationW(
                        ctypes.c_wchar_p(root),
                        vol_buf,
                        len(vol_buf),
                        None,
                        None,
                        None,
                        None,
                        0,
                    )
                    if ok:
                        label = vol_buf.value.strip()
                except Exception:
                    label = ""
                disks.append(
                    DiskInfo(
                        drive=f"{letter}:",
                        root_path=root,
                        label=label,
                        free_gb=free_gb,
                        total_gb=total_gb,
                    )
                )

        if not disks:
            fallback_root = Path.home().anchor or "C:\\"
            try:
                usage = shutil.disk_usage(fallback_root)
                disks.append(
                    DiskInfo(
                        drive=fallback_root.rstrip("\\"),
                        root_path=fallback_root,
                        label="",
                        free_gb=round(usage.free / (1024 ** 3), 1),
                        total_gb=round(usage.total / (1024 ** 3), 1),
                    )
                )
            except OSError:
                pass
        return disks

    def get_system_status(self) -> SystemStatus:
        wifi = self.get_wifi_status()
        wifi_label = f"{wifi.ssid} ({wifi.signal_percent} %)" if wifi.connected and wifi.ssid else "Ikke tilkoblet"
        printer = self.get_printer_status()
        printer_label = f"{printer.name} ({printer.state_no})" if printer.is_ready else printer.name
        disks = self.get_all_disks()
        if disks:
            primary = next((d for d in disks if d.drive.upper() == "C:"), disks[0])
            free_gb, total_gb = primary.free_gb, primary.total_gb
        else:
            free_gb, total_gb = 0.0, 0.0
        return SystemStatus(
            wifi_label=wifi_label,
            wifi_ok=wifi.connected,
            disk_free_gb=free_gb,
            disk_total_gb=total_gb,
            printer_label=printer_label,
            printer_ok=printer.is_ready,
            volume_percent=self._volume_estimate,
            muted=self._muted,
            disks=disks,
        )


    @staticmethod
    def _query_process_name(pid: int) -> str:
        """Resolve process executable name for a PID using Win32 API with tasklist fallback."""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if handle:
                try:
                    buf_len = wintypes.DWORD(512)
                    buf = ctypes.create_unicode_buffer(512)
                    if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                        return Path(buf.value).name
                finally:
                    kernel32.CloseHandle(handle)
        except Exception:
            pass
        try:
            res = subprocess.run(
                ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            line = (res.stdout or "").strip().splitlines()[0] if res.stdout else ""
            if line.startswith('"') and '",' in line:
                return line.split('",', 1)[0].strip('"')
        except Exception:
            pass
        return ""

    def list_user_window_apps(self) -> list[RunningAppInfo]:
        """Enumerate visible top-level user application windows on Windows."""
        user32 = ctypes.windll.user32
        own_pid = os.getpid()
        found_by_pid: dict[int, RunningAppInfo] = {}

        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd: int, _lparam: int) -> bool:
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                title_len = int(user32.GetWindowTextLengthW(hwnd))
                if title_len <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(title_len + 1)
                user32.GetWindowTextW(hwnd, buf, title_len + 1)
                title = buf.value.strip()
                if not title:
                    return True
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                pid_val = int(pid.value)
                if pid_val <= 0 or pid_val == own_pid:
                    return True
                is_hung = bool(user32.IsHungAppWindow(hwnd))
                existing = found_by_pid.get(pid_val)
                if existing is None:
                    proc_name = self._query_process_name(pid_val)
                    if not proc_name or proc_name.lower() in PROTECTED_SYSTEM_PROCESSES:
                        return True
                    found_by_pid[pid_val] = RunningAppInfo(
                        pid=pid_val,
                        process_name=proc_name,
                        window_title=title,
                        responding=not is_hung,
                    )
                else:
                    if is_hung:
                        existing.responding = False
            except Exception:
                pass
            return True

        try:
            user32.EnumWindows(EnumWindowsProc(_callback), 0)
        except Exception:
            return []

        return sorted(
            found_by_pid.values(),
            key=lambda a: (a.responding, (a.window_title or a.process_name).casefold()),
        )

    def close_app_process(self, pid: int, force: bool = False) -> ActionOutcome:
        """Close a user application process by PID, protecting EnkelPC and Windows system processes."""
        if pid <= 0 or pid == os.getpid():
            return ActionOutcome(False, "Jeg kan ikke lukke EnkelPC selv.")
        proc_name = self._query_process_name(pid)
        if proc_name and proc_name.lower() in PROTECTED_SYSTEM_PROCESSES:
            return ActionOutcome(
                False,
                f"Jeg kan ikke lukke {proc_name} fordi det er en viktig del av Windows.",
            )
        cmd = ["taskkill", "/PID", str(int(pid))]
        if force:
            cmd.append("/F")
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if res.returncode == 0:
                label = proc_name or f"prosess {pid}"
                return ActionOutcome(True, f"Lukket programmet {label}.")
            err = (res.stderr or res.stdout or "").strip()
            return ActionOutcome(False, f"Klarte ikke å lukke programmet ({err or 'ukjent feil'}).")
        except Exception as exc:
            return ActionOutcome(False, f"Klarte ikke å lukke programmet: {exc}")

    def get_recycle_bin_status(self) -> RecycleBinStatus:
        """Query Windows Recycle Bin item count and byte size via SHQueryRecycleBinW."""

        class _SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("i64Size", ctypes.c_int64),
                ("i64NumItems", ctypes.c_int64),
            ]

        info = _SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
        try:
            hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
            if hr == 0:
                return RecycleBinStatus(
                    item_count=max(0, int(info.i64NumItems)),
                    size_bytes=max(0, int(info.i64Size)),
                )
        except Exception:
            pass
        return RecycleBinStatus(item_count=0, size_bytes=0)

    def empty_recycle_bin(self) -> ActionOutcome:
        """Empty the Windows Recycle Bin silently after EnkelPC confirmation."""
        SHERB_NOCONFIRMATION = 0x00000001
        SHERB_NOPROGRESSUI = 0x00000002
        SHERB_NOSOUND = 0x00000004
        flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        try:
            hr = int(ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)) & 0xFFFFFFFF
            if hr in (0, 0x8000FFFF):
                return ActionOutcome(True, "Papirkurven er nå tømt.")
            return ActionOutcome(False, f"Klarte ikke å tømme papirkurven (feilkode 0x{hr:08X}).")
        except Exception as exc:
            return ActionOutcome(False, f"Klarte ikke å tømme papirkurven: {exc}")

    def register_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> tuple[bool, str]:
        """Register Ctrl+Shift+Space globally on Windows; never crashes on conflict."""
        MOD_CONTROL = 0x0002
        MOD_SHIFT = 0x0004
        MOD_NOREPEAT = 0x4000
        VK_SPACE = 0x20
        try:
            ok = bool(
                ctypes.windll.user32.RegisterHotKey(
                    int(hwnd),
                    int(hotkey_id),
                    MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT,
                    VK_SPACE,
                )
            )
            if ok:
                return True, "Hurtigtast Ctrl+Shift+Mellomrom er aktiv."
            return False, "Ctrl+Shift+Mellomrom var allerede i bruk av et annet program."
        except Exception as exc:
            return False, f"Kunne ikke registrere hurtigtast: {exc}"

    def unregister_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> None:
        try:
            ctypes.windll.user32.UnregisterHotKey(int(hwnd), int(hotkey_id))
        except Exception:
            return
