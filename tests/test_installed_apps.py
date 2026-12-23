"""Tests for the installed apps overview and confirmed uninstall (Part 2 cleanup)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from actions.base import ActionContext
from actions.everyday_actions import INSTALLED_APPS_TIP_NO
from actions.registry import ActionRegistry
from ai.local_router import route_command_locally
from config.settings import load_catalog, load_routines, load_user_prefs
from platform_layer import installed_apps as ia
from platform_layer.installed_apps import InstalledApp, build_safe_uninstall_argv
from platform_layer.mock_backend import MockBackend

GUID = "{23170F69-40C1-2702-2301-000001000000}"


def ctx(b: MockBackend) -> ActionContext:
    return ActionContext(backend=b, catalog=load_catalog(), user_prefs=load_user_prefs(), routines=load_routines())


class FilterTests(unittest.TestCase):
    def test_protected_names(self) -> None:
        for name in ("Microsoft Visual C++ 2022 X64 Runtime", "Microsoft .NET Runtime - 8.0", "Microsoft Edge",
                     "Microsoft Edge WebView2 Runtime", "NVIDIA Graphics Driver 560.94", "NVIDIA PhysX System Software",
                     "Realtek High Definition Audio Driver", "Intel(R) Management Engine", "AMD Chipset Software",
                     "Vulkan Run Time Libraries", "HP Support Assistant", "Microsoft OneDrive", "EnkelPC",
                     "Security Update for Windows (KB123)", "Windows Software Development Kit",
                     "Microsoft Windows Desktop Runtime - 8.0.34 (x86)", "PlayStation(R) PC SDK Runtime",
                     "Microsoft GameInput", "Xbox Service", "vs_CoreEditorFonts", "Photos", "Copilot",
                     "Microsoft Windows Application Compatibility Fix Database", "Epic Online Services"):
            self.assertTrue(ia.is_protected_or_system_app(name, "x"), name)

    def test_flags(self) -> None:
        self.assertTrue(ia.is_protected_or_system_app("Foo", "", 1))
        self.assertTrue(ia.is_protected_or_system_app("Foo", "", 0, "Parent"))
        self.assertTrue(ia.is_protected_or_system_app("Foo", "", 0, "", "Hotfix"))
        self.assertTrue(ia.is_protected_or_system_app("", ""))
        for name in ("Audacity 3.4.2", "Steam", "Battle.net", "Discord", "VLC media player", "NVIDIA app"):
            self.assertFalse(ia.is_protected_or_system_app(name, "x"), name)

    def test_app_from_values(self) -> None:
        a = ia.app_from_values({"DisplayName": "7-Zip", "UninstallString": "MsiExec.exe /I" + GUID,
                                "WindowsInstaller": 1, "InstallDate": "20240115", "EstimatedSize": 5000}, GUID)
        self.assertEqual((a.msi_product_code, a.install_date, a.estimated_size_kb), (GUID, "2024-01-15", 5000))
        self.assertIsNone(ia.app_from_values({"DisplayName": "Foo", "UninstallString": "x.exe", "SystemComponent": 1}))
        self.assertIsNone(ia.app_from_values({"DisplayName": "Foo"}))
        self.assertEqual(ia.normalize_install_date("2024"), "")

    def test_dedupe_and_sort(self) -> None:
        apps = [InstalledApp("B", "P", estimated_size_kb=10), InstalledApp("b", "p", estimated_size_kb=50),
                InstalledApp("A", "P", estimated_size_kb=50), InstalledApp("C", "", estimated_size_kb=0),
                InstalledApp("C", "", install_date="2024-01-01")]
        out = ia.dedupe_and_sort(apps)
        self.assertEqual([a.name for a in out], ["A", "b", "C"])
        self.assertEqual(out[2].install_date, "2024-01-01")


class ArgvTests(unittest.TestCase):
    def test_msi(self) -> None:
        self.assertEqual(build_safe_uninstall_argv(InstalledApp("X", msi_product_code=GUID)), ["msiexec.exe", "/x", GUID])
        a = InstalledApp("X", uninstall_string="MsiExec.exe /I" + GUID)
        self.assertEqual(build_safe_uninstall_argv(a, check_exists=False), ["msiexec.exe", "/x", GUID])
        self.assertIsNone(build_safe_uninstall_argv(InstalledApp("X", uninstall_string="msiexec /i foo"), check_exists=False))
        self.assertNotIn("/qn", build_safe_uninstall_argv(InstalledApp("X", uninstall_string=f"msiexec /x {GUID} /qn"), check_exists=False))

    def test_quoted_and_unquoted(self) -> None:
        a = InstalledApp("X", uninstall_string='"C:\\Program Files\\Audacity\\unins000.exe" /LOG')
        self.assertEqual(build_safe_uninstall_argv(a, check_exists=False), ["C:\\Program Files\\Audacity\\unins000.exe", "/LOG"])
        b = InstalledApp("X", uninstall_string="C:\\Program Files (x86)\\Steam\\uninstall.exe")
        self.assertEqual(build_safe_uninstall_argv(b, check_exists=False), ["C:\\Program Files (x86)\\Steam\\uninstall.exe"])
        c = InstalledApp("X", uninstall_string='C:\\Program Files\\Foo App\\Update.exe --uninstall -s')
        self.assertEqual(build_safe_uninstall_argv(c, check_exists=False), ["C:\\Program Files\\Foo App\\Update.exe", "--uninstall", "-s"])

    def test_rejects_hosts_and_missing(self) -> None:
        for cmd in ('cmd.exe /c del C:\\x', 'C:\\Windows\\System32\\cmd.exe /c rd', '"powershell.exe" -c x',
                    'rundll32.exe foo.dll,Bar', 'C:\\Windows\\System32\\mshta.exe http://x', 'pwsh.exe -c x',
                    'C:\\x\\script.bat', '"C:\\x\\a.exe" cmd.exe /c x', ''):
            self.assertIsNone(build_safe_uninstall_argv(InstalledApp("X", uninstall_string=cmd), check_exists=False), cmd)
        self.assertIsNone(build_safe_uninstall_argv(InstalledApp("X", uninstall_string='"C:\\nope\\u.exe"'), check_exists=True))


class ActionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.b = MockBackend()
        self.reg = ActionRegistry()

    def test_levels(self) -> None:
        self.assertEqual(self.reg.get("list_installed_apps").safety_level, 1)
        self.assertEqual(self.reg.get("uninstall_app").safety_level, 2)

    def test_list(self) -> None:
        res = self.reg.execute("list_installed_apps", {}, ctx(self.b), confirmed=False)
        self.assertFalse(res.requires_confirmation)
        self.assertIn(INSTALLED_APPS_TIP_NO, res.message_no)
        self.assertLess(res.message_no.index("Steam"), res.message_no.index("Audacity"))
        res = self.reg.execute("list_installed_apps", {"query": "zip"}, ctx(self.b), confirmed=False)
        self.assertIn("7-Zip", res.message_no)
        self.assertNotIn("Steam", res.message_no)
        self.assertEqual(self.b.recorded_actions, [])

    def test_refuses_protected(self) -> None:
        self.b.list_installed_apps()
        self.b.installed_apps.append(InstalledApp("NVIDIA Graphics Driver", "NVIDIA", estimated_size_kb=1, uninstall_string="x.exe"))
        for q in ("NVIDIA Graphics Driver", "Microsoft Edge", "Finnes ikke"):
            res = self.reg.execute("uninstall_app", {"app_name": q}, ctx(self.b), confirmed=False)
            self.assertFalse(res.requires_confirmation)
            self.assertIn("aldri Windows-deler", res.message_no)

    def test_ambiguous(self) -> None:
        self.b.list_installed_apps()
        self.b.installed_apps.append(InstalledApp("Steam Link", "Valve", uninstall_string="x.exe"))
        res = self.reg.execute("uninstall_app", {"app_name": "steam l"}, ctx(self.b), confirmed=False)
        self.assertTrue(res.requires_confirmation)
        self.b.installed_apps.append(InstalledApp("Steam VR", "Valve", uninstall_string="x.exe"))
        res = self.reg.execute("uninstall_app", {"app_name": "ste"}, ctx(self.b), confirmed=False)
        self.assertFalse(res.requires_confirmation)
        self.assertIn("flere programmer", res.message_no)

    def test_confirm_and_execute(self) -> None:
        res = self.reg.execute("uninstall_app", {"app_name": "audacity"}, ctx(self.b), confirmed=False)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params, {"app_name": "Audacity 3.4.2"})
        self.assertIn("Dette åpner Windows sin vanlige avinstallering for **Audacity 3.4.2**", res.confirmation_prompt)
        self.assertIn("Utgiver: Audacity Team", res.confirmation_prompt)
        self.assertEqual(self.b.recorded_actions, [])
        with mock.patch.object(ia.os.path, "isfile", return_value=True):
            res = self.reg.execute("uninstall_app", res.pending_params, ctx(self.b), confirmed=True)
        self.assertIn("åpnet avinstalleringen", res.message_no)
        self.assertEqual(self.b.recorded_actions[-1][0], "uninstall_app")

    def test_msi_execute(self) -> None:
        self.reg.execute("uninstall_app", {"app_name": "7-Zip 23.01 (x64)"}, ctx(self.b), confirmed=True)
        self.assertEqual(self.b.recorded_actions[-1], ("uninstall_app", f"msiexec.exe /x {GUID}"))

    def test_fallback_to_settings(self) -> None:
        self.b.list_installed_apps()
        self.b.installed_apps.append(InstalledApp("Evil", "", uninstall_string="cmd.exe /c del x"))
        res = self.reg.execute("uninstall_app", {"app_name": "Evil"}, ctx(self.b), confirmed=True)
        self.assertIn("Installerte apper", res.message_no)
        self.assertEqual(self.b.recorded_actions[-1], ("open_setting", "ms-settings:appsfeatures"))


class PaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.b = MockBackend()
        self.b.installed_apps = [InstalledApp(f"App {i:02d}", "Pub", estimated_size_kb=(1000 - i if i < 30 else 0),
                                              uninstall_string="x.exe") for i in range(45)]
        self.reg = ActionRegistry()

    def run_list(self, **p):
        return self.reg.execute("list_installed_apps", p, ctx(self.b), confirmed=False)

    def test_pages(self) -> None:
        r = self.run_list()
        self.assertIn("Viser 1–20 av 45 programmer", r.message_no)
        self.assertIn("App 19", r.message_no); self.assertNotIn("App 20", r.message_no)
        self.assertIn("… og 25 til. Skriv «Vis de 20 neste»", r.message_no)
        self.assertIn(INSTALLED_APPS_TIP_NO, r.message_no)
        r = self.run_list(offset=20, limit=20)
        self.assertIn("Viser 21–40 av 45", r.message_no)
        self.assertIn("App 20", r.message_no); self.assertNotIn("App 19", r.message_no)
        r = self.run_list(offset=100)
        self.assertEqual(r.data["shown"], 0); self.assertIn("ingen flere", r.message_no)
        r = self.run_list(offset=0, limit=100)
        self.assertIn("Viser 1–45 av 45", r.message_no); self.assertNotIn("til. Skriv", r.message_no)
        r = self.run_list(offset=-5, limit=0)
        self.assertIn("Viser 1–1 av 45", r.message_no)

    def test_bogus_query_and_unknown_size(self) -> None:
        for q in ("next_20", "page2", "all", "alle", "neste"):
            r = self.run_list(query=q, offset=20, limit=20)
            self.assertIn("Viser 21–40 av 45", r.message_no, q)
        r = self.run_list(offset=40)
        self.assertIn("**App 40** (størrelse ukjent, Pub)", r.message_no)
        self.assertIn("mange spill og programmer oppgir ikke størrelse", r.message_no)
        self.assertNotIn("Største først", r.message_no)

    def test_prompt_and_router(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "ai" / "gemini_provider.py").read_text(encoding="utf-8")
        for needle in ("offset", "limit", "next_20", "page2", "ALDRI at programmer uten oppgitt størrelse er små"):
            self.assertIn(needle, src)
        r = route_command_locally("Vis alle programmer")
        self.assertEqual((r.action, r.params), ("list_installed_apps", {"offset": 0, "limit": 100}))
        r = route_command_locally("vis de 20 neste")
        self.assertEqual((r.action, r.params), ("list_installed_apps", {"offset": 20, "limit": 20}))


class RouterTests(unittest.TestCase):
    def test_routes(self) -> None:
        self.assertEqual(route_command_locally("vis installerte programmer").action, "list_installed_apps")
        self.assertEqual(route_command_locally("Hvilke programmer har jeg?").action, "list_installed_apps")
        r = route_command_locally("Avinstaller Audacity")
        self.assertEqual((r.action, r.params), ("uninstall_app", {"app_name": "audacity"}))
        r = route_command_locally("hva er audacity")
        self.assertTrue(r is None or r.action != "uninstall_app")


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_button_and_wiring(self) -> None:
        from ui.files_view import FilesView
        v = FilesView()
        self.assertEqual(v.installed_apps_button.text(), "Se installerte programmer")
        hits = []
        v.installed_apps_requested.connect(lambda: hits.append(1))
        v.installed_apps_button.click()
        self.assertEqual(hits, [1])
        src = (Path(__file__).resolve().parents[1] / "ui" / "main_window.py").read_text(encoding="utf-8")
        self.assertIn("self.files_view.installed_apps_requested.connect(self.start_list_installed_apps)", src)
        self.assertIn('"list_installed_apps", {}', src)


if __name__ == "__main__":
    unittest.main()
