"""QtMultimedia microphone recording and speech playback helpers for EnkelPC."""

from __future__ import annotations

import array
import io
import math
import os
import sys
import tempfile
import wave
from typing import Any

from PySide6.QtCore import QBuffer, QIODevice, QObject, QTimer, QUrl, Signal

from config.settings import get_logger

DEFAULT_SAMPLE_RATE = 16000
DEFAULT_CHANNELS = 1
MIN_RECORDING_SECONDS = 0.3
MAX_RECORDING_MS = 60_000


def pcm16_to_wav_bytes(
    pcm_bytes: bytes,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
) -> bytes:
    """Wrap raw 16-bit signed little-endian PCM bytes in a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)  # 16-bit Int16 PCM
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def is_audio_too_quiet(pcm_bytes: bytes, min_rms: float = 80.0) -> bool:
    """Return True if 16-bit PCM audio is effectively silent."""
    if len(pcm_bytes) < 4:
        return True
    usable = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    samples = array.array("h")
    samples.frombytes(usable)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return True
    mean_sq = sum(s * s for s in samples) / len(samples)
    rms = math.sqrt(mean_sq)
    return rms < min_rms


class MicRecorder(QObject):
    """Records 16 kHz mono Int16 WAV audio from the default microphone via PySide6.QtMultimedia."""

    recording_started = Signal()
    recording_stopped = Signal(bytes)
    recording_error = Signal(str)

    def __init__(self, parent: QObject | None = None, max_duration_ms: int = MAX_RECORDING_MS) -> None:
        super().__init__(parent)
        self._logger = get_logger()
        self._max_duration_ms = max_duration_ms
        self._audio_source: Any = None
        self._buffer: QBuffer | None = None
        self._recording = False

        self._cap_timer = QTimer(self)
        self._cap_timer.setSingleShot(True)
        self._cap_timer.timeout.connect(self.stop)

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self) -> bool:
        """Start capturing microphone audio; emits recording_error if no mic is available."""
        if self._recording:
            return True
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices

            device = QMediaDevices.defaultAudioInput()
            if device.isNull():
                self.recording_error.emit(
                    "Fant ingen mikrofon på datamaskinen. Sjekk at mikrofonen eller hodetelefonene er koblet til."
                )
                return False

            fmt = QAudioFormat()
            fmt.setSampleRate(DEFAULT_SAMPLE_RATE)
            fmt.setChannelCount(DEFAULT_CHANNELS)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(fmt):
                fmt = device.preferredFormat()
                fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
                fmt.setChannelCount(DEFAULT_CHANNELS)

            self._sample_rate = fmt.sampleRate() or DEFAULT_SAMPLE_RATE
            self._channels = fmt.channelCount() or DEFAULT_CHANNELS

            self._buffer = QBuffer(self)
            self._buffer.open(QIODevice.OpenModeFlag.ReadWrite)
            self._audio_source = QAudioSource(device, fmt, self)
            self._audio_source.start(self._buffer)
            self._recording = True
            self._cap_timer.start(self._max_duration_ms)
            self.recording_started.emit()
            return True
        except Exception as exc:
            self._logger.warning("MicRecorder start failed: %s", exc)
            self._cleanup()
            self.recording_error.emit(
                "Klarte ikke å starte mikrofonopptaket. Sjekk at mikrofonen er tilkoblet og tillatt i Windows."
            )
            return False

    def stop(self) -> None:
        """Stop recording and emit WAV bytes (or recording_error if too short / silent)."""
        if not self._recording:
            return
        self._cap_timer.stop()
        self._recording = False
        pcm_bytes = b""
        try:
            if self._audio_source is not None:
                self._audio_source.stop()
            if self._buffer is not None:
                pcm_bytes = bytes(self._buffer.data())
        finally:
            self._cleanup()

        sample_rate = getattr(self, "_sample_rate", DEFAULT_SAMPLE_RATE)
        channels = getattr(self, "_channels", DEFAULT_CHANNELS)
        min_bytes = int(sample_rate * channels * 2 * MIN_RECORDING_SECONDS)
        if len(pcm_bytes) < min_bytes:
            self.recording_error.emit(
                "Opptaket ble for kort. Trykk på Snakk, si det du vil, og trykk Stopp når du er ferdig."
            )
            return
        if is_audio_too_quiet(pcm_bytes):
            self.recording_error.emit(
                "Jeg hørte ingen lyd fra mikrofonen. Sjekk at mikrofonen ikke er dempet, og prøv igjen."
            )
            return

        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=sample_rate, channels=channels)
        self.recording_stopped.emit(wav_bytes)

    def cancel(self) -> None:
        """Abort any active recording without emitting audio."""
        self._cap_timer.stop()
        self._recording = False
        if self._audio_source is not None:
            try:
                self._audio_source.stop()
            except Exception:
                pass
        self._cleanup()

    def _cleanup(self) -> None:
        if self._audio_source is not None:
            self._audio_source.deleteLater()
            self._audio_source = None
        if self._buffer is not None:
            try:
                self._buffer.close()
            except Exception:
                pass
            self._buffer.deleteLater()
            self._buffer = None


class SpeechPlayer(QObject):
    """Plays synthesized MP3/WAV speech bytes cleanly via PySide6.QtMultimedia."""

    playback_started = Signal()
    playback_finished = Signal()
    playback_error = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._logger = get_logger()
        self._player: Any = None
        self._audio_output: Any = None
        self._temp_file: str = ""
        self._playing = False

    @property
    def is_playing(self) -> bool:
        return self._playing

    def _ensure_player(self) -> bool:
        if self._player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self._audio_output = QAudioOutput(self)
            self._audio_output.setVolume(1.0)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio_output)
            self._player.playbackStateChanged.connect(self._on_state_changed)
            self._player.errorOccurred.connect(self._on_error)
            return True
        except Exception as exc:
            self._logger.warning("SpeechPlayer init failed: %s", exc)
            return False

    def play_bytes(self, audio_bytes: bytes, audio_format: str = "mp3") -> bool:
        """Stop any current playback, write audio to a temp file, and start playing."""
        self.stop(emit_finished=False)
        if not audio_bytes:
            self.playback_error.emit("Ingen lyddata å spille av.")
            return False
        if not self._ensure_player():
            self.playback_error.emit("Klarte ikke å starte lydavspilling på denne datamaskinen.")
            return False

        ext = ".wav" if audio_format.lower() == "wav" else ".mp3"
        try:
            with tempfile.NamedTemporaryFile(prefix="enkelpc_play_", suffix=ext, delete=False) as f:
                f.write(audio_bytes)
                self._temp_file = f.name
            self._playing = True
            self._player.setSource(QUrl.fromLocalFile(self._temp_file))
            self._player.play()
            self.playback_started.emit()
            return True
        except Exception as exc:
            self._logger.warning("SpeechPlayer play_bytes failed: %s", exc)
            self._playing = False
            self._cleanup_temp_file()
            self.playback_error.emit("Klarte ikke å spille av opplesingen.")
            return False

    def stop(self, emit_finished: bool = True) -> None:
        """Stop playback immediately and delete the temporary audio file."""
        was_playing = self._playing
        self._playing = False
        if self._player is not None:
            try:
                self._player.stop()
                self._player.setSource(QUrl())
            except Exception:
                pass
        self._cleanup_temp_file()
        if was_playing and emit_finished:
            self.playback_finished.emit()

    def _on_state_changed(self, state: Any) -> None:
        try:
            from PySide6.QtMultimedia import QMediaPlayer

            if state == QMediaPlayer.PlaybackState.StoppedState and self._playing:
                self._playing = False
                try:
                    self._player.setSource(QUrl())
                except Exception:
                    pass
                self._cleanup_temp_file()
                self.playback_finished.emit()
        except Exception:
            pass

    def _on_error(self, _error: Any, error_string: str) -> None:
        if not self._playing:
            return
        self._logger.warning("SpeechPlayer error: %s", error_string)
        self._playing = False
        try:
            if self._player is not None:
                self._player.setSource(QUrl())
        except Exception:
            pass
        self._cleanup_temp_file()
        self.playback_error.emit("Klarte ikke å spille av opplesingen.")

    def _cleanup_temp_file(self) -> None:
        if self._temp_file:
            path = self._temp_file
            self._temp_file = ""
            try:
                if os.path.exists(path):
                    os.unlink(path)
            except OSError:
                pass
