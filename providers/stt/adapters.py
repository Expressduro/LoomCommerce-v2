"""Deepgram streaming/batch STT adapter (Section 4 & 5) + Groq Whisper & local fallback."""

from __future__ import annotations

import math
import time

import httpx

from core.config import get_settings
from providers.stt.interface import STTProvider, STTResult
from providers.stt.offline import OfflineEnglish


def _detect_audio_mime(audio_bytes: bytes) -> tuple[str, str]:
    if audio_bytes.startswith(b"RIFF"):
        return "audio/wav", "audio.wav"
    if audio_bytes.startswith(b"OggS"):
        return "audio/ogg", "audio.ogg"
    if audio_bytes.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3")):
        return "audio/mpeg", "audio.mp3"
    return "audio/webm", "audio.webm"


class DeepgramSTTProvider(STTProvider):
    name = "deepgram"

    def __init__(self) -> None:
        self.settings = get_settings()

    def is_configured(self) -> bool:
        return bool(self.settings.deepgram_api_key.strip())

    async def transcribe(self, audio_bytes: bytes, language: str = "en-IN") -> STTResult:
        start = time.perf_counter()
        lang_code = {"hinglish": "multi", "hi-IN": "hi"}.get(language, "en-IN")
        mime, _ = _detect_audio_mime(audio_bytes)
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"https://api.deepgram.com/v1/listen?model=nova-3&language={lang_code}&smart_format=true",
                headers={
                    "Authorization": f"Token {self.settings.deepgram_api_key}",
                    "Content-Type": mime,
                },
                content=audio_bytes,
            )
        resp.raise_for_status()
        data = resp.json()
        alt = data.get("results", {}).get("channels", [{}])[0].get("alternatives", [{}])[0]
        return STTResult(
            text=alt.get("transcript", "").strip(),
            confidence=float(alt.get("confidence", 0.0)),
            provider=self.name,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class GroqWhisperSTTProvider(STTProvider):
    name = "groq-whisper"

    def __init__(self) -> None:
        self.settings = get_settings()

    def is_configured(self) -> bool:
        return bool((self.settings.speech_groq_key or self.settings.groq_api_key).strip())

    async def transcribe(self, audio_bytes: bytes, language: str = "en-IN") -> STTResult:
        start = time.perf_counter()
        mime, filename = _detect_audio_mime(audio_bytes)
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={
                    "Authorization": f"Bearer {(self.settings.speech_groq_key or self.settings.groq_api_key)}"
                },
                data={
                    "model": "whisper-large-v3",
                    "response_format": "verbose_json",
                    "temperature": "0",
                    **(
                        {"language": "en"}
                        if language == "en-IN"
                        else {"language": "hi"}
                        if language == "hi-IN"
                        else {}
                    ),
                },
                files={"file": (filename, audio_bytes, mime)},
            )
        resp.raise_for_status()
        data = resp.json()
        text = data.get("text", "").strip()
        segments = data.get("segments") or []
        # A conservative quality estimate, not a calibrated word probability.
        quality = [
            min(
                1 - float(x.get("no_speech_prob", 1)),
                math.exp(min(0, float(x.get("avg_logprob", -10)))),
            )
            for x in segments
        ]
        certainty = sum(quality) / max(1, len(quality))
        return STTResult(
            text=text,
            confidence=certainty if text else 0.0,
            provider=self.name,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class LocalFallbackSTTProvider(STTProvider):
    name = "local-stt-fallback"

    def is_configured(self) -> bool:
        return True

    async def transcribe(self, audio_bytes: bytes, language: str = "en-IN") -> STTResult:
        start = time.perf_counter()
        return STTResult(
            text="",
            confidence=0.0,
            provider=self.name,
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )


def get_stt_chain() -> list[STTProvider]:
    return [
        p
        for p in (
            DeepgramSTTProvider(),
            GroqWhisperSTTProvider(),
            OfflineEnglish(),
            LocalFallbackSTTProvider(),
        )
        if p.is_configured()
    ]
