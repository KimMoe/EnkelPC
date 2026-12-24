"""Tests for log rotation (enkelpc.log, ~1 MB, 2 backups) and rotated log tails in bug reports.

All keys and webhook URLs below are FAKE values built for the tests.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings  # noqa: E402
from config.redaction import REDACTED, RedactingFormatter  # noqa: E402
from platform_layer import bug_report as br  # noqa: E402

FAKE_GOOGLE_KEY = "AIza" + "FakeFakeFake0123456789abcdefghijklm"[:35]
FAKE_HOOK = "https://discord.com/api/webhooks/123456789012345678/FakeWebhookToken_abc-DEF"


class _LoggerIsolation:
    """Point settings at a temporary log file and reset the cached logger."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.saved_logger = None
        self.saved_handlers: list[logging.Handler] = []

    def __enter__(self):
        self.logger = logging.getLogger("enkelpc")
        self.saved_logger = settings._logger
        self.saved_handlers = list(self.logger.handlers)
        for h in self.saved_handlers:
            self.logger.removeHandler(h)
        settings._logger = None
        self.patch = mock.patch.object(settings, "LOG_PATH", self.log_path)
        self.patch.start()
        self.data_patch = mock.patch.object(settings, "ensure_data_dir", return_value=self.log_path.parent)
        self.data_patch.start()
        return self

    def __exit__(self, *exc):
        for h in list(self.logger.handlers):
            self.logger.removeHandler(h)
            h.close()
        for h in self.saved_handlers:
            self.logger.addHandler(h)
        settings._logger = self.saved_logger
        self.data_patch.stop()
        self.patch.stop()
        return False


class LogRotationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "BUG_REPORT_WEBHOOK_URL": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.key_patch = mock.patch("config.settings.get_gemini_api_key", side_effect=lambda: os.environ.get("GEMINI_API_KEY", ""))
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)

    def test_logger_uses_rotating_handler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "enkelpc.log"
            with _LoggerIsolation(log):
                logger = settings.get_logger()
                handlers = [h for h in logger.handlers if isinstance(h, logging.FileHandler)]
                self.assertEqual(len(handlers), 1)
                handler = handlers[0]
                self.assertIsInstance(handler, logging.handlers.RotatingFileHandler)
                self.assertEqual(handler.maxBytes, 1_000_000)
                self.assertEqual(handler.backupCount, 2)
                self.assertIsInstance(handler.formatter, RedactingFormatter)

    def test_rotation_creates_backups_and_limits_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "enkelpc.log"
            with _LoggerIsolation(log):
                logger = settings.get_logger()
                handler = next(h for h in logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler))
                handler.maxBytes = 2_000  # rotate quickly for the test
                for i in range(400):
                    logger.info("line %04d %s", i, "x" * 60)
                for h in logger.handlers:
                    h.flush()
            names = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(names, ["enkelpc.log", "enkelpc.log.1", "enkelpc.log.2"])
            for name in names:
                self.assertLess((Path(tmp) / name).stat().st_size, 2_000 + 200)
            # Newest content is in the current file.
            self.assertIn("line 0399", log.read_text(encoding="utf-8"))

    def test_rotated_files_are_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_GOOGLE_KEY}):
            log = Path(tmp) / "enkelpc.log"
            with _LoggerIsolation(log):
                logger = settings.get_logger()
                handler = next(h for h in logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler))
                handler.maxBytes = 1_000
                for i in range(60):
                    logger.warning("request failed key=%s hook=%s %s", FAKE_GOOGLE_KEY, FAKE_HOOK, "y" * 40)
            files = list(Path(tmp).iterdir())
            self.assertGreater(len(files), 1)
            for f in files:
                text = f.read_text(encoding="utf-8")
                self.assertNotIn(FAKE_GOOGLE_KEY, text, f.name)
                self.assertNotIn("FakeWebhookToken", text, f.name)
                self.assertIn(REDACTED, text, f.name)

    def test_rotation_failure_does_not_crash_and_keeps_logging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "enkelpc.log"
            with _LoggerIsolation(log):
                logger = settings.get_logger()
                handler = next(h for h in logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler))
                handler.maxBytes = 200
                logger.info("before rotation")
                with mock.patch.object(logging.handlers.RotatingFileHandler, "rotate", side_effect=PermissionError("locked")), \
                        mock.patch.object(logging, "raiseExceptions", False):
                    for i in range(10):
                        logger.info("while locked %d", i)
                handler.flush()
                self.assertIsNotNone(handler.stream)
                self.assertFalse(handler.stream.closed)
                logger.info("after unlock")
                handler.flush()
            # "after unlock" rotates normally, so the lines written while locked
            # may now be in enkelpc.log.1. They must not be lost.
            text = "".join(p.read_text(encoding="utf-8") for p in sorted(Path(tmp).iterdir()))
            self.assertIn("before rotation", text)
            self.assertIn("while locked 9", text)
            self.assertIn("after unlock", text)


class BugReportRotatedTailTests(unittest.TestCase):
    def _write(self, root: Path, name: str, lines: list[str]) -> None:
        d = root / "data"
        d.mkdir(exist_ok=True)
        (d / name).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_short_current_log_is_filled_from_rotated_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, "enkelpc.log", [f"new {i}" for i in range(5)])
            self._write(root, "enkelpc.log.1", [f"mid {i}" for i in range(50)])
            self._write(root, "enkelpc.log.2", [f"old {i}" for i in range(200)])
            tail = br._log_tail(root / "data" / "enkelpc.log", 120)
            lines = tail.splitlines()
            self.assertEqual(len(lines), 120)
            self.assertEqual(lines[-1], "new 4")
            self.assertIn("mid 0", lines)
            self.assertEqual(lines[0], "old 135")
            self.assertLess(lines.index("old 199"), lines.index("mid 0"))
            self.assertLess(lines.index("mid 49"), lines.index("new 0"))

    def test_full_current_log_ignores_rotated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, "enkelpc.log", [f"new {i}" for i in range(150)])
            self._write(root, "enkelpc.log.1", ["mid 0"])
            tail = br._log_tail(root / "data" / "enkelpc.log", 120)
            self.assertNotIn("mid 0", tail)
            self.assertEqual(tail.splitlines()[0], "new 30")

    def test_rotated_lines_in_report_are_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, "enkelpc.log", ["after rotation"])
            self._write(root, "enkelpc.log.1", [f"old key {FAKE_GOOGLE_KEY}", f"old hook {FAKE_HOOK}"])
            rep = br.build_bug_report(root)
            self.assertIn("after rotation", rep)
            self.assertNotIn(FAKE_GOOGLE_KEY, rep)
            self.assertNotIn("FakeWebhookToken", rep)

    def test_only_rotated_file_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write(root, "enkelpc.log.1", ["only backup"])
            self.assertIn("only backup", br._log_tail(root / "data" / "enkelpc.log", 120))


if __name__ == "__main__":
    unittest.main()
