import time

import pytest

from providers.catalog.interface import ProductSearchFilters
from providers.catalog.retailer import RetailerCatalog, parse_product


@pytest.mark.asyncio
async def test_matching_sku_photo_size_and_price():
    base = {"option1": "White", "price": "1999.00", "available": True}
    item = {
        "handle": "sample-sneakers",
        "title": "Sample White Sneakers",
        "options": [{"name": "Color", "position": 1}, {"name": "Size", "position": 2}],
        "images": [{"src": "https://cdn.shopify.com/sample.jpg"}],
        "variants": [
            dict(base, id=1, sku="a", option2="7", available=False, price="499"),
            dict(base, id=2, sku="b", option2="8"),
            dict(base, id=3, sku="c", option2="9", price="2199"),
        ],
    }
    shop = RetailerCatalog()
    shop.rows = {p.id: p for p in parse_product(item)}
    shop.expiry = time.monotonic() + 30
    assert set(shop.rows) == {2, 3}
    results = await shop.search("test", "white sneakers", ProductSearchFilters())
    assert results[0].sizes_uk == [8] and results[0].stock is None
    assert results[0].purchase_url.endswith("?variant=2")
    assert not await shop.search("test", "white sneakers", ProductSearchFilters(max_price_inr=1500))
    assert not await shop.search("test", "show refrigerators", ProductSearchFilters())
    assert not await shop.search("test", "show sandals", ProductSearchFilters())
    assert not parse_product(dict(item, images=[]))
    item["variants"][0]["option1"] = "Red"
    assert not parse_product(item)
