import json

import pytest

from core.intent import decide, planned_calls
from providers.catalog.marketplaces import targets
from providers.catalog.query import parse
from providers.catalog.web_products import extract


@pytest.mark.asyncio
async def test_branded_followup():
    initial = await decide("i want a red colour shoe", {}, None, "t")
    state = {"last_search": parse(initial.query)[0], "last_query": initial.query}
    follow = await decide("get me shoes branded one above 5000 with good quality", state, None, "t")
    assert parse(follow.query) == ("branded red shoes", 5001, None, "")
    filters = planned_calls(follow, "", None, [])[0].arguments["filters"]
    assert filters["min_price_inr"] == 5001 and filters["colour"] == "red"
    assert "low-price=5001" in targets("red shoes", 5001)["amazon.in"]
    other = await decide("get me branded bags above 5000", state, None, "t")
    assert parse(other.query) == ("branded bags", 5001, None, "")
    assert (await decide("branded ones", {}, None, "t")).kind == "clarify"


def test_brand_is_not_a_colour():
    def product(name, brand, price=5900):
        return {
            "@type": "Product",
            "name": name,
            "brand": {"name": brand},
            "offers": {"price": price, "priceCurrency": "INR"},
        }

    entries = [
        product("Red Mill Shoes", "Red Mill"),
        product("Running Shoes Red", ""),
        product("Ruby Red Shoes", "Ruby", 5000),
        product("Blue Shoes", "Ruby"),
        product("Range Shoes Red", "Range"),
    ]
    raw = '<script type="application/ld+json">' + json.dumps(entries) + "</script>"
    items = extract(
        [{"url": "https://shop.example.org/shoes", "rawHtml": raw}],
        "branded red shoes",
        5001,
        100000000,
        5,
    )
    assert [(i.brand, i.name) for i in items] == [("Range", "Range Shoes Red")]
