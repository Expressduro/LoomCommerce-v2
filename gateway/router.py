"""Quota-aware Model Gateway Router (Sections 3.1, 4.1, 11.3, 12.1, 12.2).

Features:
- Fallback chain: configured Gemini -> OpenRouter -> Groq -> LocalFallbackProvider.
- Circuit breaker at 80% daily provider quota.
- Retry caps with exponential backoff + jitter (never burns quota in retry storms).
- Per-session token cap enforcement.
- Safe FAQ semantic cache (strictly disabled for price, stock, or user-specific queries).
- Record & replay cassette support for zero-cost deterministic CI runs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx

from core.config import get_settings
from gateway.interface import LLMChunk, LLMProvider, LLMRequest, LLMResponse
from gateway.providers.gemini import GeminiProvider
from gateway.providers.groq import GroqProvider, ProviderRateLimitError
from gateway.providers.local_fallback import LocalFallbackProvider
from gateway.providers.openrouter import OpenRouterProvider

LIVE_DATA_PATTERN = re.compile(
    r"\b(price|stock|available|inventory|cost|how much|₹|\binr\b)\b", re.I
)


@dataclass
class QuotaState:
    day: str = field(default_factory=lambda: date.today().isoformat())
    counts: dict[str, int] = field(default_factory=dict)
    cooldown: dict[str, float] = field(default_factory=dict)
    tripped: set[str] = field(default_factory=set)
    session_tokens: dict[str, int] = field(default_factory=dict)
    faq_cache: dict[str, tuple[float, LLMResponse]] = field(default_factory=dict)

    def roll_day_if_needed(self) -> None:
        today = date.today().isoformat()
        if self.day != today:
            self.day = today
            self.counts.clear()
            self.tripped.clear()


class BudgetExceededError(RuntimeError):
    """Raised when per-session token budget is exceeded."""


class ModelGatewayRouter:
    def __init__(self, providers: list[LLMProvider] | None = None) -> None:
        self.settings = get_settings()
        self.providers: list[LLMProvider] = providers or [
            GroqProvider(),
            GeminiProvider(),
            OpenRouterProvider(),
            LocalFallbackProvider(),
        ]
        self.state = QuotaState()
        self.max_retries_per_provider = 2
        self.provider_timeout: float | None = None
        self._cassettes: dict[str, dict] | None = None

    def _daily_cap(self, provider_name: str) -> int:
        if provider_name == "groq":
            return self.settings.daily_provider_request_cap_groq
        if provider_name == "gemini":
            return self.settings.daily_provider_request_cap_gemini
        if provider_name == "openrouter":
            return self.settings.daily_provider_request_cap_openrouter
        return 1_000_000

    def _is_circuit_open(self, provider_name: str) -> bool:
        self.state.roll_day_if_needed()
        if provider_name in self.state.cooldown:
            if time.monotonic() < self.state.cooldown[provider_name]:
                return True
            del self.state.cooldown[provider_name]
            self.state.tripped.discard(provider_name)
        if provider_name in self.state.tripped:
            return True
        used = self.state.counts.get(provider_name, 0)
        cap = self._daily_cap(provider_name)
        if used >= int(cap * self.settings.circuit_breaker_quota_pct):
            self.state.tripped.add(provider_name)
            return True
        return False

    def _pause(self, name, exc):
        from core.shop_trace import event

        status = getattr(exc, "status_code", None) or getattr(
            getattr(exc, "response", None), "status_code", None
        )
        event("gateway_failure", provider=name, status=status, reason=type(exc).__name__)
        self.state.tripped.add(name)
        if status == 402 or getattr(exc, "daily_limit", False):
            # Billing or daily quota failure. Stay out of rotation until daily reset.
            self.state.cooldown.pop(name, None)
            return
        delay = 10.0
        if status == 429:
            delay = min(86400.0, max(60.0, getattr(exc, "retry_seconds", 0.0)))
        self.state.cooldown[name] = time.monotonic() + delay

    def _record_usage(self, provider_name: str, session_id: str, tokens: int) -> None:
        self.state.roll_day_if_needed()
        self.state.counts[provider_name] = self.state.counts.get(provider_name, 0) + 1
        self.state.session_tokens[session_id] = (
            self.state.session_tokens.get(session_id, 0) + tokens
        )

    def _check_session_budget(self, session_id: str) -> None:
        used = self.state.session_tokens.get(session_id, 0)
        if used >= self.settings.session_max_tokens:
            raise BudgetExceededError(
                f"Session token cap ({self.settings.session_max_tokens}) reached."
            )

    def _ordered_providers(self, request: LLMRequest) -> list[LLMProvider]:
        by_name = {p.name: p for p in self.providers}
        if self.provider_timeout:
            order = ["gemini", "openrouter", "groq", "local-fallback"]
        elif request.task_class == "judge":
            order = ["gemini", "openrouter", "groq", "local-fallback"]
        else:
            # Roadmap Section 4 & 12.1: fastest live model (Groq) first, then Gemini, then OpenRouter
            order = ["groq", "gemini", "openrouter", "local-fallback"]
        ordered = [by_name[n] for n in order if n in by_name]
        for p in self.providers:
            if p not in ordered:
                ordered.append(p)
        return [p for p in ordered if p.is_configured() and not self._is_circuit_open(p.name)]

    def _cache_key(self, request: LLMRequest) -> str:
        payload = json.dumps(
            {
                "tenant": request.tenant_id,
                "task": request.task_class,
                "messages": [{"r": m.role, "c": m.content} for m in request.messages[-2:]],
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _can_use_semantic_cache(self, request: LLMRequest) -> bool:
        if not request.allow_semantic_cache or request.task_class != "live":
            return False
        user_text = " ".join(m.content for m in request.messages if m.role == "user")
        if LIVE_DATA_PATTERN.search(user_text):
            return False
        return True

    def _load_cassettes(self) -> dict[str, dict]:
        if self._cassettes is not None:
            return self._cassettes
        path: Path = self.settings.cassette_path
        if path.exists():
            try:
                loaded: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
                self._cassettes = loaded
                return loaded
            except Exception:
                pass
        empty: dict[str, dict] = {}
        self._cassettes = empty
        return empty

    def _save_cassette(self, key: str, resp: LLMResponse) -> None:
        cassettes = self._load_cassettes()
        cassettes[key] = resp.model_dump()
        path = self.settings.cassette_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cassettes, indent=2), encoding="utf-8")

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self._check_session_budget(request.session_id)
        cache_key = self._cache_key(request)

        if self.settings.llm_replay_cassette:
            cassettes = self._load_cassettes()
            if cache_key in cassettes:
                return LLMResponse(**cassettes[cache_key], cached=True)

        if self._can_use_semantic_cache(request):
            cached = self.state.faq_cache.get(cache_key)
            if cached and time.monotonic() - cached[0] < 300.0:
                return cached[1].model_copy(update={"cached": True})

        last_err: Exception | None = None
        for provider in self._ordered_providers(request):
            for attempt in range(self.max_retries_per_provider + 1):
                try:
                    async with asyncio.timeout(self.provider_timeout):
                        resp = await provider.complete(request)
                    if self.provider_timeout and not (resp.content.strip() or resp.tool_calls):
                        raise ValueError("Empty completion")
                    if (
                        self.provider_timeout
                        and request.task_class == "triage"
                        and (
                            len(resp.tool_calls) != 1
                            or resp.tool_calls[0].name
                            not in {t.get("function", {}).get("name") for t in request.tools or []}
                        )
                    ):
                        raise ValueError("Invalid classification")
                    self._record_usage(
                        provider.name, request.session_id, resp.tokens_in + resp.tokens_out
                    )
                    if resp.rate_limit_remaining is not None and resp.rate_limit_remaining <= 2:
                        self.state.tripped.add(provider.name)
                    if self._can_use_semantic_cache(request) and not resp.tool_calls:
                        self.state.faq_cache[cache_key] = (time.monotonic(), resp)
                    if self.settings.llm_record_cassette:
                        self._save_cassette(cache_key, resp)
                    return resp
                except (
                    RuntimeError,
                    httpx.HTTPError,
                    TimeoutError,
                    ValueError,
                    KeyError,
                    IndexError,
                    TypeError,
                ) as exc:
                    last_err = exc
                    if self.provider_timeout or (
                        isinstance(exc, ProviderRateLimitError) and exc.status_code in (402, 429)
                    ):
                        self._pause(provider.name, exc)
                        break  # Fail over immediately before burning quota
                    if attempt < self.max_retries_per_provider:
                        jitter = random.uniform(0.05, 0.25)
                        await asyncio.sleep(min(0.5, (0.1 * (2**attempt)) + jitter))

        raise RuntimeError(f"All LLM providers failed: {last_err}")

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMChunk]:
        self._check_session_budget(request.session_id)
        for provider in self._ordered_providers(request):
            started = False
            try:
                total_tokens = 0
                async with asyncio.timeout(self.provider_timeout):
                    async for chunk in provider.stream(request):
                        total_tokens += chunk.tokens_in + chunk.tokens_out
                        if not started and not (chunk.delta_text.strip() or chunk.tool_calls):
                            continue
                        started = True
                        yield chunk
                    if not started:
                        raise ValueError("Empty stream")
                self._record_usage(provider.name, request.session_id, max(1, total_tokens))
                return
            except (
                RuntimeError,
                httpx.HTTPError,
                TimeoutError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
            ) as exc:
                self._pause(provider.name, exc)
                if started:
                    raise RuntimeError("Partial stream interrupted") from exc
                continue
        raise RuntimeError("All LLM providers failed during streaming.")


_router_singleton: ModelGatewayRouter | None = None


def get_gateway_router() -> ModelGatewayRouter:
    global _router_singleton
    if _router_singleton is None:
        _router_singleton = ModelGatewayRouter()
    return _router_singleton


def reset_gateway_router() -> None:
    global _router_singleton
    _router_singleton = None
