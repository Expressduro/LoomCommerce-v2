"""Run with python -m evals.browser_memory after preview -Test. No live provider traffic."""

import asyncio
import json
import os
import sys
import threading
from unittest.mock import patch

import httpx
from playwright.sync_api import expect, sync_playwright

from scripts import check_demo

release = threading.Event()
searches = []
blocked = []


async def fixture(self, url, **kw):
    if url == "https://api.firecrawl.dev/v2/search":
        query = kw["json"]["query"]
        searches.append(query)
        names = ["start"] if len(searches) == 1 else ["fast", "slow"]
        data = {"web": [{"url": "https://shop.example.org/" + name} for name in names]}
    elif url == "https://api.firecrawl.dev/v2/scrape":
        path = kw["json"]["url"].split("/")[-1]
        if path == "slow":
            if not await asyncio.to_thread(release.wait, 6):
                blocked.append("Browser did not receive early results")
        price = {"start": 950, "fast": 7900, "slow": 9999}[path]
        name = {"start": "Basic", "fast": "Summit", "slow": "Ridge"}[path]
        rows = [
            {
                "@type": "Product",
                "name": title + " Military Shoes",
                "offers": {"price": amount, "priceCurrency": "INR"},
            }
            for title, amount in [(name, price), ("Above Limit", 10000)]
        ]
        data = {"rawHtml": '<script type="application/ld+json">' + json.dumps(rows) + "</script>"}
    else:
        raise AssertionError("Unexpected provider call")
    return httpx.Response(200, request=httpx.Request("POST", url), json={"data": data})


def browser(*_):
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", headless=True)
        page = b.new_page()
        page.goto("http://localhost:3460")
        page.get_by_role("button", name="Sign in to Storefront").click()
        page.get_by_text("Voice Replies: On", exact=True).click(timeout=10000)
        field = page.get_by_label("Ask a shopping or policy question")

        def send(text, early=False):
            field.fill(text)
            with page.expect_response("**/api/v1/chat/stream") as response:
                page.get_by_role("button", name="Send", exact=True).click()
            if early:
                try:
                    expect(
                        page.get_by_text("Summit Military Shoes", exact=True).first
                    ).to_be_visible(timeout=4500)
                    assert not blocked
                finally:
                    release.set()
            events = [
                json.loads(line[5:])
                for line in response.value.text().splitlines()
                if line.startswith("data:")
            ]
            assert events[-1]["type"] == "done"
            result = events[-1]["turn"]
            assert "".join(e["delta"] for e in events if e["type"] == "token") == result["reply"]
            assert not {"tool_calls", "gaps_detected", "rule_ids_used"}.intersection(result)
            return result

        send("hi")
        assert "Basic" in send("can you get me military shoes ?")["reply"]
        premium = send("get some premium one under 10k", True)
        assert [p["price_inr"] for p in premium["products"]] == [7900, 9999], premium
        assert searches[1].startswith("premium military shoes under 10000"), searches
        assert "9,999" in send("what was my budget?")["reply"]
        assert "Ridge" in send("what is the price of the second one?")["reply"]
        purchase = send("buy the same thing")["reply"]
        assert "Ridge" in purchase and "No order was placed" in purchase
        assert "payments" in send("pay using my card")["reply"]
        assert "shop" in send("build me a website")["reply"]
        page.get_by_role("button", name="New chat", exact=True).click()
        assert "Which item" in send("get some premium one under 10k")["reply"]
        assert len(searches) == 2, searches
        b.close()
        print(
            "PASS: early card before slow seller, budget, ordinal, checkout, refusals, reset",
            searches,
        )


if __name__ == "__main__":
    sys.argv = ["check_demo.py", "--preview", "--serve", "--retailer"]
    for provider in ("GROQ", "DEEPGRAM", "GEMINI", "CARTESIA", "OPENROUTER", "LIVEKIT"):
        os.environ[provider + "_API_KEY"] = ""
    os.environ.update(FIRECRAWL_API_KEY="replay", ENABLE_FIRECRAWL_CATALOG="true")
    with patch.object(httpx.AsyncClient, "post", fixture), patch("builtins.input", browser):
        sys.exit(check_demo.main())
