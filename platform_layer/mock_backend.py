"""Cross-platform MockBackend for Linux development, automated tests, and GUI screenshots."""

from __future__ import annotations

import os
from pathlib import Path

from config.settings import PROJECT_ROOT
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


class MockBackend(PlatformBackend):
    """Realistic Norwegian mock backend with sandboxed demo files."""

    def __init__(self, demo_root: Path | None = None) -> None:
        self.demo_root = demo_root or (PROJECT_ROOT / "demo_files")
        self._volume = 55
        self._muted = False
        self._current_wifi = "Telia-5GHZ"
        self._saved_wifi = ["Telia-5GHZ", "Telia-1D85CE"]
        self._visible_wifi = ["Telia-5GHZ", "Telia-1D85CE", "Naboens-WiFi"]
        self._wifi_radio = "on"
        self._wifi_connected = True  # tests may set False to simulate a manual disconnect
        self._wifi_details: list | None = None  # optional list of VisibleNetwork for scans
        self._audio_devices: list[AudioOutputDevice] = [
            AudioOutputDevice(
                device_id="mock-speakers-1",
                name="Høyttalere (Realtek High Definition Audio)",
                is_default=True,
                form_factor="speakers",
            ),
            AudioOutputDevice(
                device_id="mock-headset-1",
                name="Hodetelefoner (HyperX Cloud Alpha Wireless)",
                is_default=False,
                form_factor="headset",
            ),
            AudioOutputDevice(
                device_id="mock-hdmi-1",
                name="Skjermlyd (NVIDIA High Definition Audio)",
                is_default=False,
                form_factor="hdmi",
            ),
        ]
        self.audio_switch_should_fail: bool = False
        self._running_apps: list[RunningAppInfo] = [
            RunningAppInfo(pid=4201, process_name="notepad.exe", window_title="Handleliste.txt - Notisblokk", responding=False),
            RunningAppInfo(pid=4202, process_name="chrome.exe", window_title="VG - Google Chrome", responding=True),
            RunningAppInfo(pid=4203, process_name="spotify.exe", window_title="Spotify", responding=True),
        ]
        self._recycle_bin = RecycleBinStatus(item_count=14, size_bytes=257_215_692)
        self.recorded_actions: list[tuple[str, str]] = []
        self._ensure_demo_files()

    @property
    def is_mock(self) -> bool:
        return True

    def _ensure_demo_files(self) -> None:
        folders = {
            "documents": self.demo_root / "Dokumenter",
            "downloads": self.demo_root / "Nedlastinger",
            "pictures": self.demo_root / "Bilder",
            "desktop": self.demo_root / "Skrivebord",
            "music": self.demo_root / "Musikk",
            "videos": self.demo_root / "Videoer",
        }
        for path in folders.values():
            path.mkdir(parents=True, exist_ok=True)

        sample_files = {
            folders["documents"] / "Strømregning_Desember_2026.txt": (
                "Faktura fra Lyse Energi AS\n"
                "Fakturadato: 12.12.2026\n"
                "Forfallsdato: 28.12.2026\n"
                "Beløp å betale: 1 482,00 kr\n"
                "KID: 0004589123456\n"
                "Kontonummer: 3201.12.34567\n\n"
                "Merk: Hvis du har AvtaleGiro, trekkes beløpet automatisk på forfallsdato.\n"
                "For spørsmål, logg inn på Min Side eller ring kundeservice på 51 90 80 90.\n"
            ),
            folders["documents"] / "Handleliste_jul.txt": (
                "Handleliste til jul:\n"
                "- Ribbe og medisterkaker\n"
                "- Surkål og rødkål\n"
                "- Klementiner og pepperkaker\n"
                "- Kaffe og melk\n"
            ),
            folders["downloads"] / "Legetime_bekreftelse_Helsenorge.txt": (
                "Bekreftelse på time hos fastlege\n"
                "Dato: Torsdag 7. januar 2027 kl. 10:30\n"
                "Sted: Sentrum Legesenter, 2. etasje\n"
                "Husk å ta med gyldig legitimasjon. Avbestilling må skje minst 24 timer før.\n"
            ),
            folders["downloads"] / "Skattemelding_notat_2026.md": (
                "# Notat til skattemeldingen\n\n"
                "- Sjekk rentefradrag for boliglån hos Statens pensjonskasse\n"
                "- Kontroller studielån hos Lånekassen\n"
                "- Logg inn på skatteetaten.no med BankID\n"
            ),
            folders["pictures"] / "Sommerferie_Fjorden_2026.jpg": "JPEG-DEMO-PLACEHOLDER" * 1200,
            folders["pictures"] / "Familiebilde_Jul.png": "PNG-DEMO-PLACEHOLDER" * 800,
            folders["desktop"] / "Viktige_telefonnumre.txt": (
                "Viktige numre:\n"
                "- Fastlege: 51 50 10 20\n"
                "- SpareBank 1 sperretjeneste: 915 07 040\n"
                "- Politiet (ikke-akutt): 02800\n"
            ),
        }
        for path, content in sample_files.items():
            if not path.exists():
                path.write_text(content, encoding="utf-8")

    def create_desktop_shortcut(self) -> tuple[bool, str]:
        # Demo mode: simulate success without touching any real Desktop.
        self._mock_shortcut_created = True
        return True, "Ferdig! (Demo) Snarveien til EnkelPC ville nå ligget på skrivebordet."

    def has_desktop_shortcut(self) -> bool:
        return bool(getattr(self, "_mock_shortcut_created", False))

    def get_known_folder(self, folder_key: str) -> Path:
        mapping = {
            "documents": "Dokumenter",
            "downloads": "Nedlastinger",
            "pictures": "Bilder",
            "desktop": "Skrivebord",
            "music": "Musikk",
            "videos": "Videoer",
        }
        name = mapping.get(folder_key.strip().lower(), "Dokumenter")
        return self.demo_root / name

    def open_url(self, url: str) -> ActionOutcome:
        self.recorded_actions.append(("open_url", url))
        return ActionOutcome(ok=True, message_no=f"Åpnet {url} i nettleseren.")

    def open_setting(self, uri: str, label: str = "") -> ActionOutcome:
        self.recorded_actions.append(("open_setting", uri))
        shown = label or uri
        return ActionOutcome(ok=True, message_no=f"Åpnet Windows-innstillinger for {shown}.")

    def open_file(self, path: Path) -> ActionOutcome:
        self.recorded_actions.append(("open_file", str(path)))
        return ActionOutcome(ok=True, message_no=f"Åpnet {path.name}.")

    def open_folder(self, path: Path, label: str = "") -> ActionOutcome:
        self.recorded_actions.append(("open_folder", str(path)))
        shown = label or path.name
        return ActionOutcome(ok=True, message_no=f"Åpnet mappen {shown}.")

    def reveal_in_folder(self, file_path: Path) -> ActionOutcome:
        self.recorded_actions.append(("reveal_in_folder", str(file_path)))
        return ActionOutcome(ok=True, message_no=f"Viste {file_path.name} i Filutforsker.")

    def launch_app(self, target: str, label: str = "") -> ActionOutcome:
        self.recorded_actions.append(("launch_app", target))
        return ActionOutcome(ok=True, message_no=f"Åpnet {label or target}.")

    def get_printer_status(self) -> PrinterStatus:
        return PrinterStatus(
            name="Brother HL-L1242W",
            state_no="Klar",
            jobs=0,
            is_ready=True,
            details_no="Skriveren Brother HL-L1242W er klar til bruk (0 jobber i kø).",
        )

    def open_printer_queue(self) -> ActionOutcome:
        self.recorded_actions.append(("open_printer_queue", "ms-settings:printers"))
        return ActionOutcome(ok=True, message_no="Åpnet Skrivere og skannere.")

    def print_text_file(self, file_path: Path) -> ActionOutcome:
        self.recorded_actions.append(("print_text_file", str(file_path)))
        return ActionOutcome(ok=True, message_no=f"Sendte {file_path.name} til Brother HL-L1242W.")

    def get_wifi_status(self) -> WifiStatus:
        if self._wifi_radio != "on":
            return WifiStatus(
                connected=False,
                ssid="",
                signal_percent=0,
                saved_profiles=list(self._saved_wifi),
                visible_networks=[],
                details_no="Wi-Fi er slått av.",
                radio_state=self._wifi_radio,
            )
        if not self._wifi_connected or not self._current_wifi:
            return WifiStatus(
                connected=False,
                ssid="",
                signal_percent=0,
                saved_profiles=list(self._saved_wifi),
                visible_networks=list(self._visible_wifi),
                details_no="Ikke koblet til Wi-Fi akkurat nå.",
                radio_state=self._wifi_radio,
            )
        return WifiStatus(
            connected=True,
            ssid=self._current_wifi,
            signal_percent=100,
            saved_profiles=list(self._saved_wifi),
            visible_networks=list(self._visible_wifi),
            details_no=f"Tilkoblet {self._current_wifi} (100 % signal).",
            radio_state=self._wifi_radio,
        )

    def scan_visible_wifi_networks(self) -> list:
        from platform_layer.wifi_select import VisibleNetwork

        if self._wifi_radio != "on":
            return []
        if self._wifi_details is not None:
            return list(self._wifi_details)
        return [VisibleNetwork(ssid=n) for n in self._visible_wifi]

    def get_wifi_radio_state(self) -> str:
        return self._wifi_radio

    def turn_on_wifi_radio(self) -> ActionOutcome:
        self.recorded_actions.append(("turn_on_wifi_radio", self._wifi_radio))
        if self._wifi_radio in ("off",):
            self._wifi_radio = "on"
            self._current_wifi = self._current_wifi or "Telia-5GHZ"
        return ActionOutcome(ok=self._wifi_radio == "on", message_no="", data={"state": self._wifi_radio})

    def plan_wifi_switch(self, target_ssid: str) -> ActionOutcome:
        target = target_ssid.strip()
        if target not in self._saved_wifi:
            return ActionOutcome(
                ok=False,
                message_no=f"Nettverket «{target}» er ikke lagret i Windows fra før.",
            )
        if target not in self._visible_wifi:
            return ActionOutcome(
                ok=False,
                message_no=f"Nettverket «{target}» er ikke synlig akkurat nå.",
            )
        return ActionOutcome(
            ok=True,
            message_no=f"Klar til å bytte til «{target}».",
            data={"ssid": target},
        )

    def request_wifi_scan(self) -> bool:
        self.recorded_actions.append(("request_wifi_scan", ""))
        return True

    def connect_wifi(self, target_ssid: str, force: bool = False) -> ActionOutcome:
        if self._wifi_radio != "on":
            return ActionOutcome(
                ok=False,
                message_no="Wi-Fi er slått av.",
                data={"radio_off": True},
            )
        target = target_ssid.strip()
        if force:
            if target not in self._saved_wifi:
                return ActionOutcome(ok=False, message_no="Nettverket er ikke lagret i Windows fra før.")
        else:
            plan = self.plan_wifi_switch(target_ssid)
            if not plan.ok:
                return plan
        self._current_wifi = target_ssid
        self._wifi_connected = True
        self.recorded_actions.append(("connect_wifi", target_ssid))
        return ActionOutcome(ok=True, message_no=f"Koblet til Wi-Fi-nettverket «{target_ssid}».")

    def set_volume(self, mode: str, level: int | None = None) -> ActionOutcome:
        if mode == "mute":
            self._muted = True
            return ActionOutcome(ok=True, message_no="Dempet lyden på PC-en.")
        if mode == "unmute":
            self._muted = False
            return ActionOutcome(ok=True, message_no="Skrudde på lyden igjen.")
        if mode == "up":
            self._volume = min(100, self._volume + 10)
            self._muted = False
            return ActionOutcome(ok=True, message_no=f"Skrudde opp lyden til {self._volume} %.")
        if mode == "down":
            self._volume = max(0, self._volume - 10)
            return ActionOutcome(ok=True, message_no=f"Skrudde ned lyden til {self._volume} %.")
        if mode == "set" and level is not None:
            self._volume = max(0, min(100, int(level)))
            self._muted = self._volume == 0
            return ActionOutcome(ok=True, message_no=f"Satte lyden til {self._volume} %.")
        return ActionOutcome(ok=False, message_no="Ukjent lydkommando.")

    def list_audio_output_devices(self) -> list[AudioOutputDevice]:
        return [
            AudioOutputDevice(
                device_id=d.device_id,
                name=d.name,
                is_default=d.is_default,
                form_factor=d.form_factor,
            )
            for d in self._audio_devices
        ]

    def set_default_audio_output(self, device_id: str) -> ActionOutcome:
        self.recorded_actions.append(("set_default_audio_output", device_id))
        if self.audio_switch_should_fail:
            return ActionOutcome(ok=False, message_no="Kunne ikke bytte lydenhet automatisk.")
        target = next((d for d in self._audio_devices if d.device_id == device_id), None)
        if target is None:
            return ActionOutcome(ok=False, message_no="Fant ikke lydenheten.")
        for d in self._audio_devices:
            d.is_default = d.device_id == device_id
        return ActionOutcome(ok=True, message_no=f"Byttet lyden til {target.name}.")

    def power_action(self, mode: str) -> ActionOutcome:
        self.recorded_actions.append(("power_action", mode))
        labels = {
            "lock": "Låste skjermen.",
            "sleep": "Satte PC-en i hvilemodus.",
            "restart": "Starter PC-en på nytt.",
            "shutdown": "Slår av PC-en.",
        }
        if mode not in labels:
            return ActionOutcome(ok=False, message_no="Ukjent strømhandling.")
        return ActionOutcome(ok=True, message_no=labels[mode])

    def install_winget_app(self, winget_id: str, label: str) -> ActionOutcome:
        self.recorded_actions.append(("install_winget_app", winget_id))
        return ActionOutcome(ok=True, message_no=f"{label} er nå installert.")

    def get_all_disks(self) -> list[DiskInfo]:
        return [
            DiskInfo(
                drive="C:",
                root_path=str(self.demo_root),
                label="Windows",
                free_gb=197.8,
                total_gb=952.6,
            ),
            DiskInfo(
                drive="D:",
                root_path=str(self.demo_root / "Dokumenter"),
                label="Data",
                free_gb=612.4,
                total_gb=931.5,
            ),
            DiskInfo(
                drive="E:",
                root_path=str(self.demo_root / "Bilder"),
                label="Backup",
                free_gb=1420.0,
                total_gb=1863.0,
            ),
        ]

    def get_system_status(self) -> SystemStatus:
        disks = self.get_all_disks()
        primary = disks[0]
        return SystemStatus(
            wifi_label=f"{self._current_wifi} (100 %)",
            wifi_ok=True,
            disk_free_gb=primary.free_gb,
            disk_total_gb=primary.total_gb,
            printer_label="Brother HL-L1242W klar",
            printer_ok=True,
            volume_percent=self._volume,
            muted=self._muted,
            disks=disks,
        )


    def list_user_window_apps(self) -> list[RunningAppInfo]:
        apps = [
            app
            for app in self._running_apps
            if app.pid != os.getpid() and app.process_name.lower() not in PROTECTED_SYSTEM_PROCESSES
        ]
        return sorted(apps, key=lambda a: (a.responding, (a.window_title or a.process_name).casefold()))

    def close_app_process(self, pid: int, force: bool = False) -> ActionOutcome:
        if pid <= 0 or pid == os.getpid():
            return ActionOutcome(False, "Jeg kan ikke lukke EnkelPC selv.")
        target = next((a for a in self._running_apps if a.pid == pid), None)
        if target is None:
            return ActionOutcome(False, f"Fant ikke noe åpent program med prosess-ID {pid}.")
        if target.process_name.lower() in PROTECTED_SYSTEM_PROCESSES:
            return ActionOutcome(
                False,
                f"Jeg kan ikke lukke {target.process_name} fordi det er en viktig del av Windows.",
            )
        self._running_apps = [a for a in self._running_apps if a.pid != pid]
        self.recorded_actions.append(("close_app_process", f"{pid}:force={force}"))
        label = target.window_title or target.process_name
        return ActionOutcome(True, f"Lukket programmet {label}.")

    def get_recycle_bin_status(self) -> RecycleBinStatus:
        return RecycleBinStatus(
            item_count=self._recycle_bin.item_count,
            size_bytes=self._recycle_bin.size_bytes,
        )

    def empty_recycle_bin(self) -> ActionOutcome:
        self._recycle_bin = RecycleBinStatus(item_count=0, size_bytes=0)
        self.recorded_actions.append(("empty_recycle_bin", "ok"))
        return ActionOutcome(True, "Papirkurven er nå tømt.")

    def scan_safe_cleanup(self, temp_dir=None, downloads_dir=None, installer_min_age_days: int = 30):
        """Mock: never scans the real temp folder unless directories are given explicitly."""
        from platform_layer.cleanup import CleanupScanReport, scan_cleanup_dirs

        if temp_dir is None and downloads_dir is None:
            report = CleanupScanReport(
                temp_files=312,
                temp_bytes=845_000_000,
                old_installer_paths=["C:/Users/demo/Downloads/SteamSetup.exe", "C:/Users/demo/Downloads/ChromeSetup.exe"],
                old_installer_bytes=12_400_000,
            )
        else:
            report = scan_cleanup_dirs(temp_dir, downloads_dir, installer_min_age_days)
        report.recycle_bin_items = self._recycle_bin.item_count
        report.recycle_bin_bytes = self._recycle_bin.size_bytes
        return report

    def run_safe_cleanup(self, temp_dir=None, downloads_dir=None, installer_min_age_days: int = 30):
        """Mock: simulates cleanup (never deletes real temp files unless directories are given)."""
        from platform_layer.cleanup import CleanupResult, clean_cleanup_dirs

        if temp_dir is None and downloads_dir is None:
            result = CleanupResult(temp_removed=300, temp_freed_bytes=830_000_000, skipped_in_use=12,
                                   installers_removed=2, installers_freed_bytes=12_400_000)
            result.freed_bytes = result.temp_freed_bytes + result.installers_freed_bytes
            result.removed_items = result.temp_removed + result.installers_removed
        else:
            result = clean_cleanup_dirs(temp_dir, downloads_dir, installer_min_age_days)
        if self._recycle_bin.item_count > 0 or self._recycle_bin.size_bytes > 0:
            result.recycle_bin_items = self._recycle_bin.item_count
            result.recycle_bin_bytes = self._recycle_bin.size_bytes
            self.empty_recycle_bin()
            result.freed_bytes += result.recycle_bin_bytes
            result.removed_items += result.recycle_bin_items
        self.recorded_actions.append(("cleanup_pc", "ok"))
        return result

    def register_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> tuple[bool, str]:
        return True, "Hurtigtast Ctrl+Shift+Mellomrom er aktiv (Windows-funksjon)."

    def unregister_global_hotkey(self, hwnd: int, hotkey_id: int = 101) -> None:
        return

    def list_installed_apps(self) -> list:
        from platform_layer.installed_apps import InstalledApp, dedupe_and_sort, is_protected_or_system_app

        if getattr(self, "installed_apps", None) is None:
            self.installed_apps = [
                InstalledApp("Audacity 3.4.2", "Audacity Team", "3.4.2", "2024-01-10", 95_000,
                             '"C:\\Program Files\\Audacity\\unins000.exe"'),
                InstalledApp("Steam", "Valve Corporation", "2.10", "", 3_000_000,
                             "C:\\Program Files (x86)\\Steam\\uninstall.exe"),
                InstalledApp("Battle.net", "Blizzard Entertainment", "", "", 600_000,
                             '"C:\\Program Files (x86)\\Battle.net\\Battle.net.exe" --uninstall'),
                InstalledApp("7-Zip 23.01 (x64)", "Igor Pavlov", "23.01", "", 5_500,
                             "MsiExec.exe /I{23170F69-40C1-2702-2301-000001000000}",
                             "{23170F69-40C1-2702-2301-000001000000}"),
            ]
        safe = [a for a in self.installed_apps if not is_protected_or_system_app(a.name, a.publisher)]
        return dedupe_and_sort(safe)

    def _launch_uninstaller(self, argv: list[str]) -> None:
        self.recorded_actions.append(("uninstall_app", " ".join(argv)))

