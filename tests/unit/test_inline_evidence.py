from unittest.mock import AsyncMock

import httpx
import pytest

from core.config import get_settings
from providers.catalog.firecrawl_adapter import FirecrawlAdapter, SearchError
from providers.catalog.interface import ProductSearchFilters


@pytest.mark.asyncio
async def test_inline_price_and_limited_provider(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "firecrawl_api_key", "synthetic")
    monkeypatch.setattr(cfg, "enable_firecrawl_catalog", True)
    req = httpx.Request("POST", "https://api.firecrawl.dev/v2/search")
    raw = '<article><a href="/desk"><img src="/desk.jpg">Wooden Desk</a><span class="price">&#8377;1500</span></article>'
    post = AsyncMock(
        return_value=httpx.Response(
            200,
            request=req,
            json={
                "data": {
                    "web": [
                        {"url": "https://shop.example.org/desk", "rawHtml": raw},
                        {"url": "https://shop.example.org/unavailable"},
                    ]
                }
            },
        )
    )
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    shop = FirecrawlAdapter(AsyncMock())
    f = ProductSearchFilters()
    hits = await shop.search("inline", "wooden desk", f)
    assert len(hits) == 1 and post.await_count == 1
    assert post.await_args.kwargs["json"]["scrapeOptions"]["formats"] == ["rawHtml"]
    post.return_value = httpx.Response(429, request=req)
    assert await shop.search("inline", "premium wooden desk under 2000", f) == hits
    with pytest.raises(SearchError):
        await shop.search("inline", "premium wooden desk under 1000", f)
    with pytest.raises(SearchError):
        await shop.search(
            "inline", "premium wooden desk under 2000", f, seen=[[hits[0].id, hits[0].name]]
        )
