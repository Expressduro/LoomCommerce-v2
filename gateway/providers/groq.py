"""Groq OpenAI-compatible provider adapter with rate-limit header awareness."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from core.config import get_settings
from gateway.interface import LLMChunk, LLMProvider, LLMRequest, LLMResponse, LLMToolCall


class ProviderRateLimitError(RuntimeError):
    def __init__(self, provider: str, status_code: int, message: str) -> None:
        super().__init__(f"{provider} HTTP {status_code}: {message}")
        self.provider = provider
        self.status_code = status_code
        self.daily_limit = False
        self.retry_seconds = 0.0


def _to_openai_messages(request: LLMRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for msg in request.messages:
        item: dict[str, Any] = {"role": msg.role, "content": msg.content}
        if msg.name:
            item["name"] = msg.name
        if msg.tool_call_id:
            item["tool_call_id"] = msg.tool_call_id
        if msg.tool_calls:
            item["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                }
                for tc in msg.tool_calls
            ]
        out.append(item)
    return out


class GroqProvider(LLMProvider):
    name = "groq"
    BASE_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self) -> None:
        self.settings = get_settings()
        self.default_model = self.settings.groq_model_live

    def is_configured(self) -> bool:
        return bool(self.settings.groq_api_key.strip())

    def _pick_model(self, request: LLMRequest, model: str | None) -> str:
        if model:
            return model
        if request.task_class == "triage":
            return self.settings.groq_model_fast
        return self.settings.groq_model_live

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResponse:
        chosen = self._pick_model(request, model)
        payload: dict[str, Any] = {
            "model": chosen,
            "messages": _to_openai_messages(request),
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.tools:
            payload["tools"] = request.tools
            has_tool_results = any(m.role == "tool" for m in request.messages)
            payload["tool_choice"] = "none" if has_tool_results else "auto"
        if chosen.startswith("openai/gpt-oss-"):
            payload["reasoning_effort"] = "low"

        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                self.BASE_URL,
                headers={"Authorization": f"Bearer {self.settings.groq_api_key}"},
                json=payload,
            )
        if resp.status_code in (402, 429) or resp.status_code >= 500:
            raise ProviderRateLimitError(self.name, resp.status_code, resp.text[:240])
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]["message"]
        tcs = []
        for raw_tc in choice.get("tool_calls") or []:
            fn = raw_tc.get("function", {})
            args = fn.get("arguments", "{}")
            parsed = json.loads(args) if isinstance(args, str) else args
            tcs.append(LLMToolCall(id=raw_tc.get("id", "tc_1"), name=fn["name"], arguments=parsed))
        usage = data.get("usage", {})
        rem = resp.headers.get("x-ratelimit-remaining-requests")
        return LLMResponse(
            content=choice.get("content") or "",
            tool_calls=tcs,
            provider=self.name,
            model=chosen,
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
            cost_usd=0.0,
            rate_limit_remaining=int(rem) if rem and rem.isdigit() else None,
        )

    async def stream(
        self, request: LLMRequest, model: str | None = None
    ) -> AsyncIterator[LLMChunk]:
        if not request.tools and request.metadata.get("stream_guide"):
            chosen = self._pick_model(request, model)
            payload = {
                "model": chosen,
                "messages": _to_openai_messages(request),
                "temperature": request.temperature,
                "max_tokens": request.max_tokens,
                "stream": True,
            }
            if chosen.startswith("openai/gpt-oss-"):
                payload["reasoning_effort"] = "low"
            async with httpx.AsyncClient(timeout=7) as client:
                async with client.stream(
                    "POST",
                    self.BASE_URL,
                    headers={"Authorization": f"Bearer {self.settings.groq_api_key}"},
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if body == "[DONE]":
                            return
                        event = json.loads(body)
                        for part in event.get("choices", []):
                            delta = part.get("delta", {})
                            if delta.get("tool_calls"):
                                raise ValueError("Unexpected guide action")
                            usage = (event.get("x_groq") or {}).get("usage") or {}
                            yield LLMChunk(
                                delta_text=delta.get("content") or "",
                                provider=self.name,
                                model=chosen,
                                tokens_in=usage.get("prompt_tokens", 0),
                                tokens_out=usage.get("completion_tokens", 0),
                                done=bool(part.get("finish_reason")),
                            )
            return
        resp = await self.complete(request, model=model)
        if resp.tool_calls:
            yield LLMChunk(
                tool_calls=resp.tool_calls,
                done=True,
                provider=resp.provider,
                model=resp.model,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
                cost_usd=resp.cost_usd,
            )
            return
        words = resp.content.split(" ")
        for idx, word in enumerate(words):
            suffix = " " if idx < len(words) - 1 else ""
            yield LLMChunk(
                delta_text=word + suffix,
                done=idx == len(words) - 1,
                provider=resp.provider,
                model=resp.model,
                tokens_in=resp.tokens_in if idx == len(words) - 1 else 0,
                tokens_out=resp.tokens_out if idx == len(words) - 1 else 0,
                cost_usd=resp.cost_usd if idx == len(words) - 1 else 0.0,
            )
