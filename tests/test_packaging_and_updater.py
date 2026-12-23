"""Tests for frozen-app paths, in-app key store, GitHub Releases updater and packaging settings UI."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["ENKELPC_HEADLESS_TESTS"] = "1"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import env_store, paths  # noqa: E402


class _EnvGuard:
    """Save and restore selected environment variables."""

    NAMES = ("GEMINI_API_KEY", "BUG_REPORT_WEBHOOK_URL", "UPDATE_GITHUB_REPO", "LOCALAPPDATA")

    def __enter__(self):
        self.saved = {n: os.environ.get(n) for n in self.NAMES}
        return self

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class PathsTests(unittest.TestCase):
    def test_source_mode_paths(self) -> None:
        self.assertFalse(paths.is_frozen())
        self.assertEqual(paths.get_bundle_root(), PROJECT_ROOT)
        self.assertEqual(paths.get_user_data_dir(), PROJECT_ROOT / "data")
        self.assertEqual(paths.get_env_file_path(), PROJECT_ROOT / ".env")

    def test_frozen_mode_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            local = Path(tmp) / "LocalAppData"
            bundle = Path(tmp) / "Program" / "_internal"
            os.environ["LOCALAPPDATA"] = str(local)
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
                sys, "_MEIPASS", str(bundle), create=True
            ):
                self.assertTrue(paths.is_frozen())
                self.assertEqual(paths.get_bundle_root(), bundle)
                self.assertEqual(paths.get_user_data_dir(), local / "EnkelPC" / "data")
                self.assertTrue((local / "EnkelPC" / "data").is_dir())
                self.assertEqual(paths.get_env_file_path(), local / "EnkelPC" / ".env")
                dirs = paths.find_voice_dirs()
                self.assertEqual(dirs[0], local / "EnkelPC" / "data" / "voices")
                self.assertEqual(dirs[1], bundle / "data" / "voices")

    def test_frozen_shortcut_targets_exe(self) -> None:
        from platform_layer import shortcut

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "EnkelPC.exe"
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", str(exe)):
                spec = shortcut.build_shortcut_spec(Path(tmp), Path(tmp) / "Desktop")
            self.assertEqual(Path(spec["ENKELPC_TARGET"]), exe.resolve())
            self.assertEqual(spec["ENKELPC_ARGS"], "")

    def test_piper_falls_back_to_bundled_voice(self) -> None:
        from voice import tts

        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            local = Path(tmp) / "Local"
            bundle = Path(tmp) / "bundle"
            (bundle / "data" / "voices").mkdir(parents=True)
            (bundle / "data" / "voices" / "no_NO-talesyntese-medium.onnx").write_bytes(b"x")
            (bundle / "data" / "voices" / "no_NO-talesyntese-medium.onnx.json").write_text("{}")
            os.environ["LOCALAPPDATA"] = str(local)
            with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
                sys, "_MEIPASS", str(bundle), create=True
            ):
                self.assertEqual(tts.resolve_default_voices_dir(), bundle / "data" / "voices")
                user_voice = local / "EnkelPC" / "data" / "voices"
                user_voice.mkdir(parents=True)
                (user_voice / "no_NO-talesyntese-medium.onnx").write_bytes(b"x")
                (user_voice / "no_NO-talesyntese-medium.onnx.json").write_text("{}")
                self.assertEqual(tts.resolve_default_voices_dir(), user_voice)


class EnvStoreTests(unittest.TestCase):
    def test_save_preserves_other_lines_and_updates_environ(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            env = Path(tmp) / ".env"
            env.write_text(
                "# comment kept\nGEMINI_API_KEY=old-key-1234567890\nGEMINI_MODEL=gemini-3.5-flash-lite\n\nOTHER=keep\n",
                encoding="utf-8",
            )
            os.environ.pop("BUG_REPORT_WEBHOOK_URL", None)
            status = env_store.save_env_values(
                env,
                gemini_api_key="new-key-abcdefghijkl",
                webhook_url="https://discord.com/api/webhooks/123/abcDEF_-",
                update_repo="https://github.com/kim/enkelpc",
            )
            text = env.read_text(encoding="utf-8")
            self.assertIn("# comment kept", text)
            self.assertIn("GEMINI_MODEL=gemini-3.5-flash-lite", text)
            self.assertIn("OTHER=keep", text)
            self.assertIn("GEMINI_API_KEY=new-key-abcdefghijkl", text)
            self.assertNotIn("old-key", text)
            self.assertEqual(os.environ["GEMINI_API_KEY"], "new-key-abcdefghijkl")
            self.assertEqual(os.environ["UPDATE_GITHUB_REPO"], "kim/enkelpc")
            self.assertTrue(status["has_gemini_key"])
            self.assertTrue(status["has_webhook_url"])
            self.assertEqual(status["update_repo"], "kim/enkelpc")
            # Status must never contain raw secrets.
            self.assertNotIn("new-key-abcdefghijkl", str(status))
            self.assertNotIn("abcDEF", str(status))

            # Blank secrets keep the stored values.
            env_store.save_env_values(env, gemini_api_key="", webhook_url=None, update_repo=None)
            self.assertIn("GEMINI_API_KEY=new-key-abcdefghijkl", env.read_text(encoding="utf-8"))

    def test_creates_file_when_missing_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            env = Path(tmp) / "sub" / ".env"
            env_store.save_env_values(env, gemini_api_key="abcdefghijklmnop")
            self.assertTrue(env.is_file())
            with self.assertRaises(ValueError):
                env_store.save_env_values(env, webhook_url="http://example.com/not-discord")
            with self.assertRaises(ValueError):
                env_store.save_env_values(env, update_repo="not a repo")
            leftovers = [p for p in env.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, content: bytes = b"") -> None:
        self.status_code = status_code
        self._payload = payload
        self._content = content

    def json(self):
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size: int = 1):
        yield self._content

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _release(tag: str, assets: list[dict]) -> dict:
    return {"tag_name": tag, "assets": assets, "body": "notes"}


class UpdaterTests(unittest.TestCase):
    def test_parse_version(self) -> None:
        from platform_layer.updater import is_newer_version, parse_version

        self.assertEqual(parse_version("v0.9.1"), (0, 9, 1))
        self.assertEqual(parse_version("0.9.1"), (0, 9, 1))
        self.assertEqual(parse_version("1.0.0"), (1,))
        self.assertTrue(is_newer_version("v0.9.1", "0.9.0"))
        self.assertTrue(is_newer_version("1.0", "0.9.9"))
        self.assertFalse(is_newer_version("v0.9.0", "0.9.0"))
        self.assertFalse(is_newer_version("0.8.9", "0.9.0"))

    def _check(self, response, repo="kim/enkelpc"):
        import requests

        from platform_layer import updater

        with mock.patch.object(requests, "get", return_value=response) as get:
            result = updater.check_github_release(repo, current_version="0.9.0")
        return result, get

    def test_newer_release_with_setup_asset(self) -> None:
        assets = [
            {"name": "source.zip", "browser_download_url": "https://github.com/kim/enkelpc/releases/download/v0.9.1/source.zip"},
            {"name": "Other.exe", "browser_download_url": "https://github.com/kim/enkelpc/releases/download/v0.9.1/Other.exe"},
            {"name": "EnkelPC-Setup-0.9.1.exe", "browser_download_url": "https://github.com/kim/enkelpc/releases/download/v0.9.1/EnkelPC-Setup-0.9.1.exe"},
        ]
        result, get = self._check(_FakeResponse(200, _release("v0.9.1", assets)))
        self.assertTrue(result.ok)
        self.assertTrue(result.update_available)
        self.assertEqual(result.latest_version, "0.9.1")
        self.assertEqual(result.asset_name, "EnkelPC-Setup-0.9.1.exe")
        headers = get.call_args.kwargs["headers"]
        self.assertEqual(headers["User-Agent"], "EnkelPC/0.9.0")

    def test_same_version(self) -> None:
        result, _ = self._check(_FakeResponse(200, _release("v0.9.0", [{"name": "EnkelPC-Setup-0.9.0.exe", "browser_download_url": "https://github.com/x"}])))
        self.assertTrue(result.ok)
        self.assertFalse(result.update_available)
        self.assertIn("nyeste versjonen", result.message_no)

    def test_unconfigured_repo(self) -> None:
        from platform_layer import updater

        result = updater.check_github_release("", current_version="0.9.0")
        self.assertFalse(result.ok)
        self.assertIn("ikke satt opp", result.message_no)

    def test_network_and_http_errors(self) -> None:
        import requests

        from platform_layer import updater

        with mock.patch.object(requests, "get", side_effect=requests.ConnectionError("offline")):
            result = updater.check_github_release("kim/enkelpc", current_version="0.9.0")
        self.assertFalse(result.ok)
        self.assertIn("internett", result.message_no)
        result, _ = self._check(_FakeResponse(404, {}))
        self.assertFalse(result.ok)
        result, _ = self._check(_FakeResponse(403, {}))
        self.assertFalse(result.ok)
        self.assertIn("opptatt", result.message_no)

    def test_download_rejects_non_github_and_writes_atomically(self) -> None:
        import requests

        from platform_layer import updater

        with self.assertRaises(ValueError):
            updater.download_update_installer("http://github.com/a/EnkelPC-Setup.exe")
        with self.assertRaises(ValueError):
            updater.download_update_installer("https://evil.example.com/EnkelPC-Setup.exe")
        with tempfile.TemporaryDirectory() as tmp:
            url = "https://github.com/kim/enkelpc/releases/download/v0.9.1/EnkelPC-Setup-0.9.1.exe"
            with mock.patch.object(requests, "get", return_value=_FakeResponse(200, content=b"MZ" + b"\0" * 10)):
                path = updater.download_update_installer(url, Path(tmp))
            self.assertEqual(path.name, "EnkelPC-Setup-0.9.1.exe")
            self.assertTrue(path.read_bytes().startswith(b"MZ"))
            with mock.patch.object(requests, "get", return_value=_FakeResponse(200, content=b"<html>")):
                with self.assertRaises(RuntimeError):
                    updater.download_update_installer(url, Path(tmp) / "bad")


class SettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_settings_buttons_emit_signals(self) -> None:
        from ui.settings_view import SettingsView

        view = SettingsView()
        self.assertEqual(view.check_update_btn.text(), "Se etter oppdatering")
        self.assertEqual(view.api_setup_btn.text(), "AI-nøkkel og feilrapport")
        hits = {"update": 0, "keys": 0}
        view.check_update_requested.connect(lambda: hits.__setitem__("update", hits["update"] + 1))
        view.api_setup_requested.connect(lambda: hits.__setitem__("keys", hits["keys"] + 1))
        view.check_update_btn.click()
        view.api_setup_btn.click()
        self.assertEqual(hits, {"update": 1, "keys": 1})
        view.deleteLater()

    def test_api_setup_dialog_masks_and_saves(self) -> None:
        from PySide6.QtWidgets import QLineEdit

        from ui.api_setup_dialog import SAVED_PLACEHOLDER, ApiSetupDialog

        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            env = Path(tmp) / ".env"
            env.write_text("GEMINI_API_KEY=secret-key-0123456789\n", encoding="utf-8")
            dialog = ApiSetupDialog(env_path=env, prefs={"theme": "light"})
            self.assertEqual(dialog.gemini_edit.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(dialog.webhook_edit.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(dialog.gemini_edit.placeholderText(), SAVED_PLACEHOLDER)
            self.assertEqual(dialog.gemini_edit.text(), "")
            self.assertNotIn("secret-key", dialog.status_label.text())
            saved = []
            dialog.settings_saved.connect(lambda: saved.append(True))
            dialog.repo_edit.setText("kim/enkelpc")
            self.assertTrue(dialog.save())
            self.assertEqual(saved, [True])
            text = env.read_text(encoding="utf-8")
            self.assertIn("GEMINI_API_KEY=secret-key-0123456789", text)
            self.assertIn("UPDATE_GITHUB_REPO=kim/enkelpc", text)
            dialog.deleteLater()

    def test_main_window_has_update_handlers(self) -> None:
        from ui.main_window import MainWindow

        for name in ("open_api_setup_dialog", "reload_ai_providers", "check_for_updates", "_on_update_downloaded"):
            self.assertTrue(callable(getattr(MainWindow, name)))


class DefaultUpdateRepoTests(unittest.TestCase):
    def test_default_is_kimmoe_enkelpc(self) -> None:
        from config import settings

        self.assertEqual(settings.DEFAULT_UPDATE_GITHUB_REPO, "KimMoe/EnkelPC")

    def test_missing_or_empty_env_uses_default(self) -> None:
        from config import settings

        with _EnvGuard():
            os.environ.pop("UPDATE_GITHUB_REPO", None)
            with mock.patch.object(settings, "load_env", lambda *a, **k: None):
                self.assertEqual(settings.get_update_github_repo(), "KimMoe/EnkelPC")
                os.environ["UPDATE_GITHUB_REPO"] = ""
                self.assertEqual(settings.get_update_github_repo(), "KimMoe/EnkelPC")
                os.environ["UPDATE_GITHUB_REPO"] = "   "
                self.assertEqual(settings.get_update_github_repo(), "KimMoe/EnkelPC")

    def test_custom_env_value_overrides_default(self) -> None:
        from config import settings

        with _EnvGuard():
            os.environ["UPDATE_GITHUB_REPO"] = "someone/other-repo"
            with mock.patch.object(settings, "load_env", lambda *a, **k: None):
                self.assertEqual(settings.get_update_github_repo(), "someone/other-repo")

    def test_dialog_placeholder_mentions_default(self) -> None:
        from PySide6.QtWidgets import QApplication

        from ui.api_setup_dialog import ApiSetupDialog

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, _EnvGuard():
            os.environ.pop("UPDATE_GITHUB_REPO", None)
            dialog = ApiSetupDialog(env_path=Path(tmp) / ".env", prefs={"theme": "light"})
            self.assertIn("KimMoe/EnkelPC", dialog.repo_edit.placeholderText())
            dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
