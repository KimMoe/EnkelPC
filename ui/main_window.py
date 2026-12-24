"""Main window for EnkelPC: sleek sidebar, 4 focused views, non-blocking QThread workers, and hotkey."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import QBuffer, QIODevice, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from actions.base import ActionContext, ActionResult
from actions.everyday_actions import format_family_screenshot_saved_no, save_family_screenshot_bytes
from actions.file_explainer import inspect_file_for_explanation
from actions.registry import ActionRegistry
from ai.screen_risk import parse_screen_risk
from ai.gemini_provider import GeminiProvider
from config.settings import (
    get_logger,
    MAX_PINNED_SHORTCUTS,
    load_catalog,
    load_pinned_shortcuts,
    load_routines,
    load_user_prefs,
    pin_shortcut,
    unpin_shortcut,
    save_user_prefs,
)
from platform_layer import create_backend
from platform_layer.base import PlatformBackend, SystemStatus
from safety.link_inspector import inspect_text_or_link, resolve_safe_official_site
from ui.files_view import FilesView
from ui.home_view import ChatMessage, HomeView
from voice.audio_io import MicRecorder, SpeechPlayer
from voice.stt import GeminiSpeechToText, SpeechToTextProvider, TranscriptionResult
from voice.tts import SpeechAudioResult, TextToSpeechProvider, create_default_tts
from ui.safety_view import SafetyView
from ui.settings_view import SettingsView
from ui.theme import build_stylesheet

_WM_HOTKEY = 0x0312
_HOTKEY_ID = 101
_ASYNC_LEVEL1_ACTIONS: frozenset[str] = frozenset({"turn_on_wifi"})
_ASYNC_LEVEL2_ACTIONS: frozenset[str] = frozenset({"install_app", "switch_wifi", "print_document"})


def _is_worker_running(worker) -> bool:
    """Return True only if worker is a live QThread that is running; never raises on deleted C++ objects."""
    if worker is None:
        return False
    try:
        if not shiboken6.isValid(worker):
            return False
        return bool(worker.isRunning())
    except RuntimeError:
        return False


class StatusWorker(QThread):
    """Background worker querying Wi-Fi, all fixed disks, printer, and sound without blocking the GUI."""

    status_ready = Signal(object)

    def __init__(self, backend: PlatformBackend, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._backend = backend

    def run(self) -> None:
        try:
            status = self._backend.get_system_status()
            self.status_ready.emit(status)
        except Exception as exc:
            get_logger().warning("StatusWorker error: %s", exc)


class FileSearchWorker(QThread):
    """Background worker for file searches across Known Folders or fixed drives."""

    results_ready = Signal(int, object)

    def __init__(
        self,
        backend: PlatformBackend,
        request_id: int,
        query: str,
        category: str,
        sort_by: str,
        scope: str,
        limit: int = 50,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._request_id = request_id
        self._query = query
        self._category = category
        self._sort_by = sort_by
        self._scope = scope
        self._limit = limit

    def run(self) -> None:
        try:
            entries = self._backend.search_files(
                query=self._query,
                category=self._category,
                sort_by=self._sort_by,
                limit=self._limit,
                scope=self._scope,
            )
        except Exception as exc:
            get_logger().warning("FileSearchWorker error: %s", exc)
            entries = []
        self.results_ready.emit(self._request_id, entries)


class ActionWorker(QThread):
    """Background worker for slow actions (Wi-Fi radio on, winget install, Wi-Fi switch, print)."""

    action_finished = Signal(object)

    def __init__(
        self,
        registry: ActionRegistry,
        action_name: str,
        params: dict[str, Any],
        ctx: ActionContext,
        confirmed: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._registry = registry
        self._action_name = action_name
        self._params = dict(params)
        self._ctx = ctx
        self._confirmed = confirmed

    def run(self) -> None:
        try:
            result = self._registry.execute(self._action_name, self._params, self._ctx, confirmed=self._confirmed)
        except Exception as exc:
            result = ActionResult(ok=False, message_no=f"Noe gikk galt under utførelsen: {exc}")
        self.action_finished.emit(result)


class SpeechToTextWorker(QThread):
    """Run speech-to-text transcription off the UI thread."""

    done = Signal(object)

    def __init__(self, provider: SpeechToTextProvider, wav_bytes: bytes) -> None:
        super().__init__()
        self._provider = provider
        self._wav_bytes = wav_bytes

    def run(self) -> None:
        try:
            result = self._provider.transcribe(self._wav_bytes)
        except Exception as exc:
            get_logger().warning("SpeechToTextWorker failed: %s", exc)
            result = TranscriptionResult(
                ok=False,
                error_no="Klarte ikke å tolke talen akkurat nå. Prøv gjerne igjen.",
                provider="gemini",
            )
        self.done.emit(result)


class TextToSpeechWorker(QThread):
    """Synthesize Norwegian speech audio off the UI thread."""

    done = Signal(int, object)

    def __init__(self, provider: TextToSpeechProvider, text: str, seq: int) -> None:
        super().__init__()
        self._provider = provider
        self._text = text
        self._seq = seq

    def run(self) -> None:
        try:
            result = self._provider.synthesize(self._text)
        except Exception as exc:
            get_logger().warning("TextToSpeechWorker failed: %s", exc)
            result = SpeechAudioResult(
                ok=False,
                error_no="Klarte ikke å lage tale akkurat nå. Prøv gjerne igjen.",
                provider="composite",
            )
        self.done.emit(self._seq, result)


class MainWindow(QMainWindow):
    """Top-level EnkelPC application window."""

    def __init__(self, backend: PlatformBackend | None = None) -> None:
        super().__init__()
        self._logger = get_logger()
        self.backend = backend or create_backend()
        self.catalog = load_catalog()
        self.prefs = load_user_prefs()
        self.routines = load_routines()
        self.registry = ActionRegistry()
        self.ai = GeminiProvider()
        self.stt: SpeechToTextProvider = GeminiSpeechToText()
        self.tts: TextToSpeechProvider = create_default_tts()
        self.mic_recorder = MicRecorder(self)
        self.speech_player = SpeechPlayer(self)
        self._stt_worker: SpeechToTextWorker | None = None
        self._tts_worker: TextToSpeechWorker | None = None
        self._tts_seq = 0
        self._speaking_msg: ChatMessage | None = None

        self._pending_action: tuple[str, dict[str, Any]] | None = None
        self._captured_png: bytes = b""
        self._screen_from_query = False
        self._conversation: list[dict[str, str]] = []
        self._hotkey_registered = False
        self._hotkey_status = "Avslått"
        self._status_worker: StatusWorker | None = None
        self._action_worker: ActionWorker | None = None
        self._file_worker: FileSearchWorker | None = None
        self._file_search_seq = 0
        self._pending_file_search: tuple[str, str, str, str] = ("", "all", "recent", "known")

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._start_file_search)

        self.setWindowTitle("EnkelPC")
        self.resize(1280, 820)
        self.setMinimumSize(960, 660)

        root = QWidget()
        root.setObjectName("CentralRoot")
        self.setCentralWidget(root)

        main_lay = QHBoxLayout(root)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        self._sidebar = self._build_sidebar()
        main_lay.addWidget(self._sidebar)

        self._stack = QStackedWidget()
        self.home_view = HomeView()
        self.safety_view = SafetyView()
        self.files_view = FilesView()
        self.settings_view = SettingsView()

        self._stack.addWidget(self.home_view)      # 0
        self._stack.addWidget(self.safety_view)    # 1
        self._stack.addWidget(self.files_view)     # 2
        self._stack.addWidget(self.settings_view)  # 3
        main_lay.addWidget(self._stack, 1)

        self._wire_signals()
        self._apply_theme_and_mode()
        self.refresh_all_views()
        self._sync_hotkey()
        self.switch_tab(0)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(224)

        lay = QVBoxLayout(sidebar)
        lay.setContentsMargins(16, 22, 16, 20)
        lay.setSpacing(8)

        brand = QLabel("EnkelPC")
        brand.setObjectName("BrandTitle")
        subtitle = QLabel("Din rolige PC-hjelper")
        subtitle.setObjectName("BrandSubtitle")
        lay.addWidget(brand)
        lay.addWidget(subtitle)
        lay.addSpacing(16)

        self._nav_buttons: list[QPushButton] = []
        nav_items = [
            ("🏠  Hjem", 0),
            ("🛡️  Trygghet", 1),
            ("📁  Filer", 2),
            ("⚙️  Innstillinger", 3),
        ]
        for label, idx in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self.switch_tab(i))
            self._nav_buttons.append(btn)
            lay.addWidget(btn)

        lay.addStretch(1)

        self._large_text_btn = QPushButton("Stor tekst: Av")
        self._large_text_btn.setObjectName("SimpleModeToggle")
        self._large_text_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._large_text_btn.clicked.connect(self._toggle_large_text)
        lay.addWidget(self._large_text_btn)

        return sidebar

    def _wire_signals(self) -> None:
        # Home
        self.home_view.command_submitted.connect(self.handle_user_command)
        self.home_view.screen_explain_requested.connect(lambda: self.start_screen_explain(from_query=False))
        self.home_view.screen_send_approved.connect(self._explain_home_screenshot)
        self.home_view.screen_cancelled.connect(self._cancel_home_screenshot)
        self.home_view.pin_requested.connect(self._pin_query)
        self.home_view.unpin_requested.connect(self._unpin_query)
        self.home_view.status_refresh_requested.connect(self.refresh_status)
        self.home_view.open_files_requested.connect(lambda: self.switch_tab(2))
        self.home_view.confirmation_accepted.connect(self._confirm_pending_action)
        self.home_view.confirmation_cancelled.connect(self._cancel_pending_action)
        self.home_view.official_site_requested.connect(self._open_verified_url)
        self.home_view.conversation_cleared.connect(self._clear_conversation_memory)
        self.home_view.photo_open_requested.connect(self._open_photo_file)
        self.home_view.photo_folder_requested.connect(self._open_photo_folder)
        self.home_view.photo_load_more_requested.connect(self._load_more_photos)
        self.home_view.voice_toggle_requested.connect(self._toggle_voice_recording)
        self.home_view.speak_message_requested.connect(self._toggle_speak_message)
        self.mic_recorder.recording_started.connect(self._on_recording_started)
        self.mic_recorder.recording_stopped.connect(self._on_recording_stopped)
        self.mic_recorder.recording_error.connect(self._on_recording_error)
        self.speech_player.playback_finished.connect(self._on_speech_finished)
        self.speech_player.playback_error.connect(self._on_speech_error)

        # Safety
        self.safety_view.screenshot_requested.connect(self._capture_screenshot)
        self.safety_view.screenshot_approved.connect(self._analyze_captured_screenshot)
        self.safety_view.screenshot_cancelled.connect(self._clear_captured_screenshot)
        self.safety_view.screen_check_requested.connect(lambda: self.start_screen_explain(from_query=False))
        self.safety_view.text_check_requested.connect(self.run_safety_text_check)
        self.safety_view.official_site_requested.connect(self._open_official_key_or_url)

        # Files
        self.files_view.search_changed.connect(self._schedule_file_search)
        self.files_view.reveal_file_requested.connect(self._reveal_file)
        self.files_view.explain_file_requested.connect(self._inspect_file)
        self.files_view.ai_explain_approved.connect(self._explain_file_with_ai)
        self.files_view.cleanup_requested.connect(self.start_cleanup_pc)
        self.files_view.installed_apps_requested.connect(self.start_list_installed_apps)

        # Settings
        self.settings_view.prefs_updated.connect(self._update_prefs)
        self.settings_view.create_shortcut_requested.connect(self.create_desktop_shortcut)
        self.settings_view.show_onboarding_requested.connect(self.show_onboarding)
        self.settings_view.bug_report_requested.connect(self.open_bug_report_dialog)
        self.settings_view.api_setup_requested.connect(self.open_api_setup_dialog)
        self.settings_view.check_update_requested.connect(self.check_for_updates)

    def _make_context(self) -> ActionContext:
        return ActionContext(
            backend=self.backend,
            catalog=self.catalog,
            user_prefs=self.prefs,
            routines=self.routines,
        )

    def switch_tab(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if index == 2:
            q, cat, sort_by, scope = self.files_view.current_search_params()
            self._pending_file_search = (q, cat, sort_by, scope)
            self._start_file_search()
        elif index == 3:
            self.settings_view.load_state(self.prefs, self.ai.is_configured, self._hotkey_status)

    def _apply_theme_and_mode(self) -> None:
        theme = str(self.prefs.get("theme", "light"))
        large_text = bool(self.prefs.get("large_text", False))
        self.setStyleSheet(build_stylesheet(theme=theme, large_text=large_text))
        self._sidebar.setFixedWidth(258 if large_text else 224)
        self._large_text_btn.setText("Stor tekst: PÅ" if large_text else "Stor tekst: Av")
        self._large_text_btn.setProperty("active", "true" if large_text else "false")
        self._large_text_btn.style().unpolish(self._large_text_btn)
        self._large_text_btn.style().polish(self._large_text_btn)
        self.home_view.set_appearance(theme, large_text)
        self.files_view.set_appearance(theme, large_text)
        self.safety_view.set_appearance(theme, large_text)

    # «Kom i gang» onboarding + desktop shortcut ------------------------------
    def maybe_show_onboarding(self) -> None:
        """Called from main.py after show(); opens the wizard on first run only."""
        if not bool(self.prefs.get("onboarding_completed", False)):
            QTimer.singleShot(150, self.show_onboarding)

    def build_onboarding_dialog(self) -> "OnboardingDialog":
        from ui.onboarding_dialog import OnboardingDialog

        dialog = OnboardingDialog(prefs=self.prefs, has_shortcut=self.backend.has_desktop_shortcut(), parent=self)
        if not self.windowIcon().isNull():
            dialog.setWindowIcon(self.windowIcon())
        dialog.large_text_changed.connect(lambda v: self._update_prefs({"large_text": bool(v)}))
        dialog.theme_changed.connect(lambda t: self._update_prefs({"theme": str(t)}))
        dialog.shortcut_requested.connect(self.create_desktop_shortcut)
        dialog.onboarding_finished.connect(lambda _done: self._update_prefs({"onboarding_completed": True}))
        return dialog

    def show_onboarding(self) -> None:
        dialog = self.build_onboarding_dialog()
        self._onboarding_dialog = dialog
        dialog.open()

    def build_bug_report_dialog(self, error_traceback: str = ""):  # noqa: ANN201
        from config.paths import get_app_home
        from ui.bug_report_dialog import BugReportDialog

        dialog = BugReportDialog(get_app_home(), backend=self.backend, prefs=self.prefs, error_traceback=error_traceback, parent=self)
        if not self.windowIcon().isNull():
            dialog.setWindowIcon(self.windowIcon())
        return dialog

    def open_bug_report_dialog(self, error_traceback: str = "") -> None:
        dialog = self.build_bug_report_dialog(error_traceback if isinstance(error_traceback, str) else "")
        self._bug_report_dialog = dialog
        dialog.open()

    # «AI-nøkkel og feilrapport» + «Se etter oppdatering» ----------------------
    def build_api_setup_dialog(self):
        from ui.api_setup_dialog import ApiSetupDialog

        dialog = ApiSetupDialog(prefs=self.prefs, parent=self)
        if not self.windowIcon().isNull():
            dialog.setWindowIcon(self.windowIcon())
        dialog.settings_saved.connect(self.reload_ai_providers)
        return dialog

    def open_api_setup_dialog(self) -> None:
        dialog = self.build_api_setup_dialog()
        self._api_setup_dialog = dialog
        dialog.open()

    def reload_ai_providers(self) -> None:
        """Recreate AI/STT providers after keys change so they work without restarting."""
        self.ai = GeminiProvider()
        self.stt = GeminiSpeechToText()
        get_logger().info("AI providers reloaded after key setup (configured: %s)", self.ai.is_configured)
        self.settings_view.load_state(self.prefs, self.ai.is_configured, self._hotkey_status)

    def check_for_updates(self) -> None:
        from config.settings import APP_VERSION, get_update_github_repo
        from ui.update_dialog import UpdateCheckWorker

        if _is_worker_running(getattr(self, "_update_check_worker", None)):
            return
        repo = get_update_github_repo()
        self.settings_view.check_update_btn.setEnabled(False)
        self.settings_view.set_setup_status("Ser etter oppdatering …")
        worker = UpdateCheckWorker(repo, APP_VERSION, self)
        worker.finished_check.connect(self._on_update_check_done)
        worker.finished.connect(worker.deleteLater)
        self._update_check_worker = worker
        worker.start()

    def _on_update_check_done(self, result) -> None:  # noqa: ANN001
        from ui.update_dialog import UpdateConfirmDialog

        self._update_check_worker = None
        self.settings_view.check_update_btn.setEnabled(True)
        self.settings_view.set_setup_status(result.message_no)
        if not (result.ok and result.update_available and result.download_url):
            return
        dialog = UpdateConfirmDialog(result.latest_version, prefs=self.prefs, parent=self)
        if not self.windowIcon().isNull():
            dialog.setWindowIcon(self.windowIcon())
        if dialog.exec() != dialog.DialogCode.Accepted:
            self.settings_view.set_setup_status("Oppdateringen ble ikke installert. Du kan oppdatere senere.")
            return
        self._start_update_download(result.download_url)

    def _start_update_download(self, download_url: str) -> None:
        from ui.update_dialog import UpdateDownloadWorker

        self.settings_view.check_update_btn.setEnabled(False)
        self.settings_view.set_setup_status("Laster ned oppdateringen … Dette kan ta noen minutter.")
        worker = UpdateDownloadWorker(download_url, self)
        worker.finished_download.connect(self._on_update_downloaded)
        worker.finished.connect(worker.deleteLater)
        self._update_download_worker = worker
        worker.start()

    def _on_update_downloaded(self, ok: bool, path_or_message: str) -> None:
        import subprocess

        self._update_download_worker = None
        self.settings_view.check_update_btn.setEnabled(True)
        if not ok:
            self.settings_view.set_setup_status(path_or_message)
            return
        try:
            subprocess.Popen([path_or_message], close_fds=True)  # noqa: S603
        except Exception as exc:  # noqa: BLE001
            get_logger().warning("Could not start update installer: %s", exc)
            self.settings_view.set_setup_status(
                "Oppdateringen ble lastet ned, men installasjonen kunne ikke startes automatisk. "
                f"Du finner installasjonsfilen her: {path_or_message}"
            )
            return
        get_logger().info("Update installer started; closing EnkelPC.")
        self.close()
        QApplication.quit()

    def create_desktop_shortcut(self) -> tuple[bool, str]:
        try:
            ok, msg = self.backend.create_desktop_shortcut()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, f"Kunne ikke lage snarvei: {exc}"
        get_logger().info("Desktop shortcut requested: ok=%s", ok)
        self.settings_view.set_setup_status(msg)
        return ok, msg

    def _toggle_large_text(self) -> None:
        self._update_prefs({"large_text": not bool(self.prefs.get("large_text", False))})

    def _update_prefs(self, updates: dict[str, Any]) -> None:
        self.prefs.update(updates)
        self.prefs = save_user_prefs(self.prefs)
        self._apply_theme_and_mode()
        self._sync_hotkey()
        self.settings_view.load_state(self.prefs, self.ai.is_configured, self._hotkey_status)

    def refresh_all_views(self) -> None:
        self.home_view.set_pinned(load_pinned_shortcuts())
        self.refresh_status()
        self._pending_file_search = ("", "all", "recent", "known")
        self._start_file_search()
        self.settings_view.load_state(self.prefs, self.ai.is_configured, self._hotkey_status)

    def refresh_status(self) -> None:
        """Query system status on a background QThread so Windows netsh/Get-Printer never freezes the GUI."""
        if _is_worker_running(self._status_worker):
            return
        worker = StatusWorker(self.backend, parent=self)
        worker.status_ready.connect(self._on_status_ready)
        self._status_worker = worker
        worker.finished.connect(lambda w=worker: self._clear_worker("_status_worker", w))
        worker.start()

    def _on_status_ready(self, status: SystemStatus) -> None:
        self.home_view.update_status(status)
        self.files_view.update_disk_status(status)

    def _clear_worker(self, attr: str, worker) -> None:
        """Drop the reference to a finished worker so a deleted C++ object is never touched again."""
        if getattr(self, attr, None) is worker:
            setattr(self, attr, None)

    def wait_for_workers(self, timeout_ms: int = 3000) -> None:
        """Wait for any active background workers to finish (useful in tests and screenshot rendering)."""
        if _is_worker_running(self._status_worker):
            self._status_worker.wait(timeout_ms)
        if _is_worker_running(self._action_worker):
            self._action_worker.wait(timeout_ms)
        if _is_worker_running(self._file_worker):
            self._file_worker.wait(timeout_ms)
        if _is_worker_running(self._stt_worker):
            self._stt_worker.wait(timeout_ms)
        if _is_worker_running(self._tts_worker):
            self._tts_worker.wait(timeout_ms)

    MAX_CONVERSATION_TURNS = 8

    def _remember(self, role: str, text: str) -> None:
        """Keep the last few chat turns so Gemini can answer follow-up questions."""
        clean = str(text or "").strip()
        if not clean:
            return
        self._conversation.append({"role": role, "text": clean})
        del self._conversation[: -self.MAX_CONVERSATION_TURNS]

    def _clear_conversation_memory(self) -> None:
        self._conversation.clear()
        self._stop_speech_playback()

    @property
    def conversation_history(self) -> list[dict[str, str]]:
        return [dict(t) for t in self._conversation]

    def _say(
        self,
        text: str,
        is_warning: bool = False,
        pinnable: bool = True,
        risk: str = "normal",
        thumbnail: Any = None,
        photo_gallery_data: dict[str, Any] | None = None,
    ) -> None:
        """Post an EnkelPC reply to the Home chat thread and remember it."""
        self.home_view.append_message(
            "EnkelPC",
            text,
            is_warning=is_warning,
            pinnable=pinnable,
            risk=risk,
            thumbnail=thumbnail,
            photo_gallery_data=photo_gallery_data,
        )
        self._remember("assistant", text)

    def handle_user_command(self, text: str) -> None:
        history = self.conversation_history
        self.home_view.append_message("Du", text)
        self._remember("user", text)
        self.home_view.hide_confirmation()
        self.home_view.hide_official_site()
        # Show the thinking bubble right away (routing may call Gemini and take a moment)
        self.home_view.show_pending(text)
        QApplication.processEvents()

        intent = self.ai.route_command(text, routines=self.routines, history=history)
        self._logger.info("Command routed (%s): %s -> %s", intent.source, text[:80], intent.action)

        if intent.action == "explain_screen":
            self.start_screen_explain(from_query=True)
            return

        if intent.action == "screenshot_for_family":
            self.start_family_screenshot()
            return

        if intent.action == "reply":
            self._say(intent.reply_no)
            return

        if intent.action in _ASYNC_LEVEL1_ACTIONS:
            if _is_worker_running(self._action_worker):
                self._say("Jeg jobber allerede med en annen oppgave. Vent et øyeblikk.")
                return
            self._say("Slår på Wi-Fi og kobler til – dette kan ta et lite øyeblikk…")
            worker = ActionWorker(
                self.registry,
                intent.action,
                intent.params,
                self._make_context(),
                confirmed=False,
                parent=self,
            )
            worker.action_finished.connect(self._handle_action_result)
            self._action_worker = worker
            worker.finished.connect(lambda w=worker: self._clear_worker("_action_worker", w))
            worker.start()
            return

        result = self.registry.execute(intent.action, intent.params, self._make_context(), confirmed=False)
        self._handle_action_result(result)

    def start_cleanup_pc(self) -> None:
        """Switch to Hjem and show the cleanup scan + confirmation card (never deletes directly)."""
        self.switch_tab(0)
        self.home_view.hide_confirmation()
        self.home_view.append_message("Du", "Rydd plass på PC-en")
        self._remember("user", "Rydd plass på PC-en")
        QApplication.processEvents()
        result = self.registry.execute("cleanup_pc", {}, self._make_context(), confirmed=False)
        self._handle_action_result(result)

    def start_list_installed_apps(self) -> None:
        """Switch to Hjem and show the read-only list of user-installed programs."""
        self.switch_tab(0)
        self.home_view.hide_confirmation()
        self.home_view.append_message("Du", "Se installerte programmer")
        self._remember("user", "Se installerte programmer")
        QApplication.processEvents()
        result = self.registry.execute("list_installed_apps", {}, self._make_context(), confirmed=False)
        self._handle_action_result(result)

    def _handle_action_result(self, result: ActionResult) -> None:
        gallery_data = result.data if result.data.get("photos") else None
        self._say(result.message_no, is_warning=result.is_warning, photo_gallery_data=gallery_data)
        if result.requires_confirmation:
            self._pending_action = (result.pending_action, dict(result.pending_params))
            self.home_view.show_confirmation(result.confirmation_title, result.confirmation_prompt)
        if result.official_site:
            label, url = result.official_site
            self.home_view.show_official_site(label, url)
        if result.data.get("prefs_changed"):
            self._apply_theme_and_mode()
        if result.data.get("open_tab") == "safety":
            self.switch_tab(1)
        self.refresh_status()

    def _confirm_pending_action(self) -> None:
        self.home_view.hide_confirmation()
        if not self._pending_action:
            return
        action_name, params = self._pending_action
        self._pending_action = None

        if action_name in _ASYNC_LEVEL2_ACTIONS:
            if _is_worker_running(self._action_worker):
                self._say("Jeg jobber allerede med en annen oppgave. Vent et øyeblikk.")
                return
            self._say("Setter i gang nå – dette kan ta et lite øyeblikk…")
            worker = ActionWorker(self.registry, action_name, params, self._make_context(), parent=self)
            worker.action_finished.connect(self._handle_action_result)
            self._action_worker = worker
            worker.finished.connect(lambda w=worker: self._clear_worker("_action_worker", w))
            worker.start()
            return

        result = self.registry.execute(action_name, params, self._make_context(), confirmed=True)
        self._handle_action_result(result)

    def _cancel_pending_action(self) -> None:
        self._pending_action = None
        self.home_view.hide_confirmation()
        self._say("Den er grei – jeg avbrøt handlingen. Ingenting ble endret.")

    # --- Pinned Home shortcuts ---
    def _pin_query(self, query: str) -> None:
        items, added = pin_shortcut(query)
        note = ""
        if not added and not self.home_view.is_pinned(query) and len(items) >= MAX_PINNED_SHORTCUTS:
            note = f"Du kan ha opptil {MAX_PINNED_SHORTCUTS} festede. Fjern en med × først."
        self.home_view.set_pinned(items, note)

    def _unpin_query(self, query: str) -> None:
        self.home_view.set_pinned(unpin_shortcut(query))

    # --- Screen capture (shared by Hjem and Trygghet) ---
    def _grab_screen_behind(self, on_ready: Any) -> None:
        """Hide EnkelPC briefly so the screenshot shows what is behind it, then restore the window."""
        self.hide()

        def _grab() -> None:
            screen = QGuiApplication.primaryScreen()
            pixmap = screen.grabWindow(0) if screen is not None else None
            self.show()
            self.raise_()
            self.activateWindow()
            if pixmap is None or pixmap.isNull():
                on_ready(None)
                return
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            pixmap.save(buf, "PNG")
            self._captured_png = bytes(buf.data())
            buf.close()
            on_ready(pixmap)

        QTimer.singleShot(250, _grab)

    def start_family_screenshot(self) -> None:
        """Hide EnkelPC briefly, capture the screen, save to Pictures, and copy to clipboard."""
        self.switch_tab(0)
        self.home_view.hide_screen_preview()
        self._grab_screen_behind(self._on_family_screenshot_grabbed)

    def _on_family_screenshot_grabbed(self, pixmap: Any) -> None:
        self.home_view._remove_thinking()
        png_bytes = self._captured_png
        self._captured_png = b""
        if pixmap is None or not png_bytes:
            self._say("Klarte ikke å ta skjermbilde akkurat nå. Prøv igjen om litt.", pinnable=False)
            return
        try:
            pictures_dir = self.backend.get_known_folder("pictures")
            saved_path = save_family_screenshot_bytes(png_bytes, pictures_dir)
        except OSError as exc:
            self._logger.warning("Failed to save family screenshot: %s", exc)
            self._say(f"Klarte ikke å lagre skjermbildet til Bilder-mappen ({exc}).", pinnable=False)
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setPixmap(pixmap)
        self._say(format_family_screenshot_saved_no(saved_path), thumbnail=pixmap)

    def start_screen_explain(self, from_query: bool = False) -> None:
        self.switch_tab(0)
        self.home_view.hide_screen_preview()
        if not self.ai.is_configured:
            self._say(
                "Skjermforklaring trenger en Gemini API-nøkkel, og den er ikke satt opp ennå.\n\n"
                "Be den som har satt opp EnkelPC om å legge inn AI-nøkkelen under Innstillinger → «AI-nøkkel og feilrapport». "
                "Alt annet i EnkelPC virker fortsatt som vanlig.",
                pinnable=from_query,
            )
            return
        self._screen_from_query = from_query
        self.home_view.set_screen_busy(True)
        self._grab_screen_behind(self._on_home_screen_grabbed)

    def _on_home_screen_grabbed(self, pixmap: Any) -> None:
        self.home_view.set_screen_busy(False)
        self.home_view._remove_thinking()
        if pixmap is None:
            self._say("Klarte ikke å ta skjermbilde akkurat nå. Prøv igjen om litt.", pinnable=False)
            return
        self.home_view.show_screen_preview(pixmap)

    def _explain_home_screenshot(self) -> None:
        png = self._captured_png
        self._captured_png = b""
        if not png:
            return
        if not self._screen_from_query:
            self.home_view.append_message("Du", "🖥️ Forklar hva som er på skjermen min")
            self._remember("user", "Forklar hva som er på skjermen min")
        self.home_view.show_pending()
        QApplication.processEvents()
        text, _official = self.ai.analyze_screenshot(png, mode="explain", catalog=self.catalog, user_prefs=self.prefs)
        severity, cleaned = parse_screen_risk(text)
        self._say(cleaned, pinnable=self._screen_from_query, risk=severity)

    def _cancel_home_screenshot(self) -> None:
        self._captured_png = b""
        self._say("Den er grei – skjermbildet ble slettet og ikke sendt noe sted.", pinnable=False)

    # --- Safety view handlers ---
    def _capture_screenshot(self, mode: str) -> None:
        def _ready(pixmap: Any) -> None:
            if pixmap is None:
                self.safety_view.show_ai_text_result("Fant ikke skjerm", "Kunne ikke ta skjermbilde akkurat nå.")
                return
            self.safety_view.show_screenshot_preview(pixmap, mode)

        self._grab_screen_behind(_ready)

    def _analyze_captured_screenshot(self, mode: str) -> None:
        png = self._captured_png
        self._captured_png = b""
        if not png:
            return
        text, official = self.ai.analyze_screenshot(
            png, mode=mode, catalog=self.catalog, user_prefs=self.prefs
        )
        title = "Vurdering av skjermbildet" if mode == "scam" else "Forklaring av skjermbildet"
        self.safety_view.show_ai_text_result(title, text, official_site=official)

    def _clear_captured_screenshot(self) -> None:
        self._captured_png = b""

    def run_safety_text_check(self, text: str) -> None:
        report = inspect_text_or_link(text, catalog=self.catalog, user_prefs=self.prefs)
        official = (
            resolve_safe_official_site(report.suspected_official_site, self.catalog, self.prefs)
            if report.suspected_official_site
            else None
        )
        extra = ""
        if self.ai.is_configured:
            extra, ai_official = self.ai.enhance_scam_text_check(text, catalog=self.catalog, user_prefs=self.prefs)
            if official is None:
                official = ai_official
        self.safety_view.show_static_report(report, official, extra_note=extra)

    def _open_official_key_or_url(self, key_or_url: str) -> None:
        if key_or_url.startswith("https://"):
            self._open_verified_url(key_or_url)
            return
        resolved = resolve_safe_official_site(key_or_url, self.catalog, self.prefs)
        if resolved:
            self._open_verified_url(resolved[1])

    def _open_verified_url(self, url: str) -> None:
        res = self.registry.execute("open_url", {"url": url}, self._make_context())
        self._say(res.message_no, is_warning=res.is_warning)

    # --- Files view handlers ---
    def _schedule_file_search(self, query: str, category: str, sort_by: str, scope: str) -> None:
        self._pending_file_search = (query, category, sort_by, scope)
        self.files_view.set_searching(True)
        self._search_timer.start()

    def _start_file_search(self) -> None:
        query, category, sort_by, scope = self._pending_file_search
        self._file_search_seq += 1
        seq = self._file_search_seq
        worker = FileSearchWorker(
            self.backend,
            request_id=seq,
            query=query,
            category=category,
            sort_by=sort_by,
            scope=scope,
            limit=50,
            parent=self,
        )
        worker.results_ready.connect(self._on_file_search_ready)
        self._file_worker = worker
        worker.finished.connect(lambda w=worker: self._clear_worker("_file_worker", w))
        worker.start()

    def _on_file_search_ready(self, request_id: int, entries: list[Any]) -> None:
        if request_id != self._file_search_seq:
            return
        self.files_view.set_files(entries)

    def _open_photo_file(self, path_str: str) -> None:
        outcome = self.backend.open_file(Path(path_str))
        self._logger.info("Open photo: %s -> %s", path_str, outcome.ok)

    def _open_photo_folder(self, folder_str: str) -> None:
        outcome = self.backend.open_folder(Path(folder_str))
        self._logger.info("Open photo folder: %s -> %s", folder_str, outcome.ok)

    def _load_more_photos(self, next_params: dict[str, Any]) -> None:
        result = self.registry.execute("search_photos", dict(next_params), self._make_context(), confirmed=False)
        self._handle_action_result(result)

    def _reveal_file(self, path_str: str) -> None:
        outcome = self.backend.reveal_in_folder(Path(path_str))
        self._logger.info("Reveal file: %s -> %s", path_str, outcome.ok)

    def _inspect_file(self, path_str: str) -> None:
        inspection = inspect_file_for_explanation(path_str)
        self.files_view.show_file_inspection(inspection, ai_available=self.ai.is_configured)

    def _explain_file_with_ai(self, path_str: str) -> None:
        inspection = inspect_file_for_explanation(path_str)
        if not inspection.ok or not inspection.excerpt:
            return
        ai_reply = self.ai.explain_file_excerpt(inspection.file_name, inspection.excerpt)
        if ai_reply:
            self.files_view.show_ai_explanation(inspection.file_name, ai_reply)
        else:
            self.files_view.show_ai_explanation(
                inspection.file_name,
                "Klarte ikke å kontakte Gemini akkurat nå. Her er den lokale forhåndsvisningen:\n\n"
                + inspection.offline_preview_no,
            )

    # --- Voice (Snakk) & Read Aloud (Les opp) ---
    def _toggle_voice_recording(self) -> None:
        if self.mic_recorder.is_recording:
            self.mic_recorder.stop()
            return
        if _is_worker_running(self._stt_worker):
            return
        self._stop_speech_playback()
        self.mic_recorder.start()

    def _on_recording_started(self) -> None:
        self.home_view.set_voice_state("recording")

    def _on_recording_error(self, message_no: str) -> None:
        self.home_view.set_voice_state("error", message_no)

    def _on_recording_stopped(self, wav_bytes: bytes) -> None:
        self.home_view.set_voice_state("transcribing")
        worker = SpeechToTextWorker(self.stt, wav_bytes)
        self._stt_worker = worker
        worker.finished.connect(lambda w=worker: self._clear_worker("_stt_worker", w))
        worker.done.connect(self._on_stt_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_stt_done(self, result: TranscriptionResult) -> None:
        if result.ok and result.text:
            self.home_view.insert_transcribed_text(result.text)
        else:
            self.home_view.set_voice_state(
                "error",
                result.error_no or "Klarte ikke å tolke talen. Prøv gjerne igjen.",
            )

    def _toggle_speak_message(self, msg: ChatMessage) -> None:
        if self._speaking_msg is msg:
            self._stop_speech_playback()
            return
        self._stop_speech_playback()
        self._tts_seq += 1
        seq = self._tts_seq
        self._speaking_msg = msg
        self.home_view.set_speaking_message(msg, "loading")
        worker = TextToSpeechWorker(self.tts, msg.text, seq)
        self._tts_worker = worker
        worker.finished.connect(lambda w=worker: self._clear_worker("_tts_worker", w))
        worker.done.connect(self._on_tts_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_tts_done(self, seq: int, result: SpeechAudioResult) -> None:
        if seq != self._tts_seq or self._speaking_msg is None:
            return
        if result.ok and result.audio_bytes:
            self.home_view.set_speaking_message(self._speaking_msg, "playing")
            self.speech_player.play_bytes(result.audio_bytes, result.audio_format)
        else:
            self._speaking_msg = None
            self.home_view.set_speaking_message(None, "idle")
            self.home_view.set_voice_state(
                "error",
                result.error_no or "Klarte ikke å lese opp svaret akkurat nå.",
            )

    def _on_speech_finished(self) -> None:
        self._speaking_msg = None
        self.home_view.set_speaking_message(None, "idle")

    def _on_speech_error(self, message_no: str) -> None:
        self._speaking_msg = None
        self.home_view.set_speaking_message(None, "idle")
        self.home_view.set_voice_state("error", message_no)

    def _stop_speech_playback(self) -> None:
        self._tts_seq += 1
        self._speaking_msg = None
        self.speech_player.stop(emit_finished=False)
        self.home_view.set_speaking_message(None, "idle")

    # --- Global Hotkey ---
    def _sync_hotkey(self) -> None:
        hwnd = int(self.winId())
        if self._hotkey_registered:
            self.backend.unregister_global_hotkey(hwnd, _HOTKEY_ID)
            self._hotkey_registered = False
        if bool(self.prefs.get("hotkey_enabled", True)):
            ok, msg = self.backend.register_global_hotkey(hwnd, _HOTKEY_ID)
            self._hotkey_registered = ok
            self._hotkey_status = msg
        else:
            self._hotkey_status = "Slått av i innstillinger."

    def nativeEvent(self, event_type: Any, message: Any) -> tuple[bool, int]:  # noqa: N802
        if sys.platform == "win32" and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self.showNormal()
                    self.raise_()
                    self.activateWindow()
                    self.switch_tab(0)
                    self.home_view.focus_command_input()
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._search_timer.stop()
        self.mic_recorder.cancel()
        self._stop_speech_playback()
        self.wait_for_workers(timeout_ms=2000)
        if self._hotkey_registered:
            self.backend.unregister_global_hotkey(int(self.winId()), _HOTKEY_ID)
            self._hotkey_registered = False
        super().closeEvent(event)
