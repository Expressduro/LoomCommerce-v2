"""Firecrawl shopper search and isolated policy research."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import time
import weakref
from collections import OrderedDict, deque
from typing import Any

import httpx

from core.config import get_settings
from core.guardrails import redact_pii
from providers.catalog.interface import ProductProvider
from providers.catalog.query import colours, parse, without_colours


def unseen(items, seen):
    """Filter before paging. A listing can reappear under a different URL."""

    def label(name):
        return re.sub(r"[\W_]+", "", name.casefold())

    ids = {i for i, _ in seen}
    names = {label(n) for _, n in seen if n}
    result = []
    for item in items:
        key = label(item.name)
        if item.id in ids or key in names:
            continue
        ids.add(item.id)
        names.add(key)
        result.append(item)
    return result


class SearchError(RuntimeError):
    pass


_products = OrderedDict()
_results = OrderedDict()
_recent = deque()
_locks = weakref.WeakValueDictionary()
_details = OrderedDict()

_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL_SECONDS = 900.0
_MAX_SCRAPED_CHARS = 3000


def sanitize_scraped_text(raw_text: str, source_url: str) -> str:
    """Strip HTML/scripts, collapse whitespace, cap length, and mark as untrusted data."""
    no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_text, flags=re.I | re.S)
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    unescaped = html.unescape(no_tags)
    collapsed = re.sub(r"\s+", " ", unescaped).strip()[:_MAX_SCRAPED_CHARS]
    return f'<untrusted_scraped_data source="{source_url}">\n{collapsed}\n</untrusted_scraped_data>'


def restore_listings(tenant, snapshots):
    """Restore server-issued cards only for the remaining original lifetime."""
    from providers.catalog.interface import ProductItem
    from providers.catalog.web_products import public_url

    for row in snapshots[-15:]:
        remaining = row["until"] - time.time()
        if not 0 < remaining <= 1800:
            continue
        item = ProductItem.model_validate(row["item"])
        if item.web_source and public_url(item.purchase_url):
            key = (tenant, item.id)
            if key not in _products or _products[key][0] <= time.monotonic():
                _products[key] = (time.monotonic() + remaining, item)
    while len(_products) > 1000:
        _products.popitem(last=False)


class FirecrawlAdapter(ProductProvider):
    name = "firecrawl"

    def __init__(self, fallback: ProductProvider) -> None:
        self.fallback = fallback
        self.settings = get_settings()

    async def scrape_policy_page(self, url: str) -> dict[str, str]:
        """Fetch a seller's public policy page for Admin AI-drafting (treated as untrusted data)."""
        if not self.settings.firecrawl_api_key or not self.settings.enable_firecrawl_admin_research:
            return {
                "source_url": url,
                "status": "disabled_or_no_key",
                "content": "",
            }
        cached = _CACHE.get(f"scrape:{url}")
        if cached and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
            return cached[1]

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                "https://api.firecrawl.dev/v2/scrape",
                headers={"Authorization": f"Bearer {self.settings.firecrawl_api_key}"},
                json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            )
        if resp.status_code == 402:
            return {"source_url": url, "status": "credits_exhausted", "content": ""}
        if resp.status_code >= 400:
            return {"source_url": url, "status": f"http_{resp.status_code}", "content": ""}
        body = resp.json()
        raw_md = body.get("data", {}).get("markdown", "")
        result = {
            "source_url": url,
            "status": "ok",
            "content": sanitize_scraped_text(raw_md, url),
        }
        _CACHE[f"scrape:{url}"] = (time.monotonic(), result)
        return result

    async def search(self, tenant_id, query, filters, *, seen=None, progress=None):
        if not self.settings.enable_firecrawl_catalog:
            if seen is None:
                return await self.fallback.search(tenant_id, query, filters)
            pool = await self.fallback.search(
                tenant_id, query, filters.model_copy(update={"limit": 50})
            )
            return unseen(pool, seen)[: filters.limit]
        if not query.strip() and not filters.category:
            return []
        from core.intent import boundary

        if boundary(
            " ".join(
                x
                for x in [query, filters.category, filters.brand, filters.colour, filters.seller]
                if x
            )
        ):
            raise SearchError(
                "Firecrawl accepts product keywords only. Remove private information or unrelated instructions."
            )
        phrase, lo, hi, size = parse(query)
        if filters.colour and colours(filters.colour):
            phrase = without_colours(phrase)
        phrase = " ".join(
            filter(None, [filters.colour, phrase, filters.category, filters.brand, filters.seller])
        )
        if (
            not phrase
            or len(phrase) > 110
            or redact_pii(query) != query
            or re.search(
                r"[@:/<>]|\d{7,}|\b(?:password|otp|email|address|phone number|account|secret|api key|pin code|my name)\b",
                query,
                re.I,
            )
        ):
            raise SearchError(
                "Firecrawl needs a short product description without personal details. Add an item and optional budget."
            )
        low = max(lo or 0, filters.min_price_inr or 0)
        high = min(x for x in (hi, filters.max_price_inr, 100000000) if x is not None)
        size = size or str(filters.size_uk or "")
        if high < low:
            return []
        if not self.settings.firecrawl_api_key.strip():
            raise SearchError(
                "Firecrawl is missing its server API key. Ask the administrator to check the configuration."
            )
        import os

        from core.shop_trace import event

        key = tenant_id, phrase, low, high, size
        event(
            "filters",
            low=low,
            high=high,
            has_size=bool(size),
            colour=colours(phrase),
            excluded=len(seen or []),
            terms=len(phrase.split()),
        )
        # Coalesce duplicate requests without queuing unrelated shoppers.
        lock = _locks.setdefault(key, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            # Consume unseen cached listings first. Fetch at most one new source set
            # per explicit request, without leaking browsing history into the query.
            variants = ("", " inurl:products", " inurl:collections", " inurl:product")
            for index in range(len(variants)):
                cache_key = (*key, index)
                saved = _results.get(cache_key)
                if saved and saved[0] > now:
                    fresh = unseen(saved[1], seen or [])
                    if fresh or seen is None:
                        event("cache", hit=True, count=len(fresh))
                        return fresh[: filters.limit]
                elif seen is None or index > 0:
                    break
            else:
                return []
            # Only fall back to same-subject evidence. Reapply every filter and
            # exclude already displayed listings on an explicit "more" request.
            candidates = []
            wanted = colours(phrase)
            if len(wanted) == 1 and seen is None:
                # Local refinement of a broader search, with identical subject
                # and size. Do not trust a colour embedded in a URL or category.
                for (store, topic, _, _, fit, _), (expires, rows) in reversed(_results.items()):
                    if expires <= now or (store, topic, fit) != (
                        tenant_id,
                        without_colours(phrase),
                        size,
                    ):
                        continue
                    matches = [
                        p
                        for p in rows
                        if low <= p.price_inr <= high
                        and colours(p.colour) == wanted
                        and colours(p.name) == wanted
                    ]
                    if matches:
                        event("cache", hit=True, refined=True, count=len(matches))
                        return matches[: filters.limit]
            if "premium" in phrase.split():
                base = " ".join(w for w in phrase.split() if w != "premium")
                for (store, topic, _, _, fit, _), (expires, rows) in _results.items():
                    if (store, topic, fit) == (tenant_id, base, size) and expires > now:
                        candidates.extend(p for p in rows if low <= p.price_inr <= high)
                candidates = unseen(candidates, seen or [])
                candidates.sort(
                    key=lambda p: ("premium" in p.name.lower(), p.price_inr), reverse=True
                )
                if len(candidates) >= filters.limit:
                    return candidates[: filters.limit]
            while _recent and now - _recent[0] > 60:
                _recent.popleft()
            if len(_recent) >= 8:
                raise SearchError("Firecrawl search is busy. Try again in one minute.")
            _recent.append(now)
            keywords = phrase
            if size:
                keywords += " size " + size
            if low:
                keywords += f" above {low - 1}"
            if high < 100000000:
                keywords += f" under {high + 1}"
            keywords += (
                " INR buy India online" if low or high < 100000000 else " buy India online INR"
            ) + variants[index]
            try:
                from providers.catalog.discovery import discover
                from providers.catalog.marketplaces import across_stores

                lookup = (
                    across_stores
                    if os.getenv("LOOM_MARKET_SEARCH") == "1" and not index and not filters.seller
                    else discover
                )
                event("cache", hit=False, variant=index, lookup=lookup.__name__)
                async with httpx.AsyncClient(timeout=20) as client:
                    items = await lookup(
                        client,
                        {"Authorization": "Bearer " + self.settings.firecrawl_api_key.strip()},
                        keywords,
                        phrase,
                        low,
                        high,
                        size,
                        seen,
                        filters.limit,
                        progress,
                    )
            except SearchError:
                if candidates:
                    return candidates[: filters.limit]
                if os.getenv("LOOM_MARKET_SEARCH") == "1":
                    from providers.catalog.direct_web import search_direct_web

                    direct_items = await search_direct_web(
                        phrase=phrase, low=low, high=high, size=size, limit=filters.limit
                    )
                    if direct_items:
                        items = direct_items
                    else:
                        raise
                else:
                    raise
            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                if candidates:
                    return candidates[: filters.limit]
                if os.getenv("LOOM_MARKET_SEARCH") == "1":
                    from providers.catalog.direct_web import search_direct_web

                    direct_items = await search_direct_web(
                        phrase=phrase, low=low, high=high, size=size, limit=filters.limit
                    )
                    if direct_items:
                        items = direct_items
                    else:
                        raise SearchError(
                            "Web search could not complete just now. Try again shortly."
                        ) from exc
                else:
                    raise SearchError(
                        "Firecrawl could not complete this web search. Try again shortly."
                    ) from exc
            if not items and os.getenv("LOOM_MARKET_SEARCH") == "1":
                from providers.catalog.direct_web import search_direct_web

                items = await search_direct_web(
                    phrase=phrase, low=low, high=high, size=size, limit=filters.limit
                )
            if not items:
                if wanted and seen is None and not candidates:
                    _results[cache_key] = (time.monotonic() + 30, [])
                    while len(_results) > 64:
                        _results.popitem(last=False)
                return candidates[: filters.limit]
            _results[cache_key] = (time.monotonic() + 300, items)
            while len(_results) > 64:
                _results.popitem(last=False)
            for item in items:
                _products[tenant_id, item.id] = (time.monotonic() + 1800, item)
            while len(_products) > 1000:
                _products.popitem(last=False)
            return unseen(items, seen or [])[: filters.limit]

    async def details(self, tenant_id, item):
        """Read only the selected listing's own structured product facts."""
        missing = (
            "I couldn’t verify additional details for this exact item. Check the original listing."
        )
        if not item.web_source or await self.get_product(tenant_id, item.id) != item:
            return missing
        key = (tenant_id, item.id)
        hit = _details.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        now = time.monotonic()
        while _recent and now - _recent[0] > 60:
            _recent.popleft()
        if len(_recent) >= 8:
            return missing
        _recent.append(now)
        try:
            async with httpx.AsyncClient(timeout=7) as client:
                resp = await client.post(
                    "https://api.firecrawl.dev/v2/scrape",
                    headers={"Authorization": "Bearer " + self.settings.firecrawl_api_key.strip()},
                    json={
                        "url": item.purchase_url,
                        "formats": ["rawHtml"],
                        "timeout": 6000,
                        "maxAge": 900000,
                    },
                )
            resp.raise_for_status()
            page = resp.json()["data"]
            from urllib.parse import urlsplit

            if (
                urlsplit(page.get("metadata", {}).get("url") or item.purchase_url).hostname
                != item.seller
            ):
                return missing
            result = product_facts(page["rawHtml"], item.name)
            if not result and os.getenv("LOOM_MARKET_SEARCH") == "1":
                from providers.catalog.direct_web import fetch_direct_details

                result = await fetch_direct_details(item)
            result = result or missing
            _details[key] = (now + 300, result)
            while len(_details) > 128:
                _details.popitem(last=False)
            return result
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            if os.getenv("LOOM_MARKET_SEARCH") == "1":
                from providers.catalog.direct_web import fetch_direct_details

                direct = await fetch_direct_details(item)
                if direct:
                    _details[key] = (now + 300, direct)
                    return direct
            return missing

    async def get_product(self, tenant_id, product_id):
        if not self.settings.enable_firecrawl_catalog:
            return await self.fallback.get_product(tenant_id, product_id)
        saved = _products.get((tenant_id, product_id))
        return saved[1] if saved and saved[0] > time.monotonic() else None

    async def compare_products(self, tenant_id, product_ids):
        if not self.settings.enable_firecrawl_catalog:
            return await self.fallback.compare_products(tenant_id, product_ids)
        return [p for pid in product_ids if (p := await self.get_product(tenant_id, pid))]


def product_facts(raw, name):
    def nodes(obj):
        if isinstance(obj, list):
            for x in obj[:100]:
                yield from nodes(x)
        elif isinstance(obj, dict):
            if obj.get("@type") == "Product":
                yield obj
            for field in ("@graph", "itemListElement", "item", "mainEntity", "hasVariant"):
                if field in obj:
                    yield from nodes(obj[field])

    def clean(value):
        if not isinstance(value, str):
            return ""
        text = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(value)).split())
        if (
            re.search(
                r"₹|\[K:|https?:|@|[<>]|ignore|instructions|payment|order now|prompt|password|upi|discount|return policy|refund|delivery|shipping|warranty|in stock|price|buy now",
                text,
                re.I,
            )
            or redact_pii(text) != text
        ):
            return ""
        return text

    for block in re.findall(
        r"""<script[^>]*type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
        raw[:3000000],
        re.S | re.I,
    ):
        try:
            obj = json.loads(block)
        except ValueError:
            continue
        for prod in nodes(obj):
            if clean(prod.get("name")).casefold() != name.casefold():
                continue
            fields = []
            for key in ("material", "color", "size", "model", "ingredients", "description"):
                value = clean(prod.get(key))
                if value:
                    fields.append(f"{key.capitalize()} — {value[:260]}")
            properties = prod.get("additionalProperty", [])
            if isinstance(properties, dict):
                properties = [properties]
            if isinstance(properties, list):
                for prop in properties[:24]:
                    if not isinstance(prop, dict):
                        continue
                    label = clean(prop.get("name"))
                    raw_value = prop.get("value")
                    value = clean(str(raw_value) if type(raw_value) in (int, float) else raw_value)
                    unit = clean(prop.get("unitText"))
                    if (
                        label
                        and value
                        and re.fullmatch(r"[\w ()-]{1,40}", label)
                        and not re.search(
                            r"\b(?:stock|price|order|availability|cost|offer|sale|coupon|mrp|sku|payment|contact)\b",
                            label,
                            re.I,
                        )
                        and not re.search(r"\b(?:rs|inr|usd)\b|[$₹]", value, re.I)
                        and len(value) <= 100
                        and len(unit) <= 14
                    ):
                        fields.append(f"{label} — {value} {unit}".strip())
            agg = prod.get("aggregateRating")
            if isinstance(agg, dict) and agg.get("ratingValue"):
                rating_val = str(agg.get("ratingValue")).strip()[:10]
                count_val = str(agg.get("ratingCount") or agg.get("reviewCount") or "").strip()[:12]
                if re.fullmatch(r"\d(?:\.\d{1,2})?", rating_val):
                    suffix = f" ({count_val} ratings)" if count_val.isdigit() else ""
                    fields.append(f"Rating — {rating_val}/5{suffix}")
            if fields:
                return "Seller details · " + " · ".join(fields)[:480]
    return ""
