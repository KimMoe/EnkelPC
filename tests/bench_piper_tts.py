"""Silent live benchmark of the local Piper read-aloud provider (no audio playback)."""

import io
import sys
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from voice.tts import PiperTextToSpeech  # noqa: E402

SHORT = "Hei! Jeg åpnet VG for deg i nettleseren."
LONG = (
    "Det er leit å miste lyden, men ikke fortvil, vi skal nok finne ut av det sammen. "
    "Først må du sjekke at hodetelefonene er ordentlig koblet til, eller at de er slått på hvis de er trådløse. "
    "Se deretter nede i høyre hjørne av skjermen, og klikk på det lille høyttalerikonet. "
    "Sjekk at volumet ikke står på null, og at lyden ikke er dempet. "
    "Hvis det fortsatt er stille, kan du be meg om å bytte lyden til hodetelefonene, så ordner jeg det for deg. "
    "Du kan også be meg åpne lydinnstillingene, så ser vi sammen om datamaskinen har funnet hodetelefonene dine. "
    "Fikk du det til, eller trenger du mer hjelp? Jeg er her hele tiden."
)

piper = PiperTextToSpeech()
t0 = time.perf_counter()
piper.get_voice()
print(f"Model load: {(time.perf_counter() - t0) * 1000:.0f} ms")
for label, text in (("short", SHORT), ("long", LONG)):
    t0 = time.perf_counter()
    res = piper.synthesize(text)
    ms = (time.perf_counter() - t0) * 1000
    if not res.ok:
        print(f"{label}: FAILED {res.error_no}")
        continue
    with wave.open(io.BytesIO(res.audio_bytes)) as w:
        dur = w.getnframes() / w.getframerate()
        rate = w.getframerate()
    print(f"{label} ({len(text)} chars): synth {ms:.0f} ms, {len(res.audio_bytes)} bytes, {dur:.2f} s audio @ {rate} Hz")
