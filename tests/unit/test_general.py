import time
from unittest.mock import AsyncMock

import pytest

from core.config import get_settings
from gateway.interface import LLMMessage, LLMRequest, LLMResponse
from gateway.providers import advice
from gateway.providers.local_fallback import LocalFallbackProvider
from providers.catalog.interface import ProductSearchFilters
from providers.catalog.retailer import RetailerCatalog


def request(text):
    return LLMRequest(messages=[LLMMessage(role="user", content=text)])


@pytest.mark.asyncio
async def test_new_department_and_followup(monkeypatch):
    shop = RetailerCatalog()
    shop.expiry = time.monotonic() + 60
    monkeypatch.setattr(shop, "_discover", AsyncMock())
    for i, title, kind in [
        (1, "Speckled Stoneware", "Planters"),
        (2, "Laptop Backpack", "Backpacks"),
        (3, "Lint Remover", "Appliances"),
        (4, "Test Stand", "Laptop Stand"),
        (5, "The Phone Swap", "Books"),
    ]:
        shop._add(
            {"name": "Studio", "host": "studio.example"},
            {
                "title": title,
                "handle": "example-" + str(i),
                "product_type": kind,
                "tags": ["clothes"],
                "images": [{"src": "https://cdn.shopify.com/test.jpg"}],
                "options": [{"name": "Finish", "position": 1}],
                "variants": [{"id": i, "available": True, "price": "459.50", "option1": "Matte"}],
            },
        )

    async def search(text):
        return await shop.search("test", text, ProductSearchFilters())

    hits = await search("Show matte planters between ₹400 and ₹1k")
    assert len(hits) == 1 and hits[0].price_inr == 459.50 and hits[0].variant == "Matte"
    await search("my email is synthetic@example.org")
    shop._discover.assert_not_called()
    assert not await search("phones")
    assert not await search("laptops")
    assert not await search("clothes")
    assert await search("laptop backpacks")
    req = request("only under ₹450")
    req.metadata["last_search"] = "planters"
    call = (await LocalFallbackProvider().complete(req)).tool_calls[0]
    assert call.name == "search_products" and "planters" in call.arguments["query"]
    assert not await search(call.arguments["query"])
    shop._discover.assert_awaited_with("planters")


@pytest.mark.asyncio
async def test_isolated_guidance_and_policy_priority(monkeypatch):
    monkeypatch.setattr(get_settings(), "shopping_advice_key", "test")
    service = AsyncMock()
    monkeypatch.setattr(advice, "advice_router", lambda _: service)
    service.complete.return_value = LLMResponse(
        content="Compare capacity and carrying weight.", provider="test", model="test"
    )
    agent = LocalFallbackProvider()
    req = request("How do I choose a backpack?")
    req.metadata = {"selected_product_id": 14}
    req.messages.insert(0, LLMMessage(role="assistant", content="private previous conversation"))
    assert "carrying weight" in (await agent.complete(req)).content
    forwarded = service.complete.await_args.args[0]
    assert (
        not forwarded.tools and not forwarded.metadata and "private previous" not in str(forwarded)
    )
    service.complete.return_value.content = "Available for ₹500 at https://invalid.example"
    assert "₹" not in (await agent.complete(req)).content
    assert (await agent.complete(request("How do I exchange this?"))).tool_calls[
        0
    ].name == "check_policy"
    assert (await agent.complete(request("premium fitness gear"))).tool_calls[
        0
    ].name == "search_products"
    assert service.complete.await_count == 2
