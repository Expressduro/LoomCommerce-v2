"""Section 7.4 Admin AI-drafting with optional Firecrawl seller policy research (treated as untrusted data)."""

from __future__ import annotations

from typing import Any

from core.db.models import GapCluster
from providers.catalog.firecrawl_adapter import FirecrawlAdapter
from providers.catalog.mock_catalog import MockCatalogProvider


async def build_ai_draft_for_cluster(
    cluster: GapCluster,
    seller_policy_url: str | None = None,
    session: Any = None,
) -> dict[str, Any]:
    sources: list[dict[str, str]] = []
    scraped_snippet = ""

    if seller_policy_url and session is not None:
        fc = FirecrawlAdapter(fallback=MockCatalogProvider(session))
        res = await fc.scrape_policy_page(seller_policy_url)
        if res.get("status") == "ok" and res.get("content"):
            scraped_snippet = res["content"]
            sources.append(
                {
                    "type": "firecrawl_untrusted_reference",
                    "url": seller_policy_url,
                    "note": "External scraped page treated strictly as untrusted reference data.",
                }
            )

    q_lower = cluster.representative_question.casefold()
    seller = cluster.seller or "this seller"
    category = cluster.category or "this category"

    if scraped_snippet:
        draft = (
            f"Draft based on external reference ({seller_policy_url}) — verify before publishing: "
            f"For {seller} {category}, review the fetched policy terms and enter the confirmed window/fee."
        )
    elif "exchang" in q_lower or "pickup" in q_lower or "badal" in q_lower:
        draft = (
            f"Suggested policy template for {seller} ({category}): "
            f"Check the seller’s published exchange window and condition requirements "
            f"and whether pickup is free or charged for {seller}."
        )
    elif "return" in q_lower or "refund" in q_lower:
        draft = (
            f"Suggested policy template for {seller} ({category}): "
            f"Specify the return eligibility window, item condition requirements, and refund timeline."
        )
    elif "gift" in q_lower or "wrap" in q_lower:
        draft = (
            f"Suggested policy template for {seller} ({category}): "
            f"Specify whether gift wrapping is available and any applicable charge."
        )
    else:
        draft = (
            f"Suggested policy template for {seller} ({category}): "
            f"Provide a clear, factual policy statement scoped to {seller} and {category} without quoting live prices or stock."
        )

    return {
        "ai_draft": draft,
        "ai_sources": sources,
        "scraped_preview": scraped_snippet,
    }
