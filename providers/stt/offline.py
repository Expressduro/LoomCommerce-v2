"""English speech recognition with a local model and bounded in-memory decoding."""

import asyncio
import io
import json
import time
from functools import lru_cache
from importlib.util import find_spec

from core.config import get_settings
from providers.stt.interface import STTProvider, STTResult

_slots = asyncio.Semaphore(2)


@lru_cache(maxsize=1)
def _model(path):
    import vosk

    vosk.SetLogLevel(-1)
    return vosk.Model(str(path))


def _recognize(audio, path):
    import wave

    import vosk

    with wave.open(io.BytesIO(audio), "rb") as wav:
        if (
            wav.getnchannels() != 1
            or wav.getsampwidth() != 2
            or wav.getframerate() != 16000
            or not 0 < wav.getnframes() <= 480000
        ):
            raise ValueError("Expected mono PCM at 16 kHz up to 30 seconds")
        pcm = wav.readframes(wav.getnframes())
        if len(pcm) != wav.getnframes() * 2:
            raise ValueError("Incomplete audio")
    rec = vosk.KaldiRecognizer(_model(path), 16000)
    rec.SetWords(True)
    words = []
    for offset in range(0, len(pcm), 8000):
        if rec.AcceptWaveform(pcm[offset : offset + 8000]):
            words.extend(json.loads(rec.Result()).get("result", []))
    words.extend(json.loads(rec.FinalResult()).get("result", []))
    return " ".join(w["word"] for w in words), sum(w["conf"] for w in words) / max(1, len(words))


class OfflineEnglish(STTProvider):
    name = "vosk-local-en"

    def is_configured(self):
        path = get_settings().local_speech_model
        return bool(path and (path / "am/final.mdl").is_file() and find_spec("vosk"))

    async def transcribe(self, audio_bytes, language="en-IN"):
        if not language.lower().startswith("en"):
            raise ValueError("English speech only")
        started = time.perf_counter()
        async with _slots:
            text, confidence = await asyncio.to_thread(
                _recognize, audio_bytes, get_settings().local_speech_model
            )
        return STTResult(text, confidence, self.name, (time.perf_counter() - started) * 1000)
