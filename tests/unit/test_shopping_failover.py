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


@pytest.mark.asyncio
async def test_full_planner_failover_after_old_deadline(monkeypatch):
    from core.agent_harness import plan_turn_with_llm
    from gateway.interface import LLMResponse, LLMToolCall

    for attr in ("gemini_api_key", "openrouter_api_key", "groq_api_key"):
        monkeypatch.setattr(get_settings(), attr, "synthetic")
    advice_router.cache_clear()
    router = advice_router(guidance_key())
    calls = []

    async def slow(req):
        calls.append("gemini")
        await asyncio.sleep(10)
        pytest.fail("primary timeout did not fire")

    async def limited(req):
        calls.append("openrouter")
        await asyncio.sleep(0.9)
        raise ProviderRateLimitError("openrouter", 402, "billing")

    async def backup(req):
        calls.append("groq")
        return LLMResponse(
            content="",
            provider="groq",
            model="fixture",
            tool_calls=[
                LLMToolCall(
                    id="1",
                    name="plan_shopping_action",
                    arguments={
                        "action": "compare_shortlist",
                        "item_index": 0,
                        "product_query": "",
                        "reason": "compare",
                    },
                )
            ],
        )

    for provider, fn in zip(router.providers, [slow, limited, backup], strict=True):
        monkeypatch.setattr(provider, "complete", fn)
    try:
        for _ in range(2):
            plan = await plan_turn_with_llm(
                "which bag should I get", {"shortlisted_ids": [101, 102]}, None, "unit"
            )
            assert plan.kind == "compare"
        assert calls == ["gemini", "openrouter", "groq", "groq"]
    finally:
        advice_router.cache_clear()


@pytest.mark.parametrize("daily", [True, False])
def test_gemini_quota_cooldown(daily):
    import time

    import httpx

    from gateway.providers.gemini import GeminiProvider
    from gateway.router import ModelGatewayRouter

    provider = GeminiProvider()
    router = ModelGatewayRouter([provider])
    limit = "GenerateRequestsPerDayPerProject" if daily else "GenerateRequestsPerMinute"
    reply = httpx.Response(
        429,
        json={"error": {"details": [{"violations": [{"quotaId": limit}]}, {"retryDelay": "120s"}]}},
    )
    with pytest.raises(ProviderRateLimitError) as exc:
        provider._check(reply)
    router._pause("gemini", exc.value)
    assert router._is_circuit_open("gemini")
    if daily:
        assert "gemini" not in router.state.cooldown
        router.state.day = "2000-01-01"
    else:
        assert router.state.cooldown["gemini"] > time.monotonic() + 115
        router.state.cooldown["gemini"] = 0
    assert not router._is_circuit_open("gemini")
