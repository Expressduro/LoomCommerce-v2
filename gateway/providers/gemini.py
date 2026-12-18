"""Google AI Studio (Gemini) provider adapter."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from core.config import get_settings
from gateway.interface import LLMChunk, LLMProvider, LLMRequest, LLMResponse, LLMToolCall
from gateway.providers.groq import ProviderRateLimitError


def _inline_gemini_schema(
    schema: dict[str, Any], defs: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Convert Pydantic JSON Schema ($defs/$ref/anyOf) into Gemini OpenAPI-subset schema."""
    defs_map: dict[str, Any] = schema.get("$defs", {}) if defs is None else defs
    if "$ref" in schema:
        ref_name = schema["$ref"].rsplit("/", 1)[-1]
        return _inline_gemini_schema(defs_map.get(ref_name, {"type": "object"}), defs_map)
    if "anyOf" in schema:
        non_null = [s for s in schema["anyOf"] if s.get("type") != "null"]
        return _inline_gemini_schema(non_null[0] if non_null else {"type": "string"}, defs_map)

    cleaned: dict[str, Any] = {}
    if "type" in schema:
        cleaned["type"] = schema["type"]
    if "description" in schema:
        cleaned["description"] = schema["description"]
    if "enum" in schema:
        cleaned["enum"] = schema["enum"]
    if "properties" in schema:
        cleaned["properties"] = {
            k: _inline_gemini_schema(v, defs_map) for k, v in schema["properties"].items()
        }
    if "required" in schema:
        cleaned["required"] = schema["required"]
    if "items" in schema:
        cleaned["items"] = _inline_gemini_schema(schema["items"], defs_map)
    return cleaned or {"type": "object"}


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self) -> None:
        self.settings = get_settings()
        self.default_model = self.settings.gemini_model

    def is_configured(self) -> bool:
        return bool(self.settings.gemini_api_key.strip())

    def _pick_model(self, request: LLMRequest, model: str | None) -> str:
        if model:
            return model
        if request.task_class == "judge":
            return self.settings.gemini_model_judge
        return self.settings.gemini_model

    def _payload(self, request, chosen):
        system_parts = [m.content for m in request.messages if m.role == "system"]
        contents = [
            {
                "role": "model" if m.role == "assistant" else "user",
                "parts": [{"text": m.content}],
            }
            for m in request.messages
            if m.role != "system"
        ]
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": request.max_tokens,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        has_tool_results = any(m.role == "tool" for m in request.messages)
        if request.tools and not has_tool_results:
            decls = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "parameters": _inline_gemini_schema(
                        t["function"].get("parameters", {"type": "object"})
                    ),
                }
                for t in request.tools
                if "function" in t
            ]
            if decls:
                payload["tools"] = [{"functionDeclarations": decls}]

                if [d["name"] for d in decls] in (["classify_intent"], ["plan_shopping_action"]):
                    payload["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        if chosen.startswith("gemini-3") and "flash" in chosen:
            payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "minimal"}
        return payload

    def _check(self, resp):
        if resp.status_code in (402, 429) or resp.status_code >= 500:
            error = ProviderRateLimitError(
                self.name, resp.status_code, "Gemini request unavailable"
            )
            if resp.status_code == 429:
                # Keep only machine-readable limits. Never retain provider error bodies.
                try:
                    error.retry_seconds = float(resp.headers.get("Retry-After", "0"))
                except ValueError:
                    pass
                try:
                    details = resp.json().get("error", {}).get("details", [])
                    for detail in details:
                        if any(
                            "perday" in str(v.get("quotaId", "")).lower()
                            for v in detail.get("violations", [])
                        ):
                            error.daily_limit = True
                        delay = str(detail.get("retryDelay", "0s")).removesuffix("s")
                        error.retry_seconds = max(error.retry_seconds, float(delay))
                except (ValueError, TypeError, AttributeError, httpx.ResponseNotRead):
                    pass
            raise error
        resp.raise_for_status()

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResponse:
        chosen = self._pick_model(request, model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen}:generateContent"
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": self.settings.gemini_api_key},
                json=self._payload(request, chosen),
            )
        self._check(resp)
        data = resp.json()
        cand = (data.get("candidates") or [{}])[0]
        parts = cand.get("content", {}).get("parts", [])
        text_out = []
        tcs: list[LLMToolCall] = []
        for idx, part in enumerate(parts):
            if "text" in part and not part.get("thought"):
                text_out.append(part["text"])
            if "functionCall" in part:
                fc = part["functionCall"]
                tcs.append(
                    LLMToolCall(
                        id=f"gem_tc_{idx}",
                        name=fc["name"],
                        arguments=fc.get("args", {})
                        if isinstance(fc.get("args"), dict)
                        else json.loads(fc.get("args", "{}")),
                    )
                )
        usage = data.get("usageMetadata", {})
        return LLMResponse(
            content="\n".join(text_out).strip(),
            tool_calls=tcs,
            provider=self.name,
            model=chosen,
            tokens_in=int(usage.get("promptTokenCount", 0)),
            tokens_out=int(usage.get("candidatesTokenCount", 0)),
            cost_usd=0.0,
        )

    async def stream(
        self, request: LLMRequest, model: str | None = None
    ) -> AsyncIterator[LLMChunk]:
        if request.tools:
            resp = await self.complete(request, model=model)
            yield LLMChunk(
                delta_text=resp.content,
                tool_calls=resp.tool_calls,
                done=True,
                provider=self.name,
                model=resp.model,
                tokens_in=resp.tokens_in,
                tokens_out=resp.tokens_out,
            )
            return
        chosen = self._pick_model(request, model)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen}:streamGenerateContent?alt=sse"
        usage = {}
        async with (
            httpx.AsyncClient(timeout=25.0) as client,
            client.stream(
                "POST",
                url,
                headers={"x-goog-api-key": self.settings.gemini_api_key},
                json=self._payload(request, chosen),
            ) as resp,
        ):
            if resp.status_code == 429:
                await resp.aread()
            self._check(resp)
            async for line in resp.aiter_lines():
                if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
                    continue
                data = json.loads(line[5:])
                if "error" in data:
                    raise RuntimeError("Gemini stream interrupted")
                usage.update(data.get("usageMetadata", {}))
                candidate = (data.get("candidates") or [{}])[0]
                for part in candidate.get("content", {}).get("parts", []):
                    if part.get("text") and not part.get("thought"):
                        yield LLMChunk(delta_text=part["text"], provider=self.name, model=chosen)
        yield LLMChunk(
            done=True,
            provider=self.name,
            model=chosen,
            tokens_in=usage.get("promptTokenCount", 0),
            tokens_out=usage.get("candidatesTokenCount", 0),
        )
