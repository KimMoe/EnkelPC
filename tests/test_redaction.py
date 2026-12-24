"""Tests for central secret redaction in logs and bug reports (EB-36).

All keys and webhook URLs below are FAKE values built for the tests.
"""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import redaction  # noqa: E402
from config.redaction import REDACTED, RedactingFormatter, redact_secrets  # noqa: E402
from platform_layer import bug_report as br  # noqa: E402

# Fake Google-style key: "AIza" + 35 fake characters.
FAKE_GOOGLE_KEY = "AIza" + "FakeFakeFake0123456789abcdefghijklm"[:35]
# Fake key in the newer format (contains "."), which the AIza pattern does not match.
FAKE_NEW_KEY = "AQ." + "FakeNewFormatKey_0123456789" + ".xyz"
FAKE_HOOK = "https://discord.com/api/webhooks/123456789012345678/FakeWebhookToken_abc-DEF"
FAKE_HOOK_APP = "https://discordapp.com/api/webhooks/987654321/AnotherFakeToken"


class RedactSecretsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "BUG_REPORT_WEBHOOK_URL": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        # Do not read the developer's real .env through settings.
        self.key_patch = mock.patch("config.settings.get_gemini_api_key", side_effect=lambda: os.environ.get("GEMINI_API_KEY", ""))
        self.key_patch.start()
        self.addCleanup(self.key_patch.stop)

    def test_google_key_pattern(self) -> None:
        self.assertEqual(len(FAKE_GOOGLE_KEY), 39)
        out = redact_secrets(f"error with {FAKE_GOOGLE_KEY} inside")
        self.assertNotIn(FAKE_GOOGLE_KEY, out)
        self.assertIn(REDACTED, out)

    def test_key_query_param(self) -> None:
        msg = ("HTTPSConnectionPool(host='generativelanguage.googleapis.com', port=443): Max retries exceeded "
               f"with url: /v1beta/models/gemini:generateContent?key={FAKE_NEW_KEY} (Caused by ...)")
        out = redact_secrets(msg)
        self.assertNotIn(FAKE_NEW_KEY, out)
        self.assertIn("?key=" + REDACTED, out)
        out2 = redact_secrets(f"https://x/y?foo=1&key={FAKE_NEW_KEY}&bar=2")
        self.assertEqual(out2, "https://x/y?foo=1&key=" + REDACTED + "&bar=2")

    def test_configured_key_value_anywhere(self) -> None:
        os.environ["GEMINI_API_KEY"] = FAKE_NEW_KEY
        out = redact_secrets(f"plain mention {FAKE_NEW_KEY} without any prefix")
        self.assertNotIn(FAKE_NEW_KEY, out)
        self.assertIn(REDACTED, out)

    def test_configured_webhook_value(self) -> None:
        os.environ["BUG_REPORT_WEBHOOK_URL"] = FAKE_HOOK
        out = redact_secrets(f"hook {FAKE_HOOK}")
        self.assertNotIn("FakeWebhookToken", out)

    def test_header_values(self) -> None:
        for msg in (
            f"headers: {{'x-goog-api-key': '{FAKE_NEW_KEY}'}}",
            f"X-Goog-Api-Key: {FAKE_NEW_KEY}",
            f'"x-goog-api-key"="{FAKE_NEW_KEY}"',
        ):
            out = redact_secrets(msg)
            self.assertNotIn(FAKE_NEW_KEY, out, msg)
            self.assertIn(REDACTED, out)

    def test_bearer(self) -> None:
        out = redact_secrets("Authorization: Bearer abc.def-123==")
        self.assertEqual(out, "Authorization: Bearer " + REDACTED)

    def test_webhooks(self) -> None:
        for hook in (FAKE_HOOK, FAKE_HOOK_APP, "https://ptb.discord.com/api/webhooks/1/tok_en"):
            out = redact_secrets(f"post to {hook} failed")
            self.assertNotIn("webhooks/", out, hook)
            self.assertIn(REDACTED, out)

    def test_harmless_text_unchanged(self) -> None:
        text = "2026-12-24 14:33:52 [INFO] Command routed (gemini): koble til nett -> turn_on_wifi"
        self.assertEqual(redact_secrets(text), text)
        self.assertEqual(redact_secrets(""), "")

    def test_short_configured_values_ignored(self) -> None:
        os.environ["GEMINI_API_KEY"] = "abc"
        self.assertEqual(redact_secrets("abc def"), "abc def")


