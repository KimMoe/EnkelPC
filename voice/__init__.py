"""Modular Norwegian speech-to-text (STT) and text-to-speech (TTS) package for EnkelPC."""

from voice.text_cleanup import prepare_text_for_speech
from voice.stt import GeminiSpeechToText, SpeechToTextProvider, TranscriptionResult
from voice.tts import (
    DEFAULT_NORWEGIAN_VOICE,
    NORWEGIAN_VOICES,
    CompositeTextToSpeech,
    EdgeTextToSpeech,
    PiperTextToSpeech,
    create_default_tts,
    SpeechAudioResult,
    TextToSpeechProvider,
    WindowsFallbackTextToSpeech,
)
from voice.audio_io import MicRecorder, SpeechPlayer, is_audio_too_quiet, pcm16_to_wav_bytes

__all__ = [
    "prepare_text_for_speech",
    "TranscriptionResult",
    "SpeechToTextProvider",
    "GeminiSpeechToText",
    "DEFAULT_NORWEGIAN_VOICE",
    "NORWEGIAN_VOICES",
    "SpeechAudioResult",
    "TextToSpeechProvider",
    "EdgeTextToSpeech",
    "PiperTextToSpeech",
    "create_default_tts",
    "WindowsFallbackTextToSpeech",
    "CompositeTextToSpeech",
    "pcm16_to_wav_bytes",
    "is_audio_too_quiet",
    "MicRecorder",
    "SpeechPlayer",
]
