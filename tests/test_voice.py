"""Unit tests for the local Piper read-aloud provider."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from voice import tts as tts_mod  # noqa: E402


class FakePiperVoice:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def synthesize_wav(self, text: str, wav_file: wave.Wave_write) -> None:
        self.calls.append(text)
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(22050)
        wav_file.writeframes(b"\x01\x00" * 2205)


def _write_model_files(folder: Path) -> None:
    (folder / "no_NO-talesyntese-medium.onnx").write_bytes(b"onnx")
    (folder / "no_NO-talesyntese-medium.onnx.json").write_text("{}", encoding="utf-8")


class PiperTextToSpeechTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_synthesize_returns_wav_and_caches_voice(self) -> None:
        _write_model_files(self.dir)
        fake = FakePiperVoice()
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir)
        with mock.patch.object(tts_mod.PiperTextToSpeech, "_load_piper_voice", return_value=fake) as load, \
             mock.patch.object(piper, "_download_file") as dl:
            r1 = piper.synthesize("Hei! Jeg åpnet **VG** for deg.")
            r2 = piper.synthesize("Ha en fin dag.")
        self.assertTrue(r1.ok and r2.ok)
        self.assertEqual(r1.audio_format, "wav")
        self.assertEqual(r1.provider, "piper")
        self.assertTrue(r1.audio_bytes.startswith(b"RIFF"))
        with wave.open(io.BytesIO(r1.audio_bytes)) as w:
            self.assertEqual(w.getframerate(), 22050)
        load.assert_called_once()
        dl.assert_not_called()
        self.assertNotIn("**", fake.calls[0])

    def test_voice_loaded_once_across_threads(self) -> None:
        _write_model_files(self.dir)
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir)
        with mock.patch.object(tts_mod.PiperTextToSpeech, "_load_piper_voice", return_value=FakePiperVoice()) as load:
            threads = [threading.Thread(target=piper.get_voice) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        load.assert_called_once()

    def test_missing_model_is_downloaded(self) -> None:
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir / "voices")
        urls: list[str] = []

        def fake_download(url: str, target: Path) -> None:
            urls.append(url)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"x")

        with mock.patch.object(piper, "_download_file", side_effect=fake_download), \
             mock.patch.object(tts_mod.PiperTextToSpeech, "_load_piper_voice", return_value=FakePiperVoice()):
            res = piper.synthesize("Hei")
        self.assertTrue(res.ok)
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(u.startswith(tts_mod.PIPER_HF_BASE_URL) for u in urls))
        self.assertTrue(any(u.endswith(".onnx") for u in urls))
        self.assertTrue(any(u.endswith(".onnx.json") for u in urls))

    def test_offline_without_model_gives_norwegian_error(self) -> None:
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir)
        with mock.patch.object(piper, "_download_file", side_effect=OSError("no network")), \
             mock.patch.object(tts_mod.PiperTextToSpeech, "_load_piper_voice") as load:
            res = piper.synthesize("Hei")
        self.assertFalse(res.ok)
        self.assertEqual(res.error_no, tts_mod.TTS_PIPER_MODEL_MISSING_OFFLINE_NO)
        load.assert_not_called()

    def test_atomic_download_leaves_no_partial_file_on_failure(self) -> None:
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir)
        target = self.dir / "model.onnx"
        with mock.patch("requests.get", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                piper._download_file("https://example.invalid/model.onnx", target)
        self.assertFalse(target.exists())
        self.assertEqual(os.listdir(self.dir), [])

    def test_empty_text(self) -> None:
        piper = tts_mod.PiperTextToSpeech(voices_dir=self.dir)
        res = piper.synthesize("   ")
        self.assertFalse(res.ok)
        self.assertEqual(res.error_no, tts_mod.TTS_EMPTY_TEXT_ERROR_NO)

    def test_default_chain_prefers_piper_and_excludes_edge(self) -> None:
        comp = tts_mod.create_default_tts()
        self.assertIsInstance(comp._primary, tts_mod.PiperTextToSpeech)
        self.assertIsInstance(comp._fallback, tts_mod.WindowsFallbackTextToSpeech)
        self.assertNotIsInstance(comp._primary, tts_mod.EdgeTextToSpeech)
        self.assertNotIsInstance(comp._fallback, tts_mod.EdgeTextToSpeech)
        self.assertIsInstance(tts_mod.CompositeTextToSpeech()._primary, tts_mod.PiperTextToSpeech)


if __name__ == "__main__":
    unittest.main()
