import json

from gateway.providers.local_fallback import LocalFallbackProvider
from providers.catalog.firecrawl_adapter import product_facts
from providers.catalog.web_products import extract


def test_selection_and_new_search():
    model = LocalFallbackProvider()
    for query in [
        "can you buy the selected pizza for me ?",
        "can u buy this one for me",
        "canu order the selected item for me",
        "what is its price?",
        "tell me more about this",
    ]:
        calls = model._plan_tool_calls("", query, query, {"selected_product_id": 922})
        assert calls[0].name == "get_product" and calls[0].arguments["product_id"] == 922
        assert not any(c.name == "search_products" for c in calls)
    assert not model._plan_tool_calls("", "buy the selected pizza", "buy the selected pizza", {})
    assert (
        model._plan_tool_calls("", "show laptops", "show laptops", {"selected_product_id": 922})[
            0
        ].name
        == "search_products"
    )
    assert (
        model._plan_tool_calls(
            "", "can i return this", "can i return this", {"selected_product_id": 922}
        )[0].name
        == "check_policy"
    )


def test_shared_menu_url():
    rows = [
        {
            "@type": "Product",
            "name": name,
            "ingredients": ingredient,
            "offers": {"price": 324, "priceCurrency": "INR"},
        }
        for name, ingredient in [
            ("Green Garden Pizza", "Pesto"),
            ("White Mushroom Pizza", "Mushroom"),
        ]
    ]
    html = '<script type="application/ld+json">' + json.dumps(rows) + "</script>"
    hits = extract([{"url": "https://menu.example.org/order", "rawHtml": html}], "pizza", 0, 500, 5)
    assert len(hits) == 2 and hits[0].id != hits[1].id
    assert "Mushroom" in product_facts(html, hits[1].name)
    assert "Pesto" not in product_facts(html, hits[1].name)
    assert not product_facts(html, "Garden Pizza")


def test_accessory_is_not_the_main_product():
    names = [
        "Oregano Pizza Seasoning",
        "Pizza Box Cardboard",
        "Pizza Flavoured Snack",
        "Farm Fresh Pizza",
        "Pizza Oregano 75gm",
    ]
    html = (
        '<script type="application/ld+json">'
        + json.dumps(
            [
                {"@type": "Product", "name": name, "offers": {"price": 200, "priceCurrency": "INR"}}
                for name in names
            ]
        )
        + "</script>"
    )
    rows = [{"url": "https://menu.example.org/order", "rawHtml": html}]
    assert [p.name for p in extract(rows, "pizza", 0, 500, 5)] == ["Farm Fresh Pizza"]
    assert [p.name for p in extract(rows, "pizza box", 0, 500, 5)] == ["Pizza Box Cardboard"]
