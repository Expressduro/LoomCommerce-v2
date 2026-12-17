import asyncio

import pytest

from core.config import get_settings
from gateway.interface import LLMChunk, LLMRequest
from gateway.providers.advice import advice_router, buying_advice, guidance_key
from gateway.providers.groq import ProviderRateLimitError


@pytest.mark.asyncio
@pytest.mark.parametrize("partial", [False, True])
async def test_outage_midstream_and_timeout(monkeypatch, partial):
    cfg = get_settings()
    for attr in ("shopping_gemini_key", "shopping_openrouter_key", "shopping_advice_key"):
        monkeypatch.setattr(cfg, attr, "synthetic")
    advice_router.cache_clear()
    router = advice_router(guidance_key())
    router.provider_timeout = 0.05
    calls = []
    req = LLMRequest(messages=[])
    ordered = router._ordered_providers(req)
    assert [p.name for p in ordered] == ["gemini", "openrouter", "groq"]
    assert all(m.endswith(":free") for m in ordered[1]._payload(req, None)["models"])

    async def primary(req):
        calls.append("gemini")
        if partial:
            yield LLMChunk(delta_text="Consider the fit.", provider="gemini")
        await asyncio.sleep(0.2)

    async def secondary(req):
        calls.append("openrouter")
        if req:
            raise ProviderRateLimitError("openrouter", 429, "limited")
        yield LLMChunk()

    async def last(req):
        calls.append("groq")
        yield LLMChunk(delta_text="Compare fabrics.", provider="groq", model="mock")

    for p, f in zip(ordered, [primary, secondary, last], strict=True):
        monkeypatch.setattr(p, "stream", f)
    output = []
    try:
        result = await buying_advice(req, "How do I choose jeans?", on_sentence=output.append)
        assert calls == (["gemini"] if partial else ["gemini", "openrouter", "groq"])
        assert result.content == "".join(output)
        assert result.provider == ("gemini" if partial else "groq")
        router.state.tripped.update(["gemini", "openrouter", "groq"])
        assert (
            await buying_advice(req, "How do I choose jeans?", on_sentence=output.append)
        ).provider == "local-fallback"
    finally:
        advice_router.cache_clear()
