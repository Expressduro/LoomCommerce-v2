import json

import httpx
import pytest

from core.intent import decide, planned_calls
from providers.catalog.marketplaces import across_stores


@pytest.mark.asyncio
async def test_colour_followup_keeps_budget_and_item():
    state = {
        "last_search": "premium full shirts",
        "last_query": "can u search for premium full shirts under 2000 ?",
        "premium": True,
        "search_max": 1999,
    }
    d = await decide("can u get more options in colours ?", state, 4, "demo")
    assert d.colours and d.more and d.premium
    assert planned_calls(d, "", 4, [])[0].arguments["filters"]["max_price_inr"] == 1999
    assert "full shirts" in d.query and "colours" not in d.query
    assert (await decide("what am i shopping for now?", state, 4, "demo")).kind == "recall"
    assert (await decide("can you buy this for me /", state, 4, "demo")).kind == "checkout"
    assert (await decide("more colours", {}, None, "demo")).kind == "clarify"
    assert (await decide("show me in blue", state, 4, "demo")).query.startswith(
        "blue premium full shirts"
    )


@pytest.mark.asyncio
async def test_store_diversity_and_maintenance():
    hosts = []

    def respond(req):
        data = json.loads(req.content)
        if "query" in data:
            return httpx.Response(200, json={"data": {"web": []}})
        url = data["url"]
        hosts.append(url)
        if "myntra" in url:
            return httpx.Response(200, json={"data": {"metadata": {"title": "Site Maintenance"}}})
        brand = "Cedar" if "amazon" in url else "Oak"
        raw = "".join(
            f'<article><a href="/p/{price}"><img src="/img">{brand} Garden Planter {price}</a><span class="price">&#8377;{price}</span></article>'
            for price in [200, 400, 1000]
        )
        return httpx.Response(200, json={"data": {"rawHtml": raw}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        hits = await across_stores(
            client, {}, "garden planter", "garden planter", 0, 999, "", [], 5, None
        )
        assert len(hosts) == 3 and len(hits) == 4
        assert len({p.seller for p in hits[:2]}) == 2
        assert all(p.price_inr < 1000 for p in hits)
