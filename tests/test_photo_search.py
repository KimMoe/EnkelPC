"""Unit and UI tests for photo date search (EXIF, fallbacks, OneDrive protection, gallery UI)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from PIL import Image

from actions.base import ActionContext
from actions.registry import ActionRegistry
from ai.local_router import route_command_locally
from config.settings import ACTION_SAFETY_LEVELS
from platform_layer.mock_backend import MockBackend
from platform_layer import photo_search


def _make_jpeg_with_exif_subifd(path: Path, dt_original: str) -> None:
    """Create a real JPEG with EXIF SubIFD 0x8769 DateTimeOriginal (tag 36867)."""
    img = Image.new("RGB", (64, 48), color=(40, 120, 200))
    exif = Image.Exif()
    sub_ifd = exif.get_ifd(0x8769)
    sub_ifd[36867] = dt_original
    img.save(path, format="JPEG", exif=exif)


def _make_plain_png(path: Path) -> None:
    img = Image.new("RGB", (40, 30), color=(200, 90, 50))
    img.save(path, format="PNG")


class TestPhotoDateSearch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_exif_subifd_wins_over_mtime(self) -> None:
        p = self.root / "sommer.jpg"
        _make_jpeg_with_exif_subifd(p, "2016:07:14 15:30:00")
        # Set mtime to 2026 so we prove EXIF wins over file modification time.
        ts_2026 = datetime(2026, 5, 1, 12, 0, 0).timestamp()
        os.utime(p, (ts_2026, ts_2026))

        res = photo_search.search_photos_by_date(self.root, year=2016, month=7)
        self.assertEqual(res.total_matches, 1)
        self.assertEqual(res.exif_count, 1)
        item = res.items[0]
        self.assertEqual(item.year, 2016)
        self.assertEqual(item.month, 7)
        self.assertEqual(item.day, 14)
        self.assertEqual(item.date_display, "14.07.2016")
        self.assertEqual(item.date_source, "exif")
        self.assertFalse(item.is_cloud_only)

    def test_filename_folder_and_mtime_fallbacks(self) -> None:
        # 1. Filename fallback
        fn_photo = self.root / "IMG_20160802_120000.png"
        _make_plain_png(fn_photo)
        ts_2025 = datetime(2025, 1, 1, 10, 0, 0).timestamp()
        os.utime(fn_photo, (ts_2025, ts_2025))

        # 2. Folder year fallback
        folder_2016 = self.root / "2016"
        folder_2016.mkdir()
        fld_photo = folder_2016 / "ferie.png"
        _make_plain_png(fld_photo)
        os.utime(fld_photo, (ts_2025, ts_2025))

        # 3. mtime fallback
        mt_photo = self.root / "tilfeldig.png"
        _make_plain_png(mt_photo)
        ts_2019 = datetime(2019, 3, 10, 9, 0, 0).timestamp()
        os.utime(mt_photo, (ts_2019, ts_2019))

        res_2016 = photo_search.search_photos_by_date(self.root, year=2016)
        self.assertEqual(res_2016.total_matches, 2)
        by_name = {m.name: m for m in res_2016.items}
        self.assertEqual(by_name["IMG_20160802_120000.png"].date_source, "filename")
        self.assertEqual(by_name["IMG_20160802_120000.png"].date_display, "02.08.2016")
        self.assertEqual(by_name["ferie.png"].date_source, "folder")
        self.assertEqual(by_name["ferie.png"].date_display, "2016")
        self.assertIsNone(by_name["ferie.png"].month)

        # Folder-only match (month=None) must NOT match a specific month filter.
        res_aug = photo_search.search_photos_by_date(self.root, year=2016, month=8)
        self.assertEqual([m.name for m in res_aug.items], ["IMG_20160802_120000.png"])

        # mtime fallback
        res_2019 = photo_search.search_photos_by_date(self.root, year=2019, month=3)
        self.assertEqual(res_2019.total_matches, 1)
        self.assertEqual(res_2019.items[0].date_source, "mtime")
        self.assertEqual(res_2019.items[0].date_display, "10.03.2019")

    def test_cloud_only_never_opens_image(self) -> None:
        p = self.root / "IMG_20160720_090000.jpg"
        _make_jpeg_with_exif_subifd(p, "2016:07:20 09:00:00")

        with (
            mock.patch.object(photo_search, "is_onedrive_cloud_only", return_value=True),
            mock.patch.object(photo_search.Image, "open", side_effect=AssertionError("Must never open cloud-only files!")),
        ):
            res = photo_search.search_photos_by_date(self.root, year=2016)

        self.assertEqual(res.total_matches, 1)
        self.assertEqual(res.cloud_only_count, 1)
        self.assertEqual(res.exif_count, 0)
        self.assertTrue(res.items[0].is_cloud_only)
        self.assertEqual(res.items[0].date_source, "filename")

    def test_season_year_range_and_pagination(self) -> None:
        dates = [
            ("a_2018_06.jpg", "2018:06:10 10:00:00"),
            ("b_2018_07.jpg", "2018:07:15 10:00:00"),
            ("c_2019_08.jpg", "2019:08:20 10:00:00"),
            ("d_2020_11.jpg", "2020:11:05 10:00:00"),
            ("e_2021_07.jpg", "2021:07:01 10:00:00"),
        ]
        for fname, dt in dates:
            _make_jpeg_with_exif_subifd(self.root / fname, dt)

        # Summer 2018 (months 6..8)
        summer = photo_search.search_photos_by_date(self.root, year=2018, month_from=6, month_to=8)
        self.assertEqual(summer.total_matches, 2)
        self.assertEqual([m.name for m in summer.items], ["b_2018_07.jpg", "a_2018_06.jpg"])

        # Year range 2018..2020 with pagination
        p1 = photo_search.search_photos_by_date(self.root, year_from=2018, year_to=2020, offset=0, limit=2)
        p2 = photo_search.search_photos_by_date(self.root, year_from=2018, year_to=2020, offset=2, limit=2)
        self.assertEqual(p1.total_matches, 4)
        self.assertEqual(len(p1.items), 2)
        self.assertEqual(len(p2.items), 2)
        self.assertEqual(
            [m.name for m in p1.items + p2.items],
            ["d_2020_11.jpg", "c_2019_08.jpg", "b_2018_07.jpg", "a_2018_06.jpg"],
        )


class TestSearchPhotosActionAndRouting(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_jpeg_with_exif_subifd(self.root / "tur.jpg", "2016:07:14 12:00:00")
        _make_jpeg_with_exif_subifd(self.root / "jul.jpg", "2022:12:24 18:00:00")
        self.backend = MockBackend()
        self.backend.get_known_folder = lambda key: self.root if key == "pictures" else Path(self._tmp.name)  # type: ignore[method-assign]
        self.reg = ActionRegistry()
        self.ctx = ActionContext(backend=self.backend, catalog={}, user_prefs={})

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_action_is_level_1_and_returns_gallery_data(self) -> None:
        self.assertEqual(ACTION_SAFETY_LEVELS["search_photos"], 1)
        action = self.reg.get("search_photos")
        self.assertIsNotNone(action)
        self.assertEqual(action.safety_level, 1)

        res = self.reg.execute("search_photos", {"year": 2016, "query": "next_12"}, self.ctx, confirmed=False)
        self.assertTrue(res.ok)
        self.assertFalse(res.requires_confirmation)
        self.assertEqual(res.data["total_matches"], 1)
        self.assertEqual(len(res.data["photos"]), 1)
        self.assertEqual(res.data["photos"][0]["name"], "tur.jpg")
        self.assertIn("2016", res.message_no)

    def test_zero_matches_lists_available_years(self) -> None:
        res = self.reg.execute("search_photos", {"year": 2011}, self.ctx, confirmed=False)
        self.assertTrue(res.ok)
        self.assertEqual(res.data["total_matches"], 0)
        self.assertIn("2022", res.message_no)
        self.assertIn("2016", res.message_no)

    def test_local_router_photo_queries(self) -> None:
        r1 = route_command_locally("finn bildene mine fra 2016")
        self.assertEqual((r1.action, r1.params), ("search_photos", {"year": 2016}))

        r2 = route_command_locally("bilder fra juli 2016")
        self.assertEqual((r2.action, r2.params), ("search_photos", {"year": 2016, "month": 7}))

        r3 = route_command_locally("bilder fra sommeren 2016")
        self.assertEqual((r3.action, r3.params), ("search_photos", {"year": 2016, "month_from": 6, "month_to": 8}))

        r4 = route_command_locally("bilder fra 2018 til 2020")
        self.assertEqual((r4.action, r4.params), ("search_photos", {"year_from": 2018, "year_to": 2020}))

        # Plain folder request must still open the Pictures folder, not search_photos.
        r5 = route_command_locally("åpne bilder-mappen")
        self.assertEqual(r5.action, "open_folder")


class TestPhotoGalleryWidgetUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication(sys.argv[:1])

    def test_gallery_renders_cards_and_emits_signals(self) -> None:
        from ui.photo_gallery import PhotoGalleryWidget

        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "fjord.jpg"
            _make_jpeg_with_exif_subifd(p1, "2016:07:14 15:30:00")
            p2 = Path(tmp) / "sky.jpg"
            _make_jpeg_with_exif_subifd(p2, "2016:07:15 15:30:00")

            gallery_data = {
                "photos": [
                    {
                        "path": str(p1),
                        "name": "fjord.jpg",
                        "folder": tmp,
                        "year": 2016,
                        "month": 7,
                        "day": 14,
                        "date_display": "14.07.2016",
                        "date_source": "exif",
                        "is_cloud_only": False,
                    },
                    {
                        "path": str(p2),
                        "name": "sky.jpg",
                        "folder": tmp,
                        "year": 2016,
                        "month": 7,
                        "day": 15,
                        "date_display": "15.07.2016",
                        "date_source": "filename",
                        "is_cloud_only": True,
                    },
                ],
                "total_matches": 5,
                "offset": 0,
                "limit": 2,
                "root_folder": tmp,
                "search_params": {"year": 2016},
            }

            widget = PhotoGalleryWidget(gallery_data)
            self.assertEqual(len(widget.cards), 2)
            self.assertFalse(widget.cards[0].thumb_btn.icon().isNull())
            self.assertIn("OneDrive", widget.cards[1].thumb_btn.text())

            opened_photos: list[str] = []
            opened_folders: list[str] = []
            loaded_more: list[dict] = []
            widget.photo_open_requested.connect(opened_photos.append)
            widget.folder_open_requested.connect(opened_folders.append)
            widget.load_more_requested.connect(loaded_more.append)

            widget.cards[0].thumb_btn.click()
            self.assertEqual(opened_photos, [str(p1)])

            self.assertIsNotNone(widget.cards[0].folder_btn)
            widget.cards[0].folder_btn.click()
            self.assertEqual(opened_folders, [tmp])

            self.assertIsNotNone(widget.load_more_btn)
            widget.load_more_btn.click()
            self.assertEqual(loaded_more, [{"year": 2016, "offset": 2, "limit": 2}])
            self.assertFalse(widget.load_more_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
