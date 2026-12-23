"""Tests for the app icon, desktop shortcut helpers and the «Kom i gang» onboarding wizard."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import config.settings as settings
import main as main_module
from platform_layer import shortcut as sc
from platform_layer.mock_backend import MockBackend

ROOT = Path(__file__).resolve().parent.parent
APP = QApplication.instance() or QApplication([])


class IconTests(unittest.TestCase):
    def test_icon_files_are_valid_images(self) -> None:
        from PIL import Image

        png = ROOT / "assets" / "enkelpc.png"
        ico = ROOT / "assets" / "enkelpc.ico"
        self.assertTrue(png.exists() and ico.exists())
        with Image.open(png) as im:
            self.assertEqual(im.size, (256, 256))
        with Image.open(ico) as im:
            self.assertEqual(im.format, "ICO")
            self.assertIn((16, 16), im.info.get("sizes", set()))
            self.assertIn((256, 256), im.info.get("sizes", set()))

    def test_get_icon_path_prefers_ico(self) -> None:
        self.assertEqual(main_module.get_icon_path().name, "enkelpc.ico")


class PrefsTests(unittest.TestCase):
    def test_default_false_save_true_and_preserve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "user_prefs.json"
            self.assertFalse(settings.load_user_prefs(path)["onboarding_completed"])
            path.write_text(json.dumps({"bank": "dnb", "theme": "dark", "large_text": True}), encoding="utf-8")
            prefs = settings.load_user_prefs(path)
            self.assertFalse(prefs["onboarding_completed"])
            prefs["onboarding_completed"] = True
            settings.save_user_prefs(prefs, path)
            again = settings.load_user_prefs(path)
            self.assertTrue(again["onboarding_completed"])
            self.assertEqual(again["bank"], "dnb")
            self.assertEqual(again["theme"], "dark")
            self.assertTrue(again["large_text"])


class ShortcutTests(unittest.TestCase):
    def test_resolve_prefers_venv_pythonw(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pw = root / ".venv" / "Scripts" / "pythonw.exe"
            pw.parent.mkdir(parents=True)
            pw.write_bytes(b"")
            self.assertEqual(sc.resolve_pythonw_executable(root), pw)

    def test_resolve_falls_back_to_sys_executable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = sc.resolve_pythonw_executable(Path(tmp))
            self.assertIn(result.name, ("pythonw.exe", Path(sys.executable).name))

    def test_shortcut_path_and_spec(self) -> None:
        root, desk = Path("/app/EnkelPC"), Path("/home/desk")
        self.assertEqual(sc.get_desktop_shortcut_path(desk), desk / "EnkelPC.lnk")
        spec = sc.build_shortcut_spec(root, desk)
        self.assertEqual(spec["ENKELPC_LNK"], str(desk / "EnkelPC.lnk"))
        self.assertTrue(spec["ENKELPC_ARGS"].endswith('main.py"'))
        self.assertEqual(spec["ENKELPC_WORKDIR"], str(root))
        self.assertTrue(spec["ENKELPC_ICON"].endswith("enkelpc.ico,0"))
        self.assertIn("EnkelPC", spec["ENKELPC_DESC"])

    def test_command_uses_env_vars_and_no_execution_policy(self) -> None:
        cmd = sc.build_shortcut_command()
        self.assertEqual(cmd[:2], ["powershell.exe", "-NoProfile"])
        joined = " ".join(cmd)
        self.assertNotIn("ExecutionPolicy", joined)
        self.assertNotIn(".ps1", joined)
        for var in ("ENKELPC_LNK", "ENKELPC_TARGET", "ENKELPC_ARGS", "ENKELPC_ICON"):
            self.assertIn("$env:" + var, joined)

    def test_create_passes_paths_via_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            desk = Path(tmp) / "Desk"

            def fake_run(cmd, env, **kwargs):  # noqa: ANN001
                Path(env["ENKELPC_LNK"]).write_bytes(b"lnk")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sc.subprocess, "run", side_effect=fake_run) as run:
                ok, msg = sc.create_desktop_shortcut_windows(Path(tmp), desk)
            self.assertTrue(ok, msg)
            self.assertTrue((desk / "EnkelPC.lnk").exists())
            self.assertEqual(run.call_args.args[0], sc.build_shortcut_command())

    def test_create_reports_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(sc.subprocess, "run", return_value=mock.Mock(returncode=1)):
                ok, _ = sc.create_desktop_shortcut_windows(Path(tmp), Path(tmp))
            self.assertFalse(ok)

    def test_mock_backend_shortcut(self) -> None:
        b = MockBackend()
        self.assertFalse(b.has_desktop_shortcut())
        ok, _ = b.create_desktop_shortcut()
        self.assertTrue(ok)
        self.assertTrue(b.has_desktop_shortcut())


class MainStreamsTests(unittest.TestCase):
    def test_logging_safe_without_std_streams(self) -> None:
        old_out, old_err = sys.stdout, sys.stderr
        try:
            sys.stdout = None
            sys.stderr = None
            main_module.ensure_std_streams()
            self.assertIsNotNone(sys.stdout)
            self.assertIsNotNone(sys.stderr)
            print("hello")
            sys.stderr.write("x")
            settings.get_logger().info("logging works without console")
        finally:
            sys.stdout, sys.stderr = old_out, old_err


class OnboardingDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "user_prefs.json"
        self.path.write_text(json.dumps({"bank": "dnb"}), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _dialog(self, has_shortcut: bool = False):  # noqa: ANN202
        from ui.onboarding_dialog import OnboardingDialog

        return OnboardingDialog(prefs=settings.load_user_prefs(self.path), has_shortcut=has_shortcut, prefs_path=self.path)

    def test_steps_signals_and_finish(self) -> None:
        d = self._dialog()
        self.assertEqual(d.step_label.text(), "Steg 1 av 3")
        self.assertFalse(d.back_btn.isEnabled())
        d.go_next()
        self.assertEqual(d.step_label.text(), "Steg 2 av 3")
        sizes, themes, shortcuts, finished = [], [], [], []
        d.large_text_changed.connect(sizes.append)
        d.theme_changed.connect(themes.append)
        d.shortcut_requested.connect(lambda: shortcuts.append(1))
        d.onboarding_finished.connect(finished.append)
        before = d.styleSheet()
        d.large_text_rb.setChecked(True)
        d.dark_rb.setChecked(True)
        self.assertEqual(sizes, [True])
        self.assertEqual(themes, ["dark"])
        self.assertNotEqual(before, d.styleSheet())
        d.go_next()
        self.assertEqual(d.next_btn.text(), "Kom i gang")
        self.assertTrue(d.shortcut_cb.isChecked())
        d.go_back()
        self.assertEqual(d.current_step(), 2)
        d.go_next()
        d.go_next()
        self.assertEqual(finished, [True])
        self.assertEqual(shortcuts, [1])
        saved = settings.load_user_prefs(self.path)
        self.assertTrue(saved["onboarding_completed"])
        self.assertEqual(saved["bank"], "dnb")
        self.assertEqual(saved["theme"], "dark")
        self.assertTrue(saved["large_text"])

    def test_skip_marks_completed(self) -> None:
        d = self._dialog(has_shortcut=True)
        self.assertFalse(d.shortcut_cb.isChecked())
        finished = []
        d.onboarding_finished.connect(finished.append)
        d.skip()
        self.assertEqual(finished, [False])
        self.assertTrue(settings.load_user_prefs(self.path)["onboarding_completed"])


class SettingsAndMainWindowTests(unittest.TestCase):
    def test_settings_buttons_emit(self) -> None:
        from ui.settings_view import SettingsView

        v = SettingsView()
        got = []
        v.create_shortcut_requested.connect(lambda: got.append("shortcut"))
        v.show_onboarding_requested.connect(lambda: got.append("onboarding"))
        self.assertEqual(v.shortcut_btn.text(), "Lag snarvei på skrivebordet")
        self.assertIn("Kom i gang", v.onboarding_btn.text())
        v.shortcut_btn.click()
        v.onboarding_btn.click()
        self.assertEqual(got, ["shortcut", "onboarding"])

    def test_main_window_wiring_without_blocking(self) -> None:
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            prefs_path = Path(tmp) / "user_prefs.json"
            with mock.patch.object(settings, "USER_PREFS_PATH", prefs_path):
                w = MainWindow(backend=MockBackend())
                w.prefs["onboarding_completed"] = False
                with mock.patch("ui.main_window.QTimer.singleShot") as single:
                    w.maybe_show_onboarding()
                    single.assert_called_once()
                    w.prefs["onboarding_completed"] = True
                    w.maybe_show_onboarding()
                    single.assert_called_once()
                d = w.build_onboarding_dialog()
                d.dark_rb.setChecked(True)
                self.assertEqual(w.prefs["theme"], "dark")
                d.go_next(); d.go_next(); d.go_next()
                self.assertTrue(w.prefs["onboarding_completed"])
                self.assertTrue(w.backend.has_desktop_shortcut())
                self.assertIn("Ferdig", w.settings_view.setup_status.text())
                w.close()


if __name__ == "__main__":
    unittest.main()
