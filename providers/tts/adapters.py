"""TTSProvider interface and adapters (Deepgram Aura-2, Cartesia Sonic, local clause-chunked fallback)."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from core.config import get_settings


@dataclass
class TTSChunk:
    audio_bytes: bytes
    text_clause: str
    provider: str
    first_audio_ms: float
    content_type: str = "audio/mpeg"


class TTSProvider(ABC):
    name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether TTS credentials exist."""

    @abstractmethod
    async def synthesize_clause(self, text: str, language: str = "en-IN") -> TTSChunk:
        """Synthesize a single clause for low-latency streaming playback."""

    async def stream_clauses(
        self, clauses: list[str], language: str = "en-IN"
    ) -> AsyncIterator[TTSChunk]:
        for clause in clauses:
            if clause.strip():
                yield await self.synthesize_clause(clause.strip(), language=language)


_shared_tts_client: httpx.AsyncClient | None = None


def _get_tts_client() -> httpx.AsyncClient:
    global _shared_tts_client
    if _shared_tts_client is None or _shared_tts_client.is_closed:
        _shared_tts_client = httpx.AsyncClient(
            timeout=10.0,
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
        )
    return _shared_tts_client


class DeepgramTTSProvider(TTSProvider):
    name = "deepgram-aura2"

    def __init__(self) -> None:
        self.settings = get_settings()

    def is_configured(self) -> bool:
        return bool(self.settings.deepgram_api_key.strip())

    async def synthesize_clause(self, text: str, language: str = "en-IN") -> TTSChunk:
        start = time.perf_counter()
        client = _get_tts_client()
        resp = await client.post(
            "https://api.deepgram.com/v1/speak?model=aura-2-asteria-en&encoding=mp3",
            headers={
                "Authorization": f"Token {self.settings.deepgram_api_key}",
                "Content-Type": "application/json",
            },
            json={"text": text},
        )
        resp.raise_for_status()
        if not resp.content or not resp.headers.get("content-type", "").startswith("audio/"):
            raise ValueError("Empty speech response")
        return TTSChunk(
            audio_bytes=resp.content,
            text_clause=text,
            provider=self.name,
            first_audio_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class CartesiaTTSProvider(TTSProvider):
    name = "cartesia-sonic"

    def __init__(self) -> None:
        self.settings = get_settings()

    def is_configured(self) -> bool:
        return bool(self.settings.cartesia_api_key.strip())

    async def synthesize_clause(self, text: str, language: str = "en-IN") -> TTSChunk:
        start = time.perf_counter()
        client = _get_tts_client()
        resp = await client.post(
            "https://api.cartesia.ai/tts/bytes",
            headers={
                "X-API-Key": self.settings.cartesia_api_key,
                "Cartesia-Version": "2024-06-10",
                "Content-Type": "application/json",
            },
            json={
                "model_id": "sonic-2",
                "transcript": text,
                "voice": {"mode": "id", "id": "a0e99841-438c-4a64-b679-ae501e7d6091"},
                "output_format": {"container": "mp3", "sample_rate": 24000},
            },
        )
        resp.raise_for_status()
        if not resp.content or not resp.headers.get("content-type", "").startswith("audio/"):
            raise ValueError("Empty speech response")
        return TTSChunk(
            audio_bytes=resp.content,
            text_clause=text,
            provider=self.name,
            first_audio_ms=round((time.perf_counter() - start) * 1000, 2),
        )


class LocalFallbackTTSProvider(TTSProvider):
    name = "browser-speech-fallback"

    def is_configured(self) -> bool:
        return True

    async def synthesize_clause(self, text: str, language: str = "en-IN") -> TTSChunk:
        return TTSChunk(
            audio_bytes=b"",
            text_clause=text,
            provider=self.name,
            first_audio_ms=12.0,
            content_type="text/plain",
        )


def get_tts_chain() -> list[TTSProvider]:
    return [
        p
        for p in (DeepgramTTSProvider(), CartesiaTTSProvider(), LocalFallbackTTSProvider())
        if p.is_configured()
    ]
