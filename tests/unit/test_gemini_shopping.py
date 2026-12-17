import json

import httpx
import pytest

from core.config import get_settings
from core.intent import classify_uncertain, decide
from gateway.interface import LLMRequest
from gateway.providers import advice


@pytest.mark.asyncio
async def test_isolated_gemini_memory_and_stream(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "shopping_gemini_key", "synthetic-gem")
    monkeypatch.setattr(cfg, "shopping_advice_key", "other")
    assert not cfg.gemini_api_key
    real = httpx.AsyncClient
    chunks = []

    class Events(httpx.AsyncByteStream):
        async def __aiter__(self):
            for part in [
                {"thought": True, "text": "Internal."},
                {"text": "Check fit."},
                {"text": " Check weight."},
            ]:
                if part["text"].startswith(" "):
                    assert len(chunks) == 1 and chunks[0].endswith("Check fit.")
                data = {
                    "candidates": [{"content": {"parts": [part]}}],
                    "usageMetadata": {"promptTokenCount": 25, "candidatesTokenCount": 8},
                }
                yield ("data: " + json.dumps(data) + "\n\n").encode()

    def respond(req):
        assert req.headers["x-goog-api-key"] == "synthetic-gem" and "synthetic" not in str(req.url)
        body = json.loads(req.content)
        if "tools" in body:
            assert body["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
            part = {
                "functionCall": {
                    "name": "classify_intent",
                    "args": {"intent": "product_search", "product": "bags"},
                }
            }
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})
        assert "streamGenerateContent" in str(req.url)
        assert "bags" in str(body) and "private" not in str(body)
        return httpx.Response(200, stream=Events())

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: real(transport=httpx.MockTransport(respond))
    )
    advice.advice_router.cache_clear()
    try:
        result = await classify_uncertain("bags under 2000", "unit")
        assert result.kind == "search" and "1999" in result.query
        question = "How do I choose one?"
        assert (await decide(question, {}, None, "unit")).kind == "clarify"
        state = {"last_search": "bags", "history": "private"}
        assert (await decide(question, state, None, "unit")).kind == "advice"
        reply = await advice.buying_advice(
            LLMRequest(messages=[], metadata=state), question, on_sentence=chunks.append
        )
        assert reply.provider == "gemini" and reply.tokens_in == 25
        assert reply.content == "".join(chunks) and "Internal" not in reply.content
    finally:
        advice.advice_router.cache_clear()


@pytest.mark.asyncio
async def test_gemini_outage_before_and_after_text(monkeypatch):
    from gateway.interface import LLMChunk
    from gateway.providers.groq import ProviderRateLimitError

    calls = []

    async def serve(self, request, model):
        calls.append(model)
        if model is None:
            if request.metadata.get("partial"):
                yield LLMChunk(delta_text="First.")
            raise ProviderRateLimitError("gemini", 503, "unavailable")
        yield LLMChunk(delta_text="Backup.", model=model)

    monkeypatch.setattr(advice.GeminiProvider, "stream", serve)
    provider = advice.ShoppingGemini()
    req = LLMRequest(messages=[])
    result = [c async for c in provider.stream(req)]
    assert calls == [None, provider.backup] and result[0].model == provider.backup
    req.metadata["partial"] = True
    with pytest.raises(ProviderRateLimitError):
        _ = [c async for c in provider.stream(req)]
    assert calls == [None, provider.backup, None]
