"""Modular Norwegian text-to-speech providers.

Default chain: local offline Piper (no_NO-talesyntese-medium) -> Norwegian-only Windows SAPI fallback.
EdgeTextToSpeech is kept as an optional, non-default provider.
"""

from __future__ import annotations

import asyncio
import io
import threading
import wave
import os
import re
import time
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from config.settings import get_logger
from voice.text_cleanup import prepare_text_for_speech

DEFAULT_NORWEGIAN_VOICE = "nb-NO-PernilleNeural"
NORWEGIAN_VOICES = ("nb-NO-PernilleNeural", "nb-NO-FinnNeural")

TTS_EMPTY_TEXT_ERROR_NO = "Det er ingen tekst å lese opp i denne meldingen."
TTS_NORWEGIAN_VOICE_UNAVAILABLE_NO = (
    "Klarte ikke å hente den norske opplesingsstemmen akkurat nå. Prøv gjerne igjen om et øyeblikk."
)
TTS_NO_NORWEGIAN_WINDOWS_VOICE_NO = "Windows har ingen norsk stemme installert, så reserveopplesing er ikke mulig."
NORWEGIAN_CULTURE_PREFIXES = ("nb", "nn", "no")
EDGE_CHUNK_MAX_CHARS = 400
_NO_NORWEGIAN_VOICE_EXIT_CODE = 3

TTS_FAILED_ERROR_NO = (
    "Klarte ikke å lese opp svaret akkurat nå. Sjekk internettforbindelsen eller lydinnstillingene, og prøv igjen."
)


@dataclass
class SpeechAudioResult:
    """Synthesized speech audio ready for playback."""

    ok: bool
    audio_bytes: bytes = b""
    audio_format: str = "mp3"
    error_no: str = ""
    provider: str = ""


class TextToSpeechProvider(ABC):
    """Abstract interface for text-to-speech synthesis."""

    @abstractmethod
    def synthesize(self, text: str, voice: str = DEFAULT_NORWEGIAN_VOICE) -> SpeechAudioResult:
        """Synthesize natural speech audio from text."""


