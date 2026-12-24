"""Tests for safe photo copy (default) / move into a subfolder of Pictures, and the full year list."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from actions.base import ActionContext
from actions.registry import ActionRegistry
from ai.gemini_provider import normalize_gemini_intent
from ai.local_router import RoutedIntent, match_organize_photos, route_command_locally
from config.settings import ACTION_SAFETY_LEVELS
from platform_layer import photo_search as ps
from platform_layer.mock_backend import MockBackend


def _jpeg(path: Path, exif_dt: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (32, 24), color=(10, 120, 200))
    if exif_dt:
        exif = Image.Exif()
        exif.get_ifd(0x8769)[36867] = exif_dt
        img.save(path, format="JPEG", exif=exif)
    else:
        img.save(path, format="JPEG")


class _Base(unittest.TestCase):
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

    def tearDown(self) -> None:
        ps.clear_last_photo_search()
        self._tmp.cleanup()

    def make_2015(self, n: int = 3, folder: str = "Gamle") -> list[Path]:
        out = []
        for i in range(n):
            p = self.root / folder / f"IMG_2015-01-{i + 1:02d}.jpg"
            _jpeg(p, f"2015:0{(i % 9) + 1}:10 12:00:00")
            out.append(p)
        return out


class TestFolderNameSafety(_Base):
    def test_rejects_unsafe_names(self) -> None:
        for bad in ("", "   ", ".", "..", "../Windows", "..\\Windows", "C:\\Temp", "C:Temp", "/etc", "\\Windows",
                    "a/b", "a\\b", "x<y", "a|b", "q?", "n*m", 'quo"te', "con", "NUL.txt", "~/x"):
            self.assertEqual(ps.sanitize_subfolder_name(bad), "", bad)
            self.assertIsNone(ps.resolve_pictures_subfolder(self.root, bad), bad)

    def test_accepts_simple_names(self) -> None:
        self.assertEqual(ps.sanitize_subfolder_name("2015"), "2015")
        self.assertEqual(ps.sanitize_subfolder_name("  «Ferie 2015» "), "Ferie 2015")
        self.assertEqual(ps.sanitize_subfolder_name("Sommer."), "Sommer")
        dest = ps.resolve_pictures_subfolder(self.root, "Ferie 2015")
        self.assertEqual(dest, self.root.resolve() / "Ferie 2015")

    def test_symlink_escape_is_rejected(self) -> None:
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        link = self.root / "snarvei"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not supported")
        self.assertIsNone(ps.resolve_pictures_subfolder(self.root, "snarvei"))

    def test_action_rejects_traversal_without_writing(self) -> None:
        self.make_2015()
        for bad in ("../Windows", "C:\\Temp", ".."):
            res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": bad}, self.ctx)
            self.assertFalse(res.requires_confirmation)
            self.assertFalse(res.ok)
            self.assertIn("mappenavn", res.message_no)
        self.assertFalse((Path(self._tmp.name) / "Windows").exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["Gamle"])


class TestCopyAndMove(_Base):
    def test_registered_as_level_2(self) -> None:
        act = self.reg.get("organize_photos")
        self.assertIsNotNone(act)
        self.assertEqual(act.safety_level, 2)
        self.assertEqual(ACTION_SAFETY_LEVELS["organize_photos"], 2)

    def test_copy_requires_confirmation_and_does_nothing_before_yes(self) -> None:
        srcs = self.make_2015(3)
        res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_action, "organize_photos")
        self.assertEqual(res.pending_params["mode"], "copy")
        self.assertIn("**kopiere** 3 bilder", res.confirmation_prompt)
        self.assertIn("Bilder\\2015", res.confirmation_prompt)
        self.assertIn("MB ekstra plass", res.confirmation_prompt)
        self.assertIn("Originalbildene blir liggende", res.confirmation_prompt)
        self.assertFalse((self.root / "2015").exists())
        self.assertTrue(all(p.exists() for p in srcs))

    def test_default_folder_is_the_year(self) -> None:
        self.make_2015(2)
        res = self.reg.execute("organize_photos", {"year": 2015}, self.ctx)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params["folder_name"], "2015")

    def test_copy_preserves_originals_and_opens_folder(self) -> None:
        srcs = self.make_2015(3)
        preview = self.reg.execute("organize_photos", {"year": 2015}, self.ctx)
        res = self.reg.execute("organize_photos", preview.pending_params, self.ctx, confirmed=True)
        self.assertTrue(res.ok)
        self.assertIn("kopierte **3** bilder", res.message_no)
        dest = self.root / "2015"
        self.assertEqual(sorted(p.name for p in dest.iterdir()), [p.name for p in srcs])
        self.assertTrue(all(p.exists() for p in srcs))
        self.assertIn(("open_folder", str(dest)), self.backend.recorded_actions)

    def test_copy_never_overwrites_uses_suffix(self) -> None:
        srcs = self.make_2015(1)
        dest = self.root / "2015"
        dest.mkdir()
        (dest / srcs[0].name).write_bytes(b"existing-different-content")
        res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx, confirmed=True)
        self.assertTrue(res.ok)
        self.assertEqual((dest / srcs[0].name).read_bytes(), b"existing-different-content")
        self.assertTrue((dest / "IMG_2015-01-01_2.jpg").exists())
        # Running again creates _3 instead of overwriting _2
        self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx, confirmed=True)
        self.assertTrue((dest / "IMG_2015-01-01_3.jpg").exists())

    def test_move_moves_without_duplicates_and_keeps_no_overwrite(self) -> None:
        srcs = self.make_2015(3)
        preview = self.reg.execute("organize_photos", {"year": 2015, "mode": "move"}, self.ctx)
        self.assertTrue(preview.requires_confirmation)
        self.assertIn("**flytte** 3 bilder", preview.confirmation_prompt)
        self.assertIn("ingen duplikater og ingenting slettes", preview.confirmation_prompt)
        self.assertEqual(preview.pending_params["mode"], "move")
        self.assertTrue(all(p.exists() for p in srcs))

        dest = self.root / "2015"
        dest.mkdir()
        (dest / srcs[0].name).write_bytes(b"keep-me")
        res = self.reg.execute("organize_photos", preview.pending_params, self.ctx, confirmed=True)
        self.assertTrue(res.ok)
        self.assertIn("flyttet **3** bilder", res.message_no)
        self.assertTrue(all(not p.exists() for p in srcs))
        self.assertEqual((dest / srcs[0].name).read_bytes(), b"keep-me")
        names = sorted(p.name for p in dest.iterdir())
        self.assertEqual(names, ["IMG_2015-01-01.jpg", "IMG_2015-01-01_2.jpg", "IMG_2015-01-02.jpg", "IMG_2015-01-03.jpg"])
        # No duplicates left in the old folder
        self.assertEqual(list((self.root / "Gamle").iterdir()), [])

    def test_unknown_mode_falls_back_to_copy(self) -> None:
        srcs = self.make_2015(1)
        res = self.reg.execute("organize_photos", {"year": 2015, "mode": "delete"}, self.ctx, confirmed=True)
        self.assertTrue(res.ok)
        self.assertTrue(srcs[0].exists())

    def test_already_in_dest_is_skipped(self) -> None:
        self.make_2015(2)
        _jpeg(self.root / "2015" / "allerede.jpg", "2015:05:05 10:00:00")
        res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx)
        self.assertTrue(res.requires_confirmation)
        self.assertIn("**kopiere** 2 bilder", res.confirmation_prompt)
        self.assertIn("1 bilde ligger allerede i mappen", res.confirmation_prompt)
        done = self.reg.execute("organize_photos", res.pending_params, self.ctx, confirmed=True)
        self.assertIn("1 bilde lå allerede i mappen", done.message_no)
        self.assertEqual(len(list((self.root / "2015").iterdir())), 3)

    def test_all_already_in_dest_says_so_calmly(self) -> None:
        _jpeg(self.root / "2015" / "a.jpg", "2015:05:05 10:00:00")
        res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx)
        self.assertFalse(res.requires_confirmation)
        self.assertIn("ligger allerede i mappen", res.message_no)

    def test_cloud_only_placeholders_are_skipped(self) -> None:
        srcs = self.make_2015(3)
        cloud = str(srcs[2])
        with mock.patch.object(ps, "is_onedrive_cloud_only", side_effect=lambda p: str(p) == cloud):
            res = self.reg.execute("organize_photos", {"year": 2015, "folder_name": "2015"}, self.ctx)
            self.assertIn("**kopiere** 2 bilder", res.confirmation_prompt)
            self.assertIn("OneDrive-skyen og hoppes over", res.confirmation_prompt)
            done = self.reg.execute("organize_photos", res.pending_params, self.ctx, confirmed=True)
        self.assertIn("kopierte **2** bilder", done.message_no)
        self.assertFalse((self.root / "2015" / srcs[2].name).exists())
        self.assertTrue(srcs[2].exists())

    def test_more_than_one_page_of_photos_is_collected(self) -> None:
        self.make_2015(60)
        res = self.reg.execute("organize_photos", {"year": 2015}, self.ctx)
        self.assertIn("**kopiere** 60 bilder", res.confirmation_prompt)

    def test_no_photos_and_no_prior_search_gives_help(self) -> None:
        res = self.reg.execute("organize_photos", {"folder_name": "2015", "use_last_search": True}, self.ctx)
        self.assertFalse(res.requires_confirmation)
        self.assertIn("Søk først", res.message_no)

    def test_year_without_matches(self) -> None:
        self.make_2015(1)
        res = self.reg.execute("organize_photos", {"year": 2014}, self.ctx)
        self.assertFalse(res.requires_confirmation)
        self.assertIn("ingen bilder", res.message_no)


class TestFollowUpAfterSearch(_Base):
    def test_follow_up_copies_last_search_results(self) -> None:
        self.make_2015(4)
        _jpeg(self.root / "annet.jpg", "2016:01:01 10:00:00")
        found = self.reg.execute("search_photos", {"year": 2015}, self.ctx)
        self.assertEqual(found.data["total_matches"], 4)

        intent = route_command_locally("Kan du kopiere dem i en egen mappe for 2015 i bilder?")
        self.assertEqual(intent.action, "organize_photos")
        res = self.reg.execute(intent.action, intent.params, self.ctx)
        self.assertTrue(res.requires_confirmation)
        self.assertIn("**kopiere** 4 bilder", res.confirmation_prompt)
        self.assertEqual(res.pending_params["folder_name"], "2015")
        done = self.reg.execute("organize_photos", res.pending_params, self.ctx, confirmed=True)
        self.assertTrue(done.ok)
        self.assertEqual(len(list((self.root / "2015").iterdir())), 4)
        self.assertTrue((self.root / "annet.jpg").exists())

    def test_follow_up_without_folder_name_uses_last_search_year(self) -> None:
        self.make_2015(2)
        self.reg.execute("search_photos", {"year": 2015}, self.ctx)
        intent = route_command_locally("kopier dem til en egen mappe")
        res = self.reg.execute(intent.action, intent.params, self.ctx)
        self.assertTrue(res.requires_confirmation)
        self.assertEqual(res.pending_params["folder_name"], "2015")

    def test_follow_up_keeps_month_filter_of_last_search(self) -> None:
        _jpeg(self.root / "juli.jpg", "2016:07:10 10:00:00")
        _jpeg(self.root / "januar.jpg", "2016:01:10 10:00:00")
        self.reg.execute("search_photos", {"year": 2016, "month": 7}, self.ctx)
        intent = route_command_locally("Lag en egen mappe for disse bildene som heter Sommerferie")
        res = self.reg.execute(intent.action, intent.params, self.ctx)
        self.assertIn("**kopiere** 1 bilde", res.confirmation_prompt)
        self.assertEqual(res.pending_params["folder_name"], "Sommerferie")

    def test_empty_search_clears_last_search(self) -> None:
        self.make_2015(1)
        self.reg.execute("search_photos", {"year": 2015}, self.ctx)
        self.reg.execute("search_photos", {"year": 2014}, self.ctx)
        self.assertIsNone(ps.get_last_photo_search())


class TestFullYearList(_Base):
    def test_zero_matches_lists_all_available_years(self) -> None:
        years = list(range(2010, 2027))
        for y in years:
            _jpeg(self.root / f"b_{y}.jpg", f"{y}:06:01 10:00:00")
        res = self.reg.execute("search_photos", {"year": 2014 - 5}, self.ctx)
        self.assertEqual(res.data["total_matches"], 0)
        self.assertNotIn("…", res.message_no)
        for y in years:
            self.assertIn(str(y), res.message_no)
        self.assertIn("2015", res.message_no)


class TestOrganizeRouting(unittest.TestCase):
    def test_local_router_copy_move_follow_up(self) -> None:
        r1 = route_command_locally("Kan du kopiere dem i en egen mappe for 2015 i bilder?")
        self.assertEqual(r1.action, "organize_photos")
        self.assertEqual(r1.params.get("mode"), "copy")
        self.assertEqual(r1.params.get("folder_name"), "2015")
        self.assertTrue(r1.params.get("use_last_search"))

        r2 = route_command_locally("Flytt bildene fra 2015 til en mappe som heter 2015")
        self.assertEqual(r2.action, "organize_photos")
        self.assertEqual(r2.params, {"mode": "move", "folder_name": "2015", "year": 2015})

        r3 = route_command_locally("Lag en egen mappe for disse bildene som heter Ferie 2015")
        self.assertEqual(r3.action, "organize_photos")
        self.assertEqual(r3.params.get("mode"), "copy")
        self.assertEqual(r3.params.get("folder_name"), "Ferie 2015")

    def test_local_router_does_not_break_search_or_questions(self) -> None:
        self.assertEqual(route_command_locally("fin alle bilder fra 2015").action, "search_photos")
        self.assertEqual(route_command_locally("åpne bilder-mappen").action, "open_folder")
        self.assertIsNone(match_organize_photos("hvordan kopierer jeg bilder til en mappe?"))
        self.assertIsNone(match_organize_photos("flytt dokumentene til en mappe som heter Arkiv"))

    def test_gemini_guard_reroutes_refusal_to_organize(self) -> None:
        local = RoutedIntent(action="reply")
        g1 = normalize_gemini_intent(
            {"action": "reply_only", "reply_no": "Dessverre kan jeg ikke kopiere bildene for deg."},
            "Kan du kopiere dem i en egen mappe for 2015 i bilder?",
            local,
        )
        self.assertEqual(g1.action, "organize_photos")
        self.assertEqual(g1.params.get("mode"), "copy")

        g2 = normalize_gemini_intent(
            {"action": "search_photos", "params": {"year": 2015}},
            "Flytt bildene fra 2015 til en mappe som heter 2015",
            local,
        )
        self.assertEqual((g2.action, g2.params.get("mode")), ("organize_photos", "move"))

        # Gemini says move but the user only asked to copy -> copy
        g3 = normalize_gemini_intent(
            {"action": "organize_photos", "params": {"mode": "move", "folder_name": "Tur"}},
            "kopier dem dit",
            local,
        )
        self.assertEqual((g3.action, g3.params.get("mode")), ("organize_photos", "copy"))


if __name__ == "__main__":
    unittest.main()
