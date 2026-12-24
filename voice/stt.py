"""Modular speech-to-text providers for EnkelPC (Gemini audio first; pluggable for local NB-Whisper)."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from config.settings import get_gemini_api_key, get_gemini_model, get_logger

NO_API_KEY_STT_ERROR_NO = (
    "Talegjenkjenning krever en Gemini-nøkkel. Du kan fortsatt skrive meldingen din i feltet under."
)
NO_SPEECH_ERROR_NO = (
    "Jeg hørte ingen tydelig tale i opptaket. Prøv gjerne igjen og snakk litt nærmere mikrofonen."
)
TEMP_STT_ERROR_NO = (
    "Jeg fikk dessverre ikke kontakt med taletjenesten akkurat nå. Prøv gjerne igjen om et lite øyeblikk, "
    "eller skriv meldingen i feltet under."
)

NORWEGIAN_TRANSCRIPTION_PROMPT = (
    "Transkriber dette norske taleopptaket ordrett til vanlig norsk tekst. "
    "Returner kun selve teksten som ble sagt, uten anførselstegn eller kommentarer. "
    "Hvis det ikke er noen hørbar tale, returner tomt svar."
)


@dataclass
class TranscriptionResult:
    """Outcome of a speech-to-text transcription request."""

    ok: bool
    text: str = ""
    error_no: str = ""
    provider: str = ""


class SpeechToTextProvider(ABC):
    """Abstract interface so local NB-Whisper or other engines can be plugged in later."""

    @abstractmethod
    def transcribe(self, wav_bytes: bytes, language: str = "nb-NO") -> TranscriptionResult:
        """Transcribe 16 kHz mono WAV audio bytes into text."""


class GeminiSpeechToText(SpeechToTextProvider):
    """Norwegian speech-to-text using Gemini generateContent inline WAV audio."""

    RETRY_DELAYS: tuple[float, ...] = (0.5, 1.0)
    MIN_WAV_BYTES: int = 1000

    def __init__(self) -> None:
        self._logger = get_logger()

    @property
    def is_configured(self) -> bool:
        return bool(get_gemini_api_key())

    def _post_gemini(self, payload: dict[str, Any], timeout: int = 30) -> dict[str, Any] | None:
        api_key = get_gemini_api_key()
        if not api_key:
            return None
        model = get_gemini_model()
        # Send the key in a header, not in the URL query, so errors/URLs never contain it.
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        auth_headers = {"x-goog-api-key": api_key}
        body = json.dumps(payload).encode("utf-8")

        max_attempts = len(self.RETRY_DELAYS) + 1
        for attempt in range(max_attempts):
            retryable = True
            try:
                try:
                    import requests  # type: ignore[import-not-found]

                    resp = requests.post(url, json=payload, headers=auth_headers, timeout=timeout)
                    if resp.status_code == 200:
                        return resp.json()
                    self._logger.warning("Gemini STT HTTP %s (attempt %d)", resp.status_code, attempt + 1)
                    retryable = resp.status_code in (429, 500, 502, 503, 504)
                except ImportError:
                    req = urllib.request.Request(
                        url,
                        data=body,
                        headers={"Content-Type": "application/json", **auth_headers},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=timeout) as response:
                        return json.loads(response.read().decode("utf-8"))
            except (urllib.error.URLError, OSError, ValueError, Exception) as exc:
                from config.redaction import redact_secrets

                self._logger.warning("Gemini STT request error (attempt %d): %s: %s", attempt + 1, type(exc).__name__,
                                     redact_secrets(str(exc)))

            if not retryable or attempt >= len(self.RETRY_DELAYS):
                break
            delay = self.RETRY_DELAYS[attempt]
            if delay > 0:
                time.sleep(delay)
        return None

    @staticmethod
    def _extract_text(response_json: dict[str, Any] | None) -> str:
        if not isinstance(response_json, dict):
            return ""
        candidates = response_json.get("candidates") or []
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
        if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "«" and text[-1] == "»")):
            text = text[1:-1].strip()
        return text

    def transcribe(self, wav_bytes: bytes, language: str = "nb-NO") -> TranscriptionResult:
        if not wav_bytes or len(wav_bytes) < self.MIN_WAV_BYTES:
            return TranscriptionResult(ok=False, error_no=NO_SPEECH_ERROR_NO, provider="gemini")
        if not self.is_configured:
            return TranscriptionResult(ok=False, error_no=NO_API_KEY_STT_ERROR_NO, provider="gemini")

        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": NORWEGIAN_TRANSCRIPTION_PROMPT},
                        {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 300},
        }
        response = self._post_gemini(payload)
        if response is None:
            return TranscriptionResult(ok=False, error_no=TEMP_STT_ERROR_NO, provider="gemini")

        text = self._extract_text(response)
        if not text:
            return TranscriptionResult(ok=False, error_no=NO_SPEECH_ERROR_NO, provider="gemini")

        return TranscriptionResult(ok=True, text=text, provider="gemini")