def split_text_for_speech(text: str, max_chars: int = EDGE_CHUNK_MAX_CHARS) -> list[str]:
    """Split text into chunks of at most max_chars, preferring paragraph and sentence boundaries."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    sentences: list[str] = []
    for para in re.split(r"\n\s*\n|\n", text):
        para = para.strip()
        if para:
            sentences.extend(s.strip() for s in re.split(r"(?<=[.!?…:;])\s+", para) if s.strip())
    pieces: list[str] = []
    for sentence in sentences:
        while len(sentence) > max_chars:
            cut = sentence.rfind(" ", 0, max_chars)
            if cut <= 0:
                cut = max_chars
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            pieces.append(sentence)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + 1 + len(piece) > max_chars:
            chunks.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip() if current else piece
    if current:
        chunks.append(current)
    return chunks


def _is_norwegian_culture(culture_name: str) -> bool:
    name = (culture_name or "").strip().lower()
    return any(name == p or name.startswith(p + "-") for p in NORWEGIAN_CULTURE_PREFIXES)


class EdgeTextToSpeech(TextToSpeechProvider):
    """Microsoft Edge neural Norwegian voices (Pernille / Finn) via edge-tts.

    Long text is split on sentence boundaries; each chunk is retried with short backoff on
    transient service errors (e.g. websocket close code 1006, which the Norwegian voices
    return intermittently regardless of content). MP3 chunks of the same voice
    and bitrate are concatenated into a single playable stream.
    """

    def __init__(
        self,
        default_voice: str = DEFAULT_NORWEGIAN_VOICE,
        max_attempts: int = 5,
        backoff_seconds: tuple[float, ...] = (0.4, 1.0, 2.0, 3.0),
        chunk_timeout_seconds: float = 45.0,
        max_chunk_chars: int = EDGE_CHUNK_MAX_CHARS,
        sleep=time.sleep,
    ) -> None:
        self._default_voice = default_voice
        self._max_attempts = max(1, max_attempts)
        self._backoff = backoff_seconds
        self._timeout = chunk_timeout_seconds
        self._max_chunk_chars = max_chunk_chars
        self._sleep = sleep
        self._logger = get_logger()

    @staticmethod
    async def _collect_mp3(cleaned_text: str, voice: str) -> bytes:
        import edge_tts  # type: ignore[import-not-found]

        communicate = edge_tts.Communicate(cleaned_text, voice=voice)
        buf = bytearray()
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if data:
                    buf.extend(data)
        return bytes(buf)

    def _synthesize_chunk(self, chunk: str, voice: str) -> bytes:
        last_exc: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            try:
                audio = asyncio.run(asyncio.wait_for(self._collect_mp3(chunk, voice), timeout=self._timeout))
                if audio:
                    return audio
                last_exc = RuntimeError("edge-tts returned no audio")
            except Exception as exc:  # network / websocket / timeout errors are transient
                last_exc = exc
            self._logger.warning(
                "EdgeTextToSpeech attempt %s/%s failed (%s chars): %s", attempt, self._max_attempts, len(chunk), last_exc
            )
            if attempt < self._max_attempts:
                delay = self._backoff[min(attempt - 1, len(self._backoff) - 1)] if self._backoff else 0.0
                self._sleep(delay)
        raise RuntimeError(str(last_exc) if last_exc else "edge-tts failed")

    def synthesize(self, text: str, voice: str = DEFAULT_NORWEGIAN_VOICE) -> SpeechAudioResult:
        cleaned = prepare_text_for_speech(text)
        if not cleaned:
            return SpeechAudioResult(ok=False, error_no=TTS_EMPTY_TEXT_ERROR_NO, provider="edge-tts")

        chosen_voice = voice or self._default_voice
        audio = bytearray()
        try:
            for chunk in split_text_for_speech(cleaned, self._max_chunk_chars):
                audio.extend(self._synthesize_chunk(chunk, chosen_voice))
        except Exception as exc:
            self._logger.warning("EdgeTextToSpeech failed: %s", exc)
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="edge-tts")

        if not audio:
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="edge-tts")
        return SpeechAudioResult(ok=True, audio_bytes=bytes(audio), audio_format="mp3", provider="edge-tts")


PIPER_DEFAULT_MODEL = "no_NO-talesyntese-medium"
PIPER_HF_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main/no/no_NO/talesyntese/medium"
DEFAULT_VOICES_DIR = Path(__file__).resolve().parent.parent / "data" / "voices"


def resolve_default_voices_dir(model_name: str = "no_NO-talesyntese-medium") -> Path:
    """Pick the voices folder: user data first, then bundled voices, else the writable user folder.

    In source mode both candidates are <repo>/data/voices, so behaviour is unchanged.
    """
    try:
        from config.paths import find_voice_dirs, get_user_data_dir

        candidates = find_voice_dirs()
        for folder in candidates:
            if (folder / f"{model_name}.onnx").is_file() and (folder / f"{model_name}.onnx.json").is_file():
                return folder
        # Nothing found yet: download into the writable user data folder.
        return get_user_data_dir() / "voices"
    except Exception:  # noqa: BLE001
        return DEFAULT_VOICES_DIR

TTS_PIPER_MODEL_MISSING_OFFLINE_NO = (
    "Den norske opplesingsstemmen er ikke lastet ned ennå, og jeg får ikke kontakt med internett. "
    "Koble til internett og prøv igjen."
)


class PiperTextToSpeech(TextToSpeechProvider):
    """Local, offline Norwegian neural TTS using piper-tts (default voice: no_NO-talesyntese-medium).

    The voice is loaded lazily once and cached (thread-safe), so repeated read-aloud is fast.
    Missing model files are downloaded once from Hugging Face with atomic writes.
    """

    def __init__(
        self,
        voices_dir: str | os.PathLike[str] | None = None,
        model_name: str = PIPER_DEFAULT_MODEL,
        base_url: str = PIPER_HF_BASE_URL,
        download_timeout_seconds: float = 120.0,
    ) -> None:
        self._voices_dir = Path(voices_dir) if voices_dir is not None else resolve_default_voices_dir(model_name)
        self._model_name = model_name
        self._base_url = base_url.rstrip("/")
        self._download_timeout = download_timeout_seconds
        self._voice = None
        self._lock = threading.Lock()
        self._logger = get_logger()

    @property
    def model_path(self) -> Path:
        return self._voices_dir / f"{self._model_name}.onnx"

    @property
    def config_path(self) -> Path:
        return self._voices_dir / f"{self._model_name}.onnx.json"

    def _download_file(self, url: str, target: Path) -> None:
        """Download url to target atomically (temp file + os.replace)."""
        import requests

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as out:
                with requests.get(url, stream=True, timeout=self._download_timeout) as resp:
                    resp.raise_for_status()
                    for block in resp.iter_content(chunk_size=1024 * 256):
                        if block:
                            out.write(block)
            if os.path.getsize(tmp_name) == 0:
                raise RuntimeError(f"Downloaded empty file from {url}")
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def ensure_model_files(self) -> None:
        """Download any missing model files. Raises on failure."""
        for path in (self.config_path, self.model_path):
            if not path.is_file() or path.stat().st_size == 0:
                url = f"{self._base_url}/{path.name}"
                self._logger.info("Downloading Piper voice file %s", url)
                self._download_file(url, path)

    @staticmethod
    def _load_piper_voice(model_path: str, config_path: str):
        try:
            from piper_tts.voice import PiperVoice  # type: ignore[import-not-found]
        except ImportError:
            from piper.voice import PiperVoice  # type: ignore[import-not-found,no-redef]
        return PiperVoice.load(model_path, config_path=config_path)

    def get_voice(self):
        """Return the cached PiperVoice, downloading and loading it on first use."""
        with self._lock:
            if self._voice is None:
                self.ensure_model_files()
                self._voice = self._load_piper_voice(str(self.model_path), str(self.config_path))
            return self._voice

    @staticmethod
    def _synthesize_wav_bytes(piper_voice, text: str) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav_file:
            piper_voice.synthesize_wav(text, wav_file)
        return buf.getvalue()

    def synthesize(self, text: str, voice: str = DEFAULT_NORWEGIAN_VOICE) -> SpeechAudioResult:
        del voice  # Piper uses its configured Norwegian model.
        cleaned = prepare_text_for_speech(text)
        if not cleaned:
            return SpeechAudioResult(ok=False, error_no=TTS_EMPTY_TEXT_ERROR_NO, provider="piper")
        try:
            piper_voice = self.get_voice()
        except Exception as exc:
            self._logger.warning("PiperTextToSpeech could not load voice: %s", exc)
            return SpeechAudioResult(ok=False, error_no=TTS_PIPER_MODEL_MISSING_OFFLINE_NO, provider="piper")
        try:
            wav_bytes = self._synthesize_wav_bytes(piper_voice, cleaned)
        except Exception as exc:
            self._logger.warning("PiperTextToSpeech synthesis failed: %s", exc)
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="piper")
        if len(wav_bytes) <= 44:
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="piper")
        return SpeechAudioResult(ok=True, audio_bytes=wav_bytes, audio_format="wav", provider="piper")


class WindowsFallbackTextToSpeech(TextToSpeechProvider):
    """Offline fallback using Windows System.Speech, ONLY with an installed Norwegian voice.

    Never reads Norwegian text with an English (or other non-Norwegian) voice.
    """

    def __init__(self) -> None:
        self._logger = get_logger()

    @property
    def is_available(self) -> bool:
        return sys.platform == "win32"

    def _run_powershell(self, ps_script: str, env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
            check=False,
        )

    def installed_voice_cultures(self) -> list[str]:
        """Return culture names (e.g. 'en-US') of installed, enabled Windows voices."""
        if not self.is_available:
            return []
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo.Culture.Name }; "
            "$s.Dispose()"
        )
        try:
            proc = self._run_powershell(ps, dict(os.environ), 15)
        except Exception as exc:
            self._logger.warning("Could not list Windows voices: %s", exc)
            return []
        return [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]

    def has_norwegian_voice(self) -> bool:
        return any(_is_norwegian_culture(c) for c in self.installed_voice_cultures())

    def synthesize(self, text: str, voice: str = DEFAULT_NORWEGIAN_VOICE) -> SpeechAudioResult:
        del voice  # Windows SAPI uses the installed Norwegian voice, if any.
        if not self.is_available:
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="windows-sapi")

        cleaned = prepare_text_for_speech(text)
        if not cleaned:
            return SpeechAudioResult(ok=False, error_no=TTS_EMPTY_TEXT_ERROR_NO, provider="windows-sapi")

        if not self.has_norwegian_voice():
            self._logger.info("No Norwegian Windows voice installed; refusing non-Norwegian fallback voice.")
            return SpeechAudioResult(ok=False, error_no=TTS_NO_NORWEGIAN_WINDOWS_VOICE_NO, provider="windows-sapi")

        tmp_wav = ""
        try:
            with tempfile.NamedTemporaryFile(prefix="enkelpc_tts_", suffix=".wav", delete=False) as f:
                tmp_wav = f.name

            # The script re-checks for a Norwegian voice and exits without speaking if none exists.
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$noVoice = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and ("
                "$_.VoiceInfo.Culture.Name -like 'nb*' -or $_.VoiceInfo.Culture.Name -like 'nn*' "
                "-or $_.VoiceInfo.Culture.Name -like 'no*') } | Select-Object -First 1; "
                f"if (-not $noVoice) {{ $s.Dispose(); exit {_NO_NORWEGIAN_VOICE_EXIT_CODE} }}; "
                "$s.SelectVoice($noVoice.VoiceInfo.Name); "
                "$s.SetOutputToWaveFile($env:ENKELPC_TTS_OUT); "
                "$s.Speak($env:ENKELPC_TTS_TEXT); "
                "$s.Dispose()"
            )
            env = dict(os.environ)
            env["ENKELPC_TTS_OUT"] = tmp_wav
            env["ENKELPC_TTS_TEXT"] = cleaned

            proc = self._run_powershell(ps_script, env, 60)
            if proc.returncode == _NO_NORWEGIAN_VOICE_EXIT_CODE:
                return SpeechAudioResult(ok=False, error_no=TTS_NO_NORWEGIAN_WINDOWS_VOICE_NO, provider="windows-sapi")
            if proc.returncode != 0:
                self._logger.warning("WindowsFallbackTextToSpeech failed (rc=%s): %s", proc.returncode, (proc.stderr or "").strip())
                return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="windows-sapi")

            with open(tmp_wav, "rb") as f:
                wav_bytes = f.read()
            if len(wav_bytes) <= 44:
                return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="windows-sapi")
            return SpeechAudioResult(ok=True, audio_bytes=wav_bytes, audio_format="wav", provider="windows-sapi")
        except Exception as exc:
            self._logger.warning("WindowsFallbackTextToSpeech exception: %s", exc)
            return SpeechAudioResult(ok=False, error_no=TTS_FAILED_ERROR_NO, provider="windows-sapi")
        finally:
            if tmp_wav:
                try:
                    os.unlink(tmp_wav)
                except OSError:
                    pass


class CompositeTextToSpeech(TextToSpeechProvider):
    """Try the primary Norwegian voice (Piper by default); fall back only to a Norwegian Windows voice."""

    def __init__(
        self,
        primary: TextToSpeechProvider | None = None,
        fallback: TextToSpeechProvider | None = None,
    ) -> None:
        self._primary = primary if primary is not None else PiperTextToSpeech()
        self._fallback = fallback if fallback is not None else WindowsFallbackTextToSpeech()
        self._logger = get_logger()

    def synthesize(self, text: str, voice: str = DEFAULT_NORWEGIAN_VOICE) -> SpeechAudioResult:
        cleaned = prepare_text_for_speech(text)
        if not cleaned:
            return SpeechAudioResult(ok=False, error_no=TTS_EMPTY_TEXT_ERROR_NO, provider="composite")

        primary_res = self._primary.synthesize(text, voice=voice)
        if primary_res.ok and primary_res.audio_bytes:
            return primary_res

        unavailable = SpeechAudioResult(ok=False, error_no=TTS_NORWEGIAN_VOICE_UNAVAILABLE_NO, provider="composite")
        if isinstance(self._fallback, WindowsFallbackTextToSpeech) and not self._fallback.is_available:
            return unavailable

        self._logger.info("Primary TTS failed; trying Norwegian-only offline fallback provider.")
        fallback_res = self._fallback.synthesize(text, voice=voice)
        if fallback_res.ok and fallback_res.audio_bytes:
            return fallback_res
        return unavailable


def create_default_tts(voices_dir: str | os.PathLike[str] | None = None) -> CompositeTextToSpeech:
    """Default read-aloud chain: local Piper first, Norwegian-only Windows voice as fallback (no edge-tts)."""
    return CompositeTextToSpeech(primary=PiperTextToSpeech(voices_dir=voices_dir), fallback=WindowsFallbackTextToSpeech())
