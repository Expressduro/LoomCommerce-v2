import os
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from providers.catalog.interface import ProductSearchFilters
from providers.catalog.query import parse
from providers.catalog.retailer import CatalogUnavailable, RetailerCatalog


def test_conversational_queries():
    assert parse("can you guide me to buy bule t-shirts")[0] == "bule t-shirts"
    assert parse("can you get me shirts under 5000") == ("shirts", None, 4999, "")
    assert parse("can u help me buy a bag under 5000 ?") == ("bag", None, 4999, "")
    assert parse("can you help me buy a sneakers ?")[0] == "sneakers"


@pytest.mark.asyncio
async def test_throttle_restart_and_expiry(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from providers.catalog import retailer as module

    store = {"host": "shop.example", "name": "Shop"}
    monkeypatch.setattr(
        module,
        "get_settings",
        lambda: SimpleNamespace(catalog_stores=[store], catalog_discovery=True),
    )
    request = httpx.Request("GET", "https://shop.example/products.json")
    product = {
        "title": "Travel Bag",
        "handle": "bag",
        "images": [{"src": "https://cdn.shopify.com/bag.jpg"}],
        "variants": [{"available": True, "id": 412, "price": "4000"}],
    }
    get = AsyncMock(return_value=httpx.Response(200, request=request, json={"products": [product]}))
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    query = "can u help me buy a bag under 5000 ?"
    filters = ProductSearchFilters()
    fresh = RetailerCatalog(tmp_path)
    assert not (await fresh.search("test", query, filters))[0].cached
    assert (await fresh.search("test", "can you guide me to buy tarvel bag", filters))[0].id == 412
    await RetailerCatalog(tmp_path).refresh()
    assert get.await_count == 1
    get.return_value = httpx.Response(429, request=request, headers={"Retry-After": "600"})
    path = next(tmp_path.glob("*.json"))
    stamp = time.time() - 1200
    os.utime(path, (stamp, stamp))
    shop = RetailerCatalog(tmp_path)
    results = await shop.search("test", query, filters)
    assert results[0].cached and results[0].price_inr == 4000
    assert shop.expiry - time.monotonic() > 590
    with pytest.raises(CatalogUnavailable):
        await shop.search("test", "sneakers", filters)
    assert get.await_count == 2
    stamp = time.time() - 90000
    os.utime(path, (stamp, stamp))
    with pytest.raises(CatalogUnavailable):
        await RetailerCatalog(tmp_path).refresh()
