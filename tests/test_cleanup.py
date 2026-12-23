"""Tests for the safe «Rydd plass på PC-en» cleanup feature (cleanup_pc)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from actions.base import ActionContext
from actions.everyday_actions import CLEANUP_REASSURANCE_NO, CleanupPcAction
from actions.registry import ActionRegistry
from ai.local_router import route_command_locally
from config.settings import load_catalog, load_routines, load_user_prefs
from platform_layer import cleanup as cl
from platform_layer.base import RecycleBinStatus
from platform_layer.mock_backend import MockBackend

OLD = time.time() - 60 * 86400


def _write(path: Path, size: int = 100, old: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if old:
        os.utime(path, (OLD, OLD))
    return path


class CleanupFsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        base = Path(self._td.name)
        self.temp = base / "Temp"
        self.dl = base / "Downloads"
        self.outside = base / "Outside"
        for d in (self.temp, self.dl, self.outside):
            d.mkdir()
        _write(self.temp / "a.tmp", 10)
        _write(self.temp / "sub" / "deep" / "b.log", 20)
        _write(self.temp / "enkelpc_play_abc.mp3", 30)
        _write(self.temp / "enkelpc_rec_abc.wav", 40)
        self.old_exe = _write(self.dl / "SteamSetup.exe", 1000, old=True)
        self.old_msi = _write(self.dl / "Tool.MSI", 2000, old=True)
        self.keep = [
            _write(self.dl / "NewSetup.exe", 50),
            _write(self.dl / "new.msi", 50),
            _write(self.dl / "faktura.pdf", 50, old=True),
            _write(self.dl / "bilde.jpg", 50, old=True),
            _write(self.dl / "brev.docx", 50, old=True),
            _write(self.dl / "arkiv.zip", 50, old=True),
            _write(self.dl / "Sub" / "Nested.exe", 50, old=True),
        ]
        self.outside_file = _write(self.outside / "precious.exe", 77, old=True)
        self.outside_tmp = _write(self.outside / "precious.tmp", 77)
        self.links_ok = True
        try:
            os.symlink(self.outside, self.temp / "linkdir", target_is_directory=True)
            os.symlink(self.outside_tmp, self.temp / "link.tmp")
            os.symlink(self.outside_file, self.dl / "link.exe")
        except (OSError, NotImplementedError):
            self.links_ok = False

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_scan_counts_only_safe_items(self) -> None:
        r = cl.scan_cleanup_dirs(self.temp, self.dl, 30)
        self.assertEqual(r.temp_files, 2)
        self.assertEqual(r.temp_bytes, 30)
        names = sorted(Path(p).name for p in r.old_installer_paths)
        self.assertEqual(names, ["SteamSetup.exe", "Tool.MSI"])
        self.assertEqual(r.old_installer_bytes, 3000)
        self.assertEqual(r.total_items, 4)
        # scan is read-only
        self.assertTrue(self.old_exe.exists() and (self.temp / "a.tmp").exists())

    def test_run_removes_only_safe_items(self) -> None:
        res = cl.clean_cleanup_dirs(self.temp, self.dl, 30)
        self.assertTrue(res.ok)
        self.assertFalse(self.old_exe.exists())
        self.assertFalse(self.old_msi.exists())
        self.assertEqual(res.installers_removed, 2)
        self.assertEqual(res.temp_removed, 2)
        self.assertEqual(res.freed_bytes, 3030)
        for p in self.keep:
            self.assertTrue(p.exists(), p)
        self.assertTrue((self.temp / "enkelpc_play_abc.mp3").exists())
        self.assertTrue((self.temp / "enkelpc_rec_abc.wav").exists())
        self.assertFalse((self.temp / "sub").exists())  # empty dirs removed
        self.assertTrue(self.temp.is_dir())  # temp root kept
        self.assertTrue(self.outside_file.exists())
        self.assertTrue(self.outside_tmp.exists())

    def test_symlinks_never_followed(self) -> None:
        if not self.links_ok:
            self.skipTest("symlinks not permitted on this system")
        r = cl.scan_cleanup_dirs(self.temp, self.dl, 30)
        self.assertNotIn("link.exe", [Path(p).name for p in r.old_installer_paths])
        cl.clean_cleanup_dirs(self.temp, self.dl, 30)
        self.assertTrue(self.outside_file.exists())
        self.assertTrue(self.outside_tmp.exists())
        self.assertTrue(os.path.islink(self.temp / "linkdir"))
        self.assertTrue(os.path.islink(self.dl / "link.exe"))

    def test_symlinked_root_rejected(self) -> None:
        if not self.links_ok:
            self.skipTest("symlinks not permitted on this system")
        link_root = Path(self._td.name) / "LinkRoot"
        os.symlink(self.outside, link_root, target_is_directory=True)
        r = cl.scan_cleanup_dirs(link_root, link_root, 30)
        self.assertEqual(r.total_items, 0)

    def test_locked_files_skipped_gracefully(self) -> None:
        real_unlink = os.unlink

        def fake_unlink(path, *a, **k):
            if str(path).endswith("a.tmp") or str(path).endswith("SteamSetup.exe"):
                raise PermissionError("in use")
            return real_unlink(path, *a, **k)

        with mock.patch.object(cl.os, "unlink", side_effect=fake_unlink):
            res = cl.clean_cleanup_dirs(self.temp, self.dl, 30)
        self.assertEqual(res.skipped_in_use, 2)
        self.assertTrue((self.temp / "a.tmp").exists())
        self.assertTrue(self.old_exe.exists())
        self.assertFalse(self.old_msi.exists())

    def test_missing_dirs_are_safe(self) -> None:
        r = cl.scan_cleanup_dirs(Path(self._td.name) / "nope", None, 30)
        self.assertEqual(r.total_items, 0)

    def test_backend_run_with_dirs_empties_recycle_bin(self) -> None:
        b = MockBackend()
        rep = b.scan_safe_cleanup(temp_dir=self.temp, downloads_dir=self.dl)
        self.assertEqual(rep.recycle_bin_items, 14)
        res = b.run_safe_cleanup(temp_dir=self.temp, downloads_dir=self.dl)
        self.assertEqual(res.recycle_bin_items, 14)
        self.assertEqual(b.get_recycle_bin_status().item_count, 0)
        self.assertFalse(self.old_exe.exists())


class CleanupActionTests(unittest.TestCase):
    def _ctx(self, backend: MockBackend) -> ActionContext:
        return ActionContext(backend=backend, catalog=load_catalog(), user_prefs=load_user_prefs(), routines=load_routines())

    def test_confirmation_card_and_execute(self) -> None:
        b = MockBackend()
        reg = ActionRegistry()
        res = reg.execute("cleanup_pc", {}, self._ctx(b), confirmed=False)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_action, "cleanup_pc")
        for text in (res.confirmation_prompt, res.message_no):
            self.assertIn(CLEANUP_REASSURANCE_NO, text)
            self.assertIn("Papirkurven", text)
            self.assertIn("Midlertidige filer", text)
            self.assertIn("Gamle installasjonsfiler i Nedlastinger (over 30 dager)", text)
            self.assertIn("SteamSetup.exe", text)
            self.assertIn("Totalt som kan ryddes trygt", text)
        self.assertIn("cookies", CLEANUP_REASSURANCE_NO)
        self.assertEqual(b.get_recycle_bin_status().item_count, 14)  # nothing deleted yet
        done = reg.execute("cleanup_pc", {}, self._ctx(b), confirmed=True)
        self.assertTrue(done.ok)
        self.assertIn("frigjorde", done.message_no)
        self.assertIn("i bruk", done.message_no)
        self.assertIn("Lagringssensor", done.message_no)
        self.assertEqual(b.get_recycle_bin_status().item_count, 0)

    def test_already_clean(self) -> None:
        b = MockBackend()
        b._recycle_bin = RecycleBinStatus(0, 0)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(MockBackend, "scan_safe_cleanup",
                                   lambda self, **k: cl.scan_cleanup_dirs(Path(td), Path(td))):
                res = CleanupPcAction().execute({}, self._ctx(b))
        self.assertFalse(res.requires_confirmation)
        self.assertIn("allerede ryddig", res.message_no)

    def test_safety_level_and_routing(self) -> None:
        from config.settings import ACTION_SAFETY_LEVELS  # noqa: F401
        self.assertEqual(CleanupPcAction.safety_level, 2)
        for phrase in ("rydd pc-en min", "rydd plass", "slett søppelfiler", "frigjør plass", "rydd opp på pc-en"):
            self.assertEqual(route_command_locally(phrase).action, "cleanup_pc", phrase)
        self.assertNotEqual(route_command_locally("hvordan rydder jeg plass").action, "cleanup_pc")

    def test_gemini_prompt_mentions_cleanup(self) -> None:
        src = (Path(__file__).resolve().parent.parent / "ai" / "gemini_provider.py").read_text(encoding="utf-8")
        self.assertIn("cleanup_pc", src)


class CleanupUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_files_view_button_and_signal(self) -> None:
        from ui.files_view import FilesView
        v = FilesView()
        self.assertEqual(v.cleanup_button.text(), "Rydd plass på PC-en")
        hits = []
        v.cleanup_requested.connect(lambda: hits.append(1))
        v.cleanup_button.click()
        self.assertEqual(hits, [1])

    def test_main_window_wiring(self) -> None:
        src = (Path(__file__).resolve().parent.parent / "ui" / "main_window.py").read_text(encoding="utf-8")
        self.assertIn("self.files_view.cleanup_requested.connect(self.start_cleanup_pc)", src)
        self.assertIn('self.registry.execute("cleanup_pc", {}, self._make_context(), confirmed=False)', src)


if __name__ == "__main__":
    unittest.main()
