import pytest

from core.config import get_settings
from core.intent import decide, planned_calls
from gateway.interface import LLMChunk, LLMRequest
from gateway.providers import advice
from providers.catalog.query import parse


@pytest.mark.asyncio
async def test_search_state_changes_subject_and_constraints():
    state = {
        "last_search": "military shoes",
        "last_query": "military shoes size 8",
        "shortlisted_ids": [11, 12],
    }
    d = await decide("get some premium one under 10k", state, 12, "a")
    assert d.more  # premium refinements must exclude already displayed items
    assert parse(d.query) == ("premium military shoes", None, 9999, "8")
    assert (
        d.premium and planned_calls(d, "", 12, [])[0].arguments["filters"]["max_price_inr"] == 9999
    )
    assert (await decide("get some premium one under 10k", {}, None, "b")).kind == "clarify"
    assert (await decide("buy the same thing", state, 11, "a")).kind == "checkout"
    assert (await decide("buy the same thing", state, None, "a")).kind == "order"
    state.update(
        last_search="premium military shoes",
        last_query=d.query,
        search_max=9999,
        premium=True,
        search_history=["military shoes"],
    )
    assert parse((await decide("size 9", state, 12, "a")).query) == (
        "premium military shoes",
        None,
        9999,
        "9",
    )
    assert (await decide("go back to previous results", state, 12, "a")).query == "military shoes"
    assert parse((await decide("show books under 500", state, 12, "a")).query) == (
        "books",
        None,
        499,
        "",
    )
    assert (await decide("what was my budget?", state, None, "a")).kind == "recall"


@pytest.mark.asyncio
async def test_guide_stream_does_not_release_split_price_or_contacts(monkeypatch):
    monkeypatch.setattr(get_settings(), "shopping_advice_key", "synthetic")
    chunks = []

    class Guide:
        async def stream(self, request):
            assert not request.tools
            yield LLMChunk(delta_text="Compare the soles.")
            assert chunks == ["Buying guide · Compare the soles."]
            yield LLMChunk(delta_text=" The pri")
            yield LLMChunk(delta_text="ce is ₹500.")

    monkeypatch.setattr(advice, "advice_router", lambda _: Guide())
    reply = await advice.buying_advice(
        LLMRequest(messages=[]), "How do I choose shoes?", on_sentence=chunks.append
    )
    assert reply.content == "".join(chunks) == "Buying guide · Compare the soles."


@pytest.mark.asyncio
async def test_groq_reads_incremental_events(monkeypatch):
    import json

    import httpx

    from gateway.providers.groq import GroqProvider

    provider = GroqProvider()
    real = httpx.AsyncClient
    returned = []

    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            for part in ["Inspect seams.", " Check the lining."]:
                if part.startswith(" "):
                    assert returned == ["Inspect seams."]
                yield (
                    "data: " + json.dumps({"choices": [{"delta": {"content": part}}]}) + "\n\n"
                ).encode()
            yield b"data: [DONE]\n\n"

    def mock(request):
        assert json.loads(request.content)["stream"]
        return httpx.Response(200, stream=Chunks())

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(mock), **kw)
    )
    async for chunk in provider.stream(LLMRequest(messages=[], metadata={"stream_guide": True})):
        returned.append(chunk.delta_text)
    assert "".join(returned) == "Inspect seams. Check the lining."


@pytest.mark.asyncio
async def test_empty_premium_discovery_retries_with_budget():
    import json

    import httpx

    from providers.catalog.discovery import discover

    queries = []

    def respond(req):
        body = json.loads(req.content)
        if "query" in body:
            queries.append(body["query"])
            data = {"web": [] if len(queries) == 1 else [{"url": "https://example.org/desk"}]}
        else:
            products = [
                {
                    "@type": "Product",
                    "name": name,
                    "offers": {"price": price, "priceCurrency": "INR"},
                }
                for name, price in [("Bamboo Desk", 4800), ("Glass Desk", 5000)]
            ]
            data = {
                "rawHtml": '<script type="application/ld+json">'
                + json.dumps(products)
                + "</script>"
            }
        return httpx.Response(200, json={"data": data})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await discover(
            client, {}, "premium desk under 5000", "premium desk", 0, 4999, "", None, 5, None
        )
    assert len(queries) == 2 and "desk under 5000" in queries[1]
    assert [item.name for item in result] == ["Bamboo Desk"]


@pytest.mark.asyncio
async def test_reasoning_never_streams_as_advice(monkeypatch):
    monkeypatch.setattr(get_settings(), "shopping_advice_key", "synthetic")
    chunks = []

    class UntrustedGuide:
        async def stream(self, request):
            for part in ["We need to res", "pond properly. ", "User wants to order shoes."]:
                yield LLMChunk(delta_text=part)

    monkeypatch.setattr(advice, "advice_router", lambda _: UntrustedGuide())
    reply = await advice.buying_advice(
        LLMRequest(messages=[]), "How do I choose shoes?", on_sentence=chunks.append
    )
    assert not chunks and reply.provider == "local-fallback"
    assert "respond properly" not in reply.content


def test_unreported_inability_after_successful_lookup():
    from core.gap_detector import detect_inline_gaps

    signals = detect_inline_gaps(
        user_text="What is its construction?",
        channel="chat",
        asr_confidence=None,
        best_retrieval_score=0,
        tool_results=[{"tool": "get_product", "status": "ok"}],
        reported_gap=None,
        grounding_failed=False,
        grounding_reason="",
        previous_customer_questions=[],
        previous_assistant_was_fallback=False,
        assistant_reply="I do not have that information yet.",
        intent="item",
    )
    assert [s.cause_hint for s in signals] == ["KNOWLEDGE_MISSING"]
