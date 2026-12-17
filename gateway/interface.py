"""Model Gateway interfaces and request/response contracts (Section 3.1 & 12.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel, Field

TaskClass = Literal["live", "triage", "extract", "judge"]


class LLMToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: list[LLMToolCall] = Field(default_factory=list)


class LLMRequest(BaseModel):
    task_class: TaskClass = "live"
    messages: list[LLMMessage]
    tools: list[dict[str, Any]] = Field(default_factory=list)
    temperature: float = 0.0
    max_tokens: int = 450
    session_id: str = "default"
    tenant_id: str = "demo-store"
    channel: str = "chat"
    allow_semantic_cache: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class LLMChunk(BaseModel):
    delta_text: str = ""
    tool_calls: list[LLMToolCall] = Field(default_factory=list)
    done: bool = False
    provider: str = ""
    model: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


class LLMResponse(BaseModel):
    content: str
    tool_calls: list[LLMToolCall] = Field(default_factory=list)
    provider: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    cached: bool = False
    rate_limit_remaining: int | None = None


class LLMProvider(ABC):
    name: str
    default_model: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Whether credentials are configured."""

    @abstractmethod
    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResponse:
        """Execute a single chat completion."""

    @abstractmethod
    def stream(self, request: LLMRequest, model: str | None = None) -> AsyncIterator[LLMChunk]:
        """Stream completion chunks."""
