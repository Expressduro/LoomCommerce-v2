"""OpenRouter free model provider with GET /api/v1/key quota check."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from core.config import get_settings
from gateway.interface import LLMChunk, LLMProvider, LLMRequest, LLMResponse, LLMToolCall
from gateway.providers.groq import ProviderRateLimitError, _to_openai_messages


class OpenRouterProvider(LLMProvider):
    name = "openrouter"
    BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
    KEY_URL = "https://openrouter.ai/api/v1/key"

    def __init__(self) -> None:
        self.settings = get_settings()
        self.default_model = self.settings.openrouter_model

    def is_configured(self) -> bool:
        return bool(self.settings.openrouter_api_key.strip())

    async def fetch_key_limits(self) -> dict[str, Any]:
        if not self.is_configured():
            return {"configured": False}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                self.KEY_URL,
                headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
            )
        if resp.status_code >= 400:
            return {"configured": True, "error": resp.status_code}
        return resp.json().get("data", {})

    def _payload(self, request, model):
        chosen = model or self.default_model
        free = ["nvidia/nemotron-3.5-lightning:free", "google/gemma-4-31b-it:free"]
        models = list(dict.fromkeys(([chosen] if chosen.endswith(":free") else []) + free))
        payload: dict[str, Any] = {
            "models": models,
            "reasoning": {"enabled": False},
            "messages": _to_openai_messages(request),
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.tools:
            payload["tools"] = request.tools
            has_tool_results = any(m.role == "tool" for m in request.messages)
            payload["tool_choice"] = "none" if has_tool_results else "auto"

        return payload

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResponse:
        payload = self._payload(request, model)
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                self.BASE_URL,
                headers={
                    "Authorization": f"Bearer {self.settings.openrouter_api_key}",
                    "HTTP-Referer": self.settings.web_origin,
                    "X-Title": "LoomCommerce v2",
                },
                json=payload,
            )
        if resp.status_code in (402, 429) or resp.status_code >= 500:
            raise ProviderRateLimitError(self.name, resp.status_code, "OpenRouter unavailable")
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]["message"]
        tcs = []
        for raw_tc in choice.get("tool_calls") or []:
            fn = raw_tc.get("function", {})
            args = fn.get("arguments", "{}")
            parsed = json.loads(args) if isinstance(args, str) else args
            tcs.append(LLMToolCall(id=raw_tc.get("id", "or_tc"), name=fn["name"], arguments=parsed))
        usage = data.get("usage", {})
        return LLMResponse(
            content=choice.get("content") or "",
            tool_calls=tcs,
            provider=self.name,
            model=data.get("model") or payload["models"][0],
            tokens_in=int(usage.get("prompt_tokens", 0)),
            tokens_out=int(usage.get("completion_tokens", 0)),
            cost_usd=float(usage.get("cost", 0.0) or 0.0),
        )

    async def stream(
        self, request: LLMRequest, model: str | None = None
    ) -> AsyncIterator[LLMChunk]:
        if request.tools:
            resp = await self.complete(request, model)
            yield LLMChunk(
                delta_text=resp.content,
                tool_calls=resp.tool_calls,
                provider=self.name,
                model=resp.model,
                done=True,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
            )
            return
        payload = self._payload(request, model)
        payload["stream"] = True
        chosen = payload["models"][0]
        usage = {}
        async with (
            httpx.AsyncClient(timeout=15) as client,
            client.stream(
                "POST",
                self.BASE_URL,
                headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
                json=payload,
            ) as resp,
        ):
            if resp.status_code in (402, 429) or resp.status_code >= 500:
                raise ProviderRateLimitError(self.name, resp.status_code, "OpenRouter unavailable")
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data:"):
                    continue
                if line[5:].strip() == "[DONE]":
                    break
                data = json.loads(line[5:])
                if data.get("error"):
                    raise RuntimeError("OpenRouter stream error")
                usage = data.get("usage") or usage
                chosen = data.get("model") or chosen
                for choice in data.get("choices", []):
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield LLMChunk(delta_text=text, provider=self.name, model=chosen)
        yield LLMChunk(
            done=True,
            provider=self.name,
            model=chosen,
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
        )