class LoggingFormatterTests(unittest.TestCase):
    def test_logger_redacts_message_args_and_traceback(self) -> None:
        import config.settings as settings

        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "enkelpc.log"
            logger = logging.getLogger("enkelpc_redaction_test")
            logger.handlers.clear()
            logger.setLevel(logging.INFO)
            logger.propagate = False
            handler = logging.FileHandler(log_path, encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            logger.addHandler(handler)
            redaction.install_redaction(logger)
            redaction.install_redaction(logger)  # idempotent
            self.assertIsInstance(handler.formatter, RedactingFormatter)
            try:
                with mock.patch("config.settings.get_gemini_api_key", return_value=FAKE_NEW_KEY):
                    try:
                        raise ConnectionError(
                            "Max retries exceeded with url: /v1beta/models/m:generateContent?key=" + FAKE_NEW_KEY
                        )
                    except ConnectionError as exc:
                        logger.warning("Gemini request error (attempt %d): %s", 1, exc)
                    logger.info("webhook %s header x-goog-api-key: %s", FAKE_HOOK, FAKE_GOOGLE_KEY)
                    try:
                        raise RuntimeError("boom " + FAKE_NEW_KEY)
                    except RuntimeError:
                        logger.exception("Uncaught exception")
            finally:
                handler.close()
                logger.removeHandler(handler)
            text = log_path.read_text(encoding="utf-8")
            self.assertNotIn(FAKE_NEW_KEY, text)
            self.assertNotIn(FAKE_GOOGLE_KEY, text)
            self.assertNotIn("FakeWebhookToken", text)
            self.assertIn("Gemini request error (attempt 1)", text)
            self.assertIn("RuntimeError", text)
            self.assertGreaterEqual(text.count(REDACTED), 4)
            del settings

    def test_app_logger_uses_redacting_formatter(self) -> None:
        import config.settings as settings

        logger = settings.get_logger()
        self.assertTrue(logger.handlers)
        for handler in logger.handlers:
            self.assertIsInstance(handler.formatter, RedactingFormatter)


class GeminiRequestTests(unittest.TestCase):
    def _check(self, module_name: str, cls_name: str) -> None:
        import importlib

        module = importlib.import_module(module_name)
        cls = getattr(module, cls_name)
        seen: dict = {}

        class Resp:
            status_code = 200

            def json(self) -> dict:
                return {"candidates": []}

        def fake_post(url, json=None, timeout=None, headers=None):  # noqa: ANN001
            seen["url"] = url
            seen["headers"] = headers or {}
            return Resp()

        provider = cls()
        provider.RETRY_DELAYS = ()
        with (
            mock.patch(f"{module_name}.get_gemini_api_key", return_value=FAKE_NEW_KEY),
            mock.patch("requests.post", side_effect=fake_post),
        ):
            provider._post_gemini({"contents": []})
        self.assertIn("generateContent", seen["url"])
        self.assertNotIn("key=", seen["url"])
        self.assertNotIn(FAKE_NEW_KEY, seen["url"])
        self.assertEqual(seen["headers"].get("x-goog-api-key"), FAKE_NEW_KEY)

    def test_router_uses_header(self) -> None:
        self._check("ai.gemini_provider", "GeminiProvider")

    def test_stt_uses_header(self) -> None:
        self._check("voice.stt", "GeminiSpeechToText")

    def test_connection_error_logged_without_key(self) -> None:
        from ai.gemini_provider import GeminiProvider

        records: list[str] = []

        class Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(RedactingFormatter("%(message)s").format(record))

        def failing_post(url, json=None, timeout=None, headers=None):  # noqa: ANN001
            raise ConnectionError(f"Max retries exceeded with url: {url}?key={FAKE_NEW_KEY}")

        provider = GeminiProvider()
        provider.RETRY_DELAYS = ()
        handler = Capture()
        provider._logger.addHandler(handler)
        try:
            with (
                mock.patch("ai.gemini_provider.get_gemini_api_key", return_value=FAKE_NEW_KEY),
                mock.patch("requests.post", side_effect=failing_post),
            ):
                self.assertIsNone(provider._post_gemini({"contents": []}))
        finally:
            provider._logger.removeHandler(handler)
        self.assertTrue(records)
        for rec in records:
            self.assertNotIn(FAKE_NEW_KEY, rec)
            self.assertIn("ConnectionError", rec)


class BugReportRedactionTests(unittest.TestCase):
    def test_report_uses_central_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data" / "enkelpc.log").write_text(
                "2026-12-24 13:58:00 [WARNING] Gemini request error (attempt 1): ConnectionError: "
                f"Max retries exceeded with url: /v1beta/models/m:generateContent?key={FAKE_NEW_KEY}\n"
                f"header x-goog-api-key: {FAKE_NEW_KEY}\n"
                f"hook {FAKE_HOOK}\n",
                encoding="utf-8",
            )
            with (
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_NEW_KEY, "BUG_REPORT_WEBHOOK_URL": FAKE_HOOK}),
                mock.patch("config.settings.get_gemini_api_key", return_value=FAKE_NEW_KEY),
            ):
                rep = br.build_bug_report(root, user_note=f"note {FAKE_NEW_KEY}")
        self.assertNotIn(FAKE_NEW_KEY, rep)
        self.assertNotIn("FakeWebhookToken", rep)
        self.assertIn(REDACTED, rep)

    def test_webhook_send_redacts_attachment_and_note(self) -> None:
        sent: dict = {}

        class Resp:
            status_code = 204

        def fake_post(url, data=None, files=None, timeout=None):  # noqa: ANN001
            sent["data"] = data
            sent["files"] = files
            return Resp()

        report = f"log: ?key={FAKE_NEW_KEY}\nplain {FAKE_NEW_KEY}\n"
        with (
            mock.patch.dict(os.environ, {"GEMINI_API_KEY": FAKE_NEW_KEY}),
            mock.patch("config.settings.get_gemini_api_key", return_value=FAKE_NEW_KEY),
            mock.patch("requests.post", side_effect=fake_post),
        ):
            ok, _ = br.send_bug_report_webhook(report, FAKE_HOOK, user_note=f"min nøkkel {FAKE_NEW_KEY}")
        self.assertTrue(ok)
        attachment = sent["files"]["file"][1].decode("utf-8")
        self.assertNotIn(FAKE_NEW_KEY, attachment)
        self.assertNotIn(FAKE_NEW_KEY, sent["data"]["content"])


if __name__ == "__main__":
    unittest.main()
