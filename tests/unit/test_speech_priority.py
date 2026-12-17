from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from apps.voice_worker import worker
from core.config import get_settings
from providers.stt.adapters import get_stt_chain
from providers.stt.interface import STTResult


def test_prefer_configured_cloud(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "deepgram_api_key", "fixture")
    monkeypatch.setattr(cfg, "speech_groq_key", "fixture")
    assert [p.name for p in get_stt_chain()][:2] == ["deepgram", "groq-whisper"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first", [STTResult("", 0, "empty", 1), STTResult("wrong", 0.4, "low", 1), TimeoutError()]
)
async def test_second_opinion(first, monkeypatch):
    async def primary(*args, **kwargs):
        if isinstance(first, Exception):
            raise first
        return first

    secondary = AsyncMock(return_value=STTResult("T-shirts under 2000", 0.96, "second", 3))
    monkeypatch.setattr(
        worker,
        "get_stt_chain",
        lambda: [SimpleNamespace(transcribe=primary), SimpleNamespace(transcribe=secondary)],
    )
    out = SimpleNamespace(
        reply="Here are your shirts.",
        retrieval_ms=1,
        ttft_ms=2,
        turn_id=1,
        conversation_id=1,
        knowledge_ids_used=[],
        products=[],
        is_fallback=False,
        gaps_detected=[],
        provider="fixture",
        model="fixture",
        tool_calls=[{"tool": "search_products"}],
    )
    run = AsyncMock(return_value=out)
    monkeypatch.setattr(worker, "AgentOrchestrator", lambda: SimpleNamespace(run_turn=run))
    monkeypatch.setattr(
        worker, "get_tts_chain", lambda: pytest.fail("Muted requests must skip TTS")
    )
    result = await worker.process_voice_utterance(
        None,
        tenant_id="demo-store",
        user_id=1,
        conversation_id=1,
        audio_bytes=b"fixture",
        speak_reply=False,
    )
    assert result.stt_provider == "second" and result.tts_provider == "muted"
    assert run.await_args.kwargs["user_text"] == "T-shirts under 2000"
    assert result.turn_payload["searched"]


@pytest.mark.asyncio
async def test_apparel_sizes():
    import time

    from providers.catalog.interface import ProductSearchFilters
    from providers.catalog.retailer import RetailerCatalog, parse_product

    shop = RetailerCatalog()
    item = dict(
        handle="sample-tee",
        title="Red Polo T-Shirt",
        options=[dict(name="Color", position=1), dict(name="Size", position=2)],
        images=[dict(src="https://cdn.shopify.com/item.jpg")],
        variants=[
            dict(id=i, sku=str(i), available=True, option1="Red", option2=size, price=price)
            for i, size, price in [(1, "M", 1500), (2, "L", 2100)]
        ],
    )
    shop.rows = {p.id: p for p in parse_product(item, True)}
    shop.expiry = time.monotonic() + 30
    matches = await shop.search(
        "test", "Can you get me t-shirts under 2000 ?", ProductSearchFilters(max_price_inr=1999)
    )
    assert len(matches) == 1 and matches[0].apparel_sizes == ["M"]
    assert not await shop.search(
        "test", "T-shirts size L", ProductSearchFilters(max_price_inr=1999)
    )
