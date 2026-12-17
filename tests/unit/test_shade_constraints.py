import json
from unittest.mock import AsyncMock

import pytest

from core.intent import decide, planned_calls
from providers.catalog.query import parse
from providers.catalog.web_products import extract


@pytest.mark.asyncio
async def test_direct_and_refinement(monkeypatch):
    classify = AsyncMock(side_effect=AssertionError("unnecessary LLM call"))
    monkeypatch.setattr("core.intent.classify_uncertain", classify)
    state = {}
    for q, shade in [
        ("i want to get a t-shirt under 2k red colour", "red"),
        ("i need red colur one", "red"),
        ("make it blue", "blue"),
    ]:
        result = await decide(q, state, None, "test")
        assert result.kind == "search"
        call = planned_calls(result, q, None, [])[0]
        assert call.arguments["filters"]["colour"] == shade
        assert call.arguments["filters"]["max_price_inr"] == 1999
        subject, _, price, _ = parse(call.arguments["query"])
        assert subject == shade + " t-shirt"
        state.update(last_query=result.query, last_search=subject, search_max=price)
    assert (await decide("red colour one", {}, None, "test")).kind == "clarify"
    pending = await decide("show red or blue bags under 3k", {}, None, "test")
    assert pending.kind == "clarify"
    assert parse(
        (await decide("blue", {"pending_subject": pending.query}, None, "test")).query
    ) == ("blue bags", None, 2999, "")


def test_evidence():
    def row(title, colour, price=800):
        data = {
            "@type": "Product",
            "name": title,
            "color": colour,
            "offers": {"priceCurrency": "INR", "price": price},
        }
        return {
            "url": "https://example.org/red-t-shirts",
            "rawHtml": '<script type="application/ld+json">' + json.dumps(data) + "</script>",
        }

    rows = [
        row("Classic black T-Shirt", ""),
        row("Unknown T-Shirt", ""),
        row("Red and black T-Shirt", ""),
        row("Red T-shirt", "Blue"),
        row("Red T-shirt", "Red", 2000),
        row("Red T-Shirt", ""),
        row("Plain T-Shirt", "Red"),
    ]
    hits = extract(rows, "red t-shirt", 0, 1999, 5)
    assert [p.name for p in hits] == ["Red T-Shirt", "Plain T-Shirt"]
    assert all(p.colour == "Red" for p in hits)


@pytest.mark.asyncio
async def test_filter_action_preserves_product_and_filters():
    q = "so can u sort out the black colour and get it for me ?"
    state = {
        "last_search": "shoe",
        "last_query": "shoe under 3000",
        "search_max": 2999,
        "shortlisted_ids": [1, 2],
    }
    for message in [
        q,
        "please filter these down to black ones",
        "only black from those shown",
        "black please",
    ]:
        result = await decide(message, state, None, "abc")
        assert result.kind == "search" and parse(result.query) == ("black shoe", None, 2999, ""), (
            result
        )
    assert (await decide(q, {}, None, "new")).kind == "clarify"
    broken = {
        "last_search": "black so out",
        "last_query": "black so out",
        "search_history": ["shoe under 3000"],
    }
    assert parse((await decide(q, broken, None, "x")).query) == ("black shoe", None, 2999, "")
    assert parse((await decide("show me black bags under 4k", state, None, "x")).query) == (
        "black bags",
        None,
        3999,
        "",
    )
    assert parse((await decide("filter these to black below 2k", state, None, "x")).query) == (
        "black shoe",
        None,
        1999,
        "",
    )
    assert (await decide("buy the black one and make a payment", state, 1, "x")).kind == "payment"


@pytest.mark.asyncio
async def test_colour_filter_uses_verified_cards_only(monkeypatch):
    from core.tools import ToolExecutor
    from providers.catalog.firecrawl_adapter import FirecrawlAdapter
    from providers.catalog.interface import ProductItem

    adapter = FirecrawlAdapter(None)

    def card(i, title, shade, price):
        return ProductItem(
            id=i,
            name=title,
            colour=shade,
            price_inr=price,
            sku=str(i),
            category="shoe",
            seller="example.org",
            brand="",
            sizes_uk=[],
            stock=None,
            web_source=True,
            image_url="",
            purchase_url="https://example.org/item",
        )

    cards = {
        1: card(1, "Running shoe", "Black", 2800),
        2: card(2, "Blue shoe", "Black", 950),
        3: card(3, "Shoe", "", 400),
        4: card(4, "Black shoe", "Black", 3000),
    }
    adapter.get_product = AsyncMock(side_effect=lambda tenant, pid: cards.get(pid))
    adapter.search = AsyncMock(return_value=[])
    monkeypatch.setattr("core.tools.catalog_for", lambda db: adapter)
    context = {
        "last_search": "shoe",
        "last_query": "shoe under 3000",
        "shortlisted_ids": [1, 2, 3, 4, 5],
    }
    executor = ToolExecutor(None, "store", 1, 2, shortlist_context=context)
    args = {"query": "black shoe up to 2999", "filters": {"colour": "black", "max_price_inr": 2999}}
    result = await executor.execute("search_products", args)
    assert [p.id for p in result.products] == [1] and result.result["from_shortlist"]
    adapter.search.assert_not_awaited()
    cards.pop(1)
    assert (await executor.execute("search_products", args)).status == "empty"
    adapter.search.assert_awaited_once()
