from unittest.mock import AsyncMock

import httpx
import pytest

from core.config import get_settings
from providers.catalog.firecrawl_adapter import FirecrawlAdapter, SearchError
from providers.catalog.interface import ProductSearchFilters
from providers.catalog.web_products import extract, public_url


@pytest.mark.asyncio
async def test_open_web_search(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "firecrawl_api_key", "synthetic")
    monkeypatch.setattr(cfg, "enable_firecrawl_catalog", True)
    fallback = AsyncMock()
    shop = FirecrawlAdapter(fallback)
    filters = ProductSearchFilters()
    page = '<article><a href="/test"><img src="/img" alt="Stone garden planter">Stone garden planter</a><span class="price">₹1,099</span><del>₹1,500</del></article>'
    rows = [dict(url="https://shop.example.org/find", rawHtml=page)]
    request = httpx.Request("POST", "https://api.firecrawl.dev/v2/search")
    post = AsyncMock(
        return_value=httpx.Response(200, request=request, json={"data": {"web": rows}})
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert not await shop.search("a", "", filters)
    with pytest.raises(SearchError):
        await shop.search("a", "my email is x@example.org", filters)
    post.assert_not_called()
    hits = await shop.search("a", "can u look for planters under 1100", filters)
    assert len(hits) == 1 and hits[0].price_inr == 1099 and hits[0].web_source
    assert post.await_args.kwargs["json"]["query"].startswith("planters under 1100")
    assert await shop.get_product("a", hits[0].id) == hits[0]
    assert await shop.get_product("b", hits[0].id) is None
    assert not extract(rows, "planters", 0, 1098, 4)
    assert not extract(rows, "other", 0, 1500, 4)
    post.return_value = httpx.Response(429, request=request)
    with pytest.raises(SearchError, match="rate limit"):
        await shop.search("b", "new item planter", filters)
    fallback.search.assert_not_called()


def test_product_evidence_only():
    raw = '<script type="application/ld+json">{"@type":"Product","name":"Test pencils","image":"/photo","offers":{"priceCurrency":"INR","price":250}}</script>'
    row = dict(url="https://shop.example.org/pencils", rawHtml=raw)
    assert extract([row], "pencils", 0, 500, 1)[0].price_inr == 250
    assert not extract([dict(row, rawHtml=raw.replace("INR", "USD"))], "pencils", 0, 500, 1)
    assert not extract([dict(row, rawHtml="", description="pencils ₹199")], "pencils", 0, 500, 1)
    for url in (
        "http://localhost",
        "javascript:alert(1)",
        "https://127.0.0.1",
        "https://x@foo.com",
    ):
        assert not public_url(url)


@pytest.mark.asyncio
async def test_more_pages(monkeypatch):
    from collections import deque

    from core.intent import decide, planned_calls

    monkeypatch.setattr("providers.catalog.firecrawl_adapter._recent", deque())
    cfg = get_settings()
    monkeypatch.setattr(cfg, "firecrawl_api_key", "synthetic")
    monkeypatch.setattr(cfg, "enable_firecrawl_catalog", True)
    shop = FirecrawlAdapter(AsyncMock())
    state = {"last_search": "bag", "search_max": 4999}
    d = await decide("i want college bag", state, None, "x")
    assert planned_calls(d, "", None, [])[0].arguments["filters"]["max_price_inr"] == 4999
    state.update(last_query=d.query, last_search="college bag")
    for phrase in [
        "get me more options",
        "give me more option",
        "show more",
        "any other options?",
        "more",
        "different ones",
    ]:
        more = await decide(phrase, state, 11, "x")
        assert more.more and more.query == d.query
    assert (await decide("more options", {}, None, "x")).kind == "clarify"
    assert (await decide("tell me more", state, 11, "x")).kind == "item"

    def reply(names):
        raw = "".join(
            f'<article><a href="/college-bag/{i}"><img src="/img">{name}</a><span class="price">₹{price}</span></article>'
            for i, (name, price) in enumerate(names)
        )
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.firecrawl.dev/v2/search"),
            json={"data": {"web": [{"url": "https://shop.example.org/list", "rawHtml": raw}]}},
        )

    one = ("College Bag Delta", 670)
    post = AsyncMock(
        side_effect=[
            reply([one, ("Wallet", 300), ("College Bag Lux", 5000)]),
            reply([("College Bag Beta", 800), one, ("College Bag Gamma", 900)]),
            reply([one]),
        ]
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    seen = []
    for title in ["College Bag Delta", "College Bag Beta", "College Bag Gamma", None]:
        hits = await shop.search("pages", d.query, ProductSearchFilters(limit=1), seen=seen or None)
        assert [p.name for p in hits] == ([title] if title else [])
        seen.extend([[p.id, p.name] for p in hits])
    queries = [c.kwargs["json"]["query"] for c in post.await_args_list]
    assert len(set(queries)) == len(queries) == 3
    assert all(q.startswith("college bag under 5000") for q in queries)
    assert (await shop.search("pages", d.query, ProductSearchFilters()))[0].name == one[0]
