"""Tests for skipping hidden/system photos by default and opt-in include_hidden."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from actions.base import ActionContext
from actions.registry import ActionRegistry
from ai.gemini_provider import normalize_gemini_intent
from ai.local_router import RoutedIntent, route_command_locally
from platform_layer import photo_search as ps
from platform_layer.mock_backend import MockBackend


def _jpeg(path: Path, exif_dt: str = "2015:06:15 12:00:00") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (32, 24), color=(30, 140, 210))
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = exif_dt
    img.save(path, format="JPEG", exif=exif)


class TestHiddenPhotos(unittest.TestCase):
    def setUp(self) -> None:
        ps.clear_last_photo_search()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "Bilder"
        self.root.mkdir()
        self.backend = MockBackend()
        root = self.root
        self.backend.get_known_folder = lambda key: root if key == "pictures" else Path(self._tmp.name)  # type: ignore[method-assign]
        self.reg = ActionRegistry()
        self.ctx = ActionContext(backend=self.backend, catalog={}, user_prefs={})

        # Visible photo
        self.visible = self.root / "Ferie" / "IMG_2015_visible.jpg"
        _jpeg(self.visible)
        # Hidden file inside a normal folder (marked hidden via mocked attributes)
        self.hidden_file = self.root / "Ferie" / "IMG_2015_hidden_attr.jpg"
        _jpeg(self.hidden_file)
        # Photo inside a hidden folder (marked hidden via mocked attributes)
        self.hidden_dir = self.root / "Privat"
        self.hidden_dir_photo = self.hidden_dir / "IMG_2015_in_hidden_dir.jpg"
        _jpeg(self.hidden_dir_photo)
        # Dot-file and dot-directory
        self.dot_file = self.root / "Ferie" / ".IMG_2015_dot.jpg"
        _jpeg(self.dot_file)
        self.dot_dir_photo = self.root / ".skjultmappe" / "IMG_2015_dotdir.jpg"
        _jpeg(self.dot_dir_photo)

        self._hidden_paths = {
            str(self.hidden_file.resolve()),
            str(self.hidden_dir.resolve()),
        }

    def tearDown(self) -> None:
        ps.clear_last_photo_search()
        self._tmp.cleanup()

    def _mock_hidden(self, path: str | Path) -> bool:
        return str(Path(path).resolve()) in self._hidden_paths

    def test_search_skips_hidden_by_default_and_includes_when_requested(self) -> None:
        with mock.patch.object(ps, "is_hidden_or_system", side_effect=self._mock_hidden):
            default_res = ps.search_photos_by_date(self.root, year=2015)
            included_res = ps.search_photos_by_date(self.root, year=2015, include_hidden=True)

        self.assertEqual(default_res.total_matches, 1)
        self.assertEqual([Path(m.path).name for m in default_res.items], ["IMG_2015_visible.jpg"])
        self.assertEqual(included_res.total_matches, 5)

    def test_search_action_message_mentions_hidden_only_when_included(self) -> None:
        with mock.patch.object(ps, "is_hidden_or_system", side_effect=self._mock_hidden):
            r_default = self.reg.execute("search_photos", {"year": 2015}, self.ctx)
            r_hidden = self.reg.execute("search_photos", {"year": 2015, "include_hidden": True}, self.ctx)

        self.assertTrue(r_default.ok)
        self.assertIn("1", r_default.message_no)
        self.assertNotIn("inkludert skjulte bilder", r_default.message_no.lower())

        self.assertTrue(r_hidden.ok)
        self.assertIn("5", r_hidden.message_no)
        self.assertIn("inkludert skjulte bilder", r_hidden.message_no.lower())

    def test_organize_respects_default_and_remembered_include_hidden(self) -> None:
        with mock.patch.object(ps, "is_hidden_or_system", side_effect=self._mock_hidden):
            # 1. Default search (hidden excluded) -> follow-up organize copies only 1 photo
            self.reg.execute("search_photos", {"year": 2015}, self.ctx)
            plan1 = self.reg.execute("organize_photos", {"folder_name": "2015_vanlig", "use_last_search": True}, self.ctx)
            self.assertTrue(plan1.requires_confirmation)
            self.assertIn("1 bilde", plan1.confirmation_prompt)

            # 2. Search with include_hidden=True -> follow-up organize remembers include_hidden=True (5 photos)
            self.reg.execute("search_photos", {"year": 2015, "include_hidden": True}, self.ctx)
            plan2 = self.reg.execute("organize_photos", {"folder_name": "2015_alle", "use_last_search": True}, self.ctx)
            self.assertTrue(plan2.requires_confirmation)
            self.assertIn("5 bilder", plan2.confirmation_prompt)

    def test_local_router_hidden_photo_phrases(self) -> None:
        normal = route_command_locally("finn alle bilder fra 2015")
        self.assertEqual(normal.action, "search_photos")
        self.assertFalse(normal.params.get("include_hidden"))

        explicit = route_command_locally("finn også skjulte bilder fra 2015")
        self.assertEqual(explicit.action, "search_photos")
        self.assertTrue(explicit.params.get("include_hidden"))
        self.assertEqual(explicit.params.get("year"), 2015)

        bare_hidden = route_command_locally("vis skjulte bilder")
        self.assertEqual(bare_hidden.action, "search_photos")
        self.assertTrue(bare_hidden.params.get("include_hidden"))

    def test_gemini_guard_drops_unrequested_include_hidden(self) -> None:
        fallback = RoutedIntent(action="reply", reply_no="fallback")

        # Search without "skjult": include_hidden must be dropped
        s_intent = normalize_gemini_intent(
            {"action": "search_photos", "params": {"year": 2015, "include_hidden": True}, "reply_no": ""},
            "finn alle bilder fra 2015",
            fallback,
        )
        self.assertEqual(s_intent.action, "search_photos")
        self.assertNotIn("include_hidden", s_intent.params)

        # Organize follow-up without "skjult": include_hidden must be dropped so action uses remembered search
        o_intent = normalize_gemini_intent(
            {"action": "organize_photos", "params": {"mode": "copy", "folder_name": "2015", "include_hidden": True}, "reply_no": ""},
            "kopier dem til en egen mappe for 2015",
            fallback,
        )
        self.assertEqual(o_intent.action, "organize_photos")
        self.assertNotIn("include_hidden", o_intent.params)

        # Search WITH "skjulte bilder": include_hidden is enabled even if Gemini omitted it
        h_intent = normalize_gemini_intent(
            {"action": "search_photos", "params": {"year": 2015}, "reply_no": ""},
            "finn også skjulte bilder fra 2015",
            fallback,
        )
        self.assertEqual(h_intent.action, "search_photos")
        self.assertTrue(h_intent.params.get("include_hidden"))


if __name__ == "__main__":
    unittest.main()
