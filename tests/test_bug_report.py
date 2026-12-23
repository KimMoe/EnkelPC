"""Tests for the privacy-safe bug report, dialog, settings button and crash hook."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import config.settings as settings
import main as main_module
from platform_layer import bug_report as br
from platform_layer.mock_backend import MockBackend

APP = QApplication.instance() or QApplication([])
FAKE_KEY = "AIza" + "SyD3adB33fFakeKey0123456789abcd"


def _make_root(tmp: str) -> Path:
    root = Path(tmp)
    (root / "data").mkdir()
    (root / "data" / "enkelpc.log").write_text(
        "line one\n"
        f"GEMINI_API_KEY={FAKE_KEY}\n"
        "Opening C:\\Users\\kimar\\OneDrive\\Bilder\\x.jpg\n"
        "contact ola.nordmann@example.no\n"
        "æøå works\n",
        encoding="utf-8",
    )
    return root


class SanitizeTests(unittest.TestCase):
    def test_redactions(self) -> None:
        s = br.sanitize_report_text
        self.assertNotIn("AIza", s(f"key {FAKE_KEY} end"))
        self.assertIn("<SKJULT_API_NØKKEL>", s(f"key {FAKE_KEY}"))
        self.assertNotIn("sk-abcdefghijklmnop1234", s("x sk-abcdefghijklmnop1234 y"))
        self.assertEqual(s("GEMINI_API_KEY=abc123"), "GEMINI_API_KEY=<SKJULT>")
        self.assertIn("password=<SKJULT>", s("password: hunter2"))
        self.assertEqual(s("Authorization: Bearer abc.def-123=="), "Authorization: Bearer <SKJULT>")
        self.assertEqual(s(r"C:\Users\kimar\OneDrive\Bilder"), r"C:\Users\<bruker>\OneDrive\Bilder")
        self.assertEqual(s("/home/kim/app"), "/home/<bruker>/app")
        self.assertEqual(s("mail kim@example.com now"), "mail <e-post> now")


class BuildReportTests(unittest.TestCase):
    def test_build_contains_everything_and_no_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _make_root(tmp)
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_KEY, "GEMINI_MODEL": "gemini-test"}):
                rep = br.build_bug_report(root, user_note="Jeg trykket på Rydd", error_traceback="Traceback: ValueError boom")
            self.assertIn(f"Versjon: {settings.APP_VERSION}", rep)
            self.assertIn("System:", rep)
            self.assertIn("gemini-test", rep)
            self.assertIn("Jeg trykket på Rydd", rep)
            self.assertIn("ValueError boom", rep)
            self.assertIn("æøå works", rep)
            self.assertIn(r"C:\Users\<bruker>\OneDrive", rep)
            self.assertNotIn("AIza", rep)
            self.assertNotIn("kimar", rep)
            self.assertNotIn("example.no", rep)
            self.assertIn("Norsk stemme (Piper): mangler", rep)

    def test_missing_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("ingen loggfil", br.build_bug_report(Path(tmp)))

    def test_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = br.save_bug_report("Hei æøå\n", Path(tmp) / "feilrapporter")
            self.assertTrue(p.name.startswith("EnkelPC-feilrapport_") and p.suffix == ".txt")
            self.assertEqual(p.read_text(encoding="utf-8"), "Hei æøå\n")
            p2 = br.save_bug_report("b", Path(tmp) / "feilrapporter")
            self.assertNotEqual(p, p2)

    def test_mailto(self) -> None:
        short = br.build_mailto_url("Kort rapport æøå")
        self.assertTrue(short.startswith("mailto:?subject="))
        self.assertIn("Kort rapport æøå", unquote(short))
        long = br.build_mailto_url("x æ " * 3000, Path("C:/Users/kimar/r.txt"))
        self.assertLessEqual(len(long), br.MAILTO_MAX_LEN)
        self.assertIn("forkortet", unquote(long))
        self.assertNotIn("kimar", unquote(long))


class DialogTests(unittest.TestCase):
    def test_dialog_preview_copy_save(self) -> None:
        from ui.bug_report_dialog import COPIED_MSG, BugReportDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = _make_root(tmp)
            backend = MockBackend()
            d = BugReportDialog(root, backend=backend, prefs={"theme": "dark", "large_text": True}, error_traceback="boom")
            self.assertIn("boom", d.preview.toPlainText())
            d.note_edit.setPlainText("Prøvde å åpne bilder")
            self.assertIn("Prøvde å åpne bilder", d.preview.toPlainText())
            d.copy_btn.click()
            clip = QApplication.clipboard().text()
            self.assertIn("Prøvde å åpne bilder", clip)
            self.assertNotIn("AIza", clip)
            self.assertEqual(d.status_label.text(), COPIED_MSG)
            files = list((root / "data" / "feilrapporter").glob("*.txt"))
            self.assertEqual(len(files), 1)
            d.folder_btn.click()
            d.email_btn.click()
            self.assertTrue(d.status_label.text())
            d.close()


class SettingsAndHookTests(unittest.TestCase):
    def test_settings_button(self) -> None:
        from ui.settings_view import SettingsView

        v = SettingsView()
        got = []
        v.bug_report_requested.connect(lambda: got.append(1))
        self.assertEqual(v.bug_report_btn.text(), "Send feilrapport")
        self.assertIn(settings.APP_VERSION, v.version_label.text())
        v.bug_report_btn.click()
        self.assertEqual(got, [1])

    def test_main_window_opens_dialog(self) -> None:
        from ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(settings, "USER_PREFS_PATH", Path(tmp) / "p.json"):
                w = MainWindow(backend=MockBackend())
                d = w.build_bug_report_dialog("tb text")
                self.assertIn("tb text", d.preview.toPlainText())
                d.close()
                w.close()

    def test_exception_hook_logs_without_dialog(self) -> None:
        old = sys.excepthook
        try:
            main_module.install_exception_hook(lambda: None)
            with mock.patch("config.settings.get_logger") as gl, mock.patch("PySide6.QtWidgets.QMessageBox.exec") as ex:
                try:
                    raise RuntimeError("crash test")
                except RuntimeError:
                    sys.excepthook(*sys.exc_info())
                gl.return_value.error.assert_called_once()
                self.assertIn("crash test", gl.return_value.error.call_args[0][1])
                ex.assert_not_called()
        finally:
            sys.excepthook = old


def _flush() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    for _ in range(5):
        APP.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


HOOK = "https://discord.com/api/webhooks/123456789/abcDEF-token_XYZ"


class WebhookTests(unittest.TestCase):
    def test_redacts_webhook(self) -> None:
        s = br.sanitize_report_text(f"url {HOOK} end\nBUG_REPORT_WEBHOOK_URL=foo")
        self.assertNotIn("abcDEF", s)
        self.assertIn("<SKJULT_WEBHOOK_URL>", s)
        self.assertIn("BUG_REPORT_WEBHOOK_URL=<SKJULT>", s)
        self.assertNotIn("discordapp", br.sanitize_report_text("https://discordapp.com/api/webhooks/1/x"))

    def test_get_url(self) -> None:
        with mock.patch.dict(os.environ, {"BUG_REPORT_WEBHOOK_URL": "  " + HOOK + " "}):
            self.assertEqual(br.get_bug_report_webhook_url(), HOOK)

    def test_send_success_multipart(self) -> None:
        for code in (200, 204):
            with mock.patch("requests.post") as post:
                post.return_value.status_code = code
                ok, msg = br.send_bug_report_webhook("rapport æøå", HOOK, user_note="notat")
                self.assertTrue(ok)
                self.assertEqual(msg, br.WEBHOOK_OK_MSG)
                kw = post.call_args.kwargs
                self.assertIn("EnkelPC feilrapport", kw["data"]["content"])
                self.assertIn("notat", kw["data"]["content"])
                self.assertLess(len(kw["data"]["content"]), 1800)
                name, body, ctype = kw["files"]["file"]
                self.assertTrue(name.endswith(".txt"))
                self.assertEqual(body.decode("utf-8"), "rapport æøå")
                self.assertIn("text/plain", ctype)

    def test_send_failures_no_leak(self) -> None:
        with mock.patch("requests.post", side_effect=OSError(HOOK)):
            ok, msg = br.send_bug_report_webhook("r", HOOK)
        self.assertFalse(ok)
        self.assertNotIn("discord", msg)
        self.assertIn("Kunne ikke sende", msg)
        with mock.patch("requests.post") as post:
            post.return_value.status_code = 500
            ok, msg = br.send_bug_report_webhook("r", HOOK)
        self.assertFalse(ok)
        self.assertNotIn("discord", msg)
        self.assertFalse(br.send_bug_report_webhook("r", "http://x")[0])

    def test_dialog_buttons_by_env(self) -> None:
        from ui.bug_report_dialog import BugReportDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = _make_root(tmp)
            with mock.patch.dict(os.environ, {"BUG_REPORT_WEBHOOK_URL": HOOK}):
                d = BugReportDialog(root)
                self.assertFalse(d.send_btn.isHidden())
                self.assertEqual(d.send_btn.text(), "Send feilrapport nå")
                self.assertTrue(d.email_btn.isHidden())
                self.assertNotIn("abcDEF", d.preview.toPlainText())
                with mock.patch("requests.post") as post:
                    post.return_value.status_code = 204
                    d.send_btn.click()
                    self.assertFalse(d.send_btn.isEnabled())
                    d._send_worker.wait(5000)
                    _flush()
                self.assertEqual(d.status_label.text(), br.WEBHOOK_OK_MSG)
                self.assertTrue(list((root / "data" / "feilrapporter").glob("*.txt")))
                d.close()
            with mock.patch.dict(os.environ, {"BUG_REPORT_WEBHOOK_URL": ""}):
                d2 = BugReportDialog(root)
                self.assertTrue(d2.send_btn.isHidden())
                self.assertFalse(d2.email_btn.isHidden())
                d2.close()
            for dlg in (d, d2):
                dlg.deleteLater()
            _flush()


if __name__ == "__main__":
    unittest.main()
