"""STTProvider interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class STTResult:
    text: str
    confidence: float
    provider: str
    latency_ms: float
    is_final: bool = True


class STTProvider(ABC):
    name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether API key / model is ready."""

    @abstractmethod
    async def transcribe(self, audio_bytes: bytes, language: str = "en-IN") -> STTResult:
        """Transcribe 16 kHz audio or encoded clip."""
